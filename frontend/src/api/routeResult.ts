import { ApiError } from './client'
import type { ComparedRoutes, Destination, RouteComparison, RouteRequest, RouteResult, ScenarioType } from './types'

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : undefined
}

const nonempty = (value: unknown) => typeof value === 'string' && value.trim().length > 0
const id = (value: unknown) => typeof value === 'string' && /^[A-Za-z0-9_-]+$/.test(value)
const nonnegative = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0

function utcTimestamp(value: unknown): value is string {
  return typeof value === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$/.test(value)
    && Number.isFinite(Date.parse(value)) && new Date(value).toISOString().slice(0, 19) === value.slice(0, 19)
}

export function eligibleDestination(destination: Destination, scenario: ScenarioType | undefined) {
  return destination.verification_status === 'officially_verified'
    || (scenario === 'synthetic' && destination.verification_status === 'demonstration' && destination.provenance === 'synthetic')
}

export function verifyRouteDestination(route: RouteResult, scenario: ScenarioType, destinations: readonly Destination[]) {
  if (route.status !== 'route_found') return
  const destination = route.destination
  const matching = destinations.filter((item) => item.destination_id === destination.destination_id)
  const published = matching[0]
  if (matching.length !== 1 || !published || !eligibleDestination(destination, scenario)
    || published.verification_status !== destination.verification_status || published.provenance !== destination.provenance
    || published.source !== destination.source || published.name !== destination.name
    || published.position.coordinates.some((coordinate, index) => coordinate !== destination.position.coordinates[index])) {
    throw new ApiError('The route destination could not be verified against this forecast.')
  }
}

export function validPosition(value: unknown): value is [number, number] {
  return Array.isArray(value) && value.length === 2
    && value.every((component: unknown) => typeof component === 'number' && Number.isFinite(component))
    && Math.abs(value[0]) <= 180 && Math.abs(value[1]) <= 90
}

function validDestination(value: unknown, requestedId?: string) {
  const destination = record(value)
  const position = record(destination?.position)
  if (!destination || !id(destination.destination_id) || !id(destination.source) || !nonempty(destination.name)
    || (requestedId && destination.destination_id !== requestedId)
    || position?.type !== 'Point' || !validPosition(position.coordinates)) return false
  return destination.provenance === 'synthetic' ? destination.verification_status === 'demonstration'
    : destination.provenance === 'observed' && (destination.verification_status === 'unverified' || destination.verification_status === 'officially_verified')
}

export function parseRouteResult(value: unknown, request: RouteRequest): RouteResult {
  const result = record(value)
  if (result && typeof result.forecast_id === 'string' && result.forecast_id !== request.forecast_id) {
    throw new ApiError('Route response belongs to a different forecast.')
  }
  const invalid = () => new ApiError('The route response could not be verified.')
  if (!result || result.forecast_id !== request.forecast_id
    || !Array.isArray(result.warnings) || !result.warnings.every(nonempty)) throw invalid()

  if (result.status === 'no_route' || result.status === 'insufficient_data') {
    if (!nonempty(result.reason) || result.geometry !== undefined) throw invalid()
    return result as RouteResult
  }

  const line = record(result.geometry)
  const eta = utcTimestamp(result.estimated_arrival_time) ? Date.parse(result.estimated_arrival_time) : NaN
  if (result.status !== 'route_found' || line?.type !== 'LineString' || !Array.isArray(line.coordinates)
    || line.coordinates.length < 2 || !line.coordinates.every(validPosition)
    || !validDestination(result.destination, request.destination_id)
    || !nonnegative(result.distance_m) || !nonnegative(result.duration_s) || !Number.isInteger(result.duration_s)
    || !Number.isFinite(eta) || eta !== Date.parse(request.departure_time) + result.duration_s * 1000
    || (result.minimum_time_margin_s !== undefined && !nonnegative(result.minimum_time_margin_s))) {
    throw invalid()
  }
  return result as RouteResult
}

const strategies = ['fastest', 'static', 'adaptive']
const outcomes = ['route_found', 'no_route', 'insufficient_data', 'not_evaluated']
const constraints = ['horizon_exceeded', 'coverage_unknown', 'already_affected', 'hazard_deadline']

function validComparison(value: unknown, index: number) {
  const entry = record(value)
  if (!entry || entry.strategy !== strategies[index] || typeof entry.outcome !== 'string' || !outcomes.includes(entry.outcome)
    || entry.geometry !== undefined
    || (entry.duration_s !== undefined && (!nonnegative(entry.duration_s) || !Number.isInteger(entry.duration_s)))
    || (entry.minimum_time_margin_s !== undefined && (typeof entry.minimum_time_margin_s !== 'number'
      || !Number.isFinite(entry.minimum_time_margin_s)))) return false
  if (entry.first_blocking_constraint === undefined) return true
  const blocker = record(entry.first_blocking_constraint)
  return blocker && typeof blocker.code === 'string' && constraints.includes(blocker.code) && id(blocker.edge_id)
    && (blocker.exit_time === undefined || utcTimestamp(blocker.exit_time))
    && (blocker.hazard_arrival_time === undefined || utcTimestamp(blocker.hazard_arrival_time))
    && (blocker.margin_s === undefined || nonnegative(blocker.margin_s))
}

export function parseComparedRoutes(value: unknown, request: RouteRequest): ComparedRoutes {
  const route = parseRouteResult(value, request)
  const extension = record(value)?.explanation
  if (extension === undefined) return { route }
  const explanation = record(extension)
  const destination = explanation?.destination_id
  const comparisons = explanation?.comparisons
  if (!explanation || !Array.isArray(comparisons) || comparisons.length !== strategies.length
    || !comparisons.every(validComparison)
    || (destination !== undefined && (!id(destination)
      || (request.destination_id && destination !== request.destination_id)
      || (route.status === 'route_found' && destination !== route.destination.destination_id)))) {
    throw new ApiError('The routing comparison could not be verified.')
  }
  // Baseline records are diagnostics. Only the separately validated route can supply geometry.
  return { route, explanation: { destination_id: destination as string | undefined, comparisons: comparisons as RouteComparison[] } }
}
