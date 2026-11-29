import { ApiError } from './client'
import type {
  ComparedRoutes, Destination, Position, RouteComparison, RouteOptions, RouteOptionsRequest, RouteRequest, RouteResult, ScenarioType, TravelMode,
} from './types'
import { id, nonempty, nonnegative, record, utcTimestamp } from './validation'

export function eligibleDestination(destination: Destination, scenario: ScenarioType | undefined) {
  return destination.verification_status === 'officially_verified'
    || (scenario === 'synthetic' && destination.verification_status === 'demonstration' && destination.provenance === 'synthetic')
    // Historical replays and live (current) scenarios route to real places that are not officially verified; the backend adds a warning.
    || ((scenario === 'historical' || scenario === 'current') && destination.verification_status === 'unverified' && destination.provenance === 'observed')
}

const samePosition = (a: readonly number[], b: readonly number[] | undefined) =>
  Boolean(b) && a.length === b!.length && a.every((coordinate, index) => coordinate === b![index])

/**
 * A safe point is a routable node outside the modeled fire. It is not in the published list, so it is accepted
 * only when it ends the route geometry, carries a safe_point_ ID and its provenance follows the scenario's road data.
 */
export function verifiedSafePoint(route: RouteResult, scenario: ScenarioType | undefined) {
  if (route.status !== 'route_found' || route.destination.kind !== 'safe_point') return false
  const { destination, geometry } = route
  const real = scenario === 'historical' || scenario === 'current'
  return destination.destination_id.startsWith('safe_point_')
    && samePosition(destination.position.coordinates, geometry.coordinates.at(-1))
    && (scenario === 'synthetic' ? destination.provenance === 'synthetic' && destination.verification_status === 'demonstration'
      : real && destination.provenance === 'observed' && destination.verification_status === 'unverified')
}

export function verifyRouteDestination(route: RouteResult, scenario: ScenarioType, destinations: readonly Destination[]) {
  if (route.status !== 'route_found') return
  const destination = route.destination
  if (destination.kind === 'safe_point') {
    if (!verifiedSafePoint(route, scenario)) throw new ApiError('The route destination could not be verified against this forecast.')
    return
  }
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

const destinationKinds = ['named_place', 'safe_point']
const roadTypes = ['paved_road', 'unpaved_road', 'path', 'steps']
// The backend omits null fields (response_model_exclude_none), so a missing fire distance means "no fire geometry".
const fireDistance = (value: unknown) => value === undefined || value === null || nonnegative(value)

// Optional, but strict when present: known road types, each listed once with a positive length, summing to the route length.
function validSummary(value: unknown, distance: number) {
  if (value === undefined) return true
  const summary = record(value)
  const types = summary?.road_types
  if (!summary || !Array.isArray(types) || !fireDistance(summary.min_distance_to_fire_m)
    || !fireDistance(summary.destination_distance_to_fire_m)) return false
  const seen = new Set<string>()
  let total = 0
  for (const item of types as unknown[]) {
    const entry = record(item)
    if (!entry || typeof entry.type !== 'string' || !roadTypes.includes(entry.type) || seen.has(entry.type)
      || !nonnegative(entry.distance_m) || entry.distance_m === 0) return false
    seen.add(entry.type)
    total += entry.distance_m
  }
  return types.length === 0 || Math.abs(total - distance) <= 1 + 1e-6
}

function validDestination(value: unknown, requestedId?: string) {
  const destination = record(value)
  const position = record(destination?.position)
  if (!destination || !id(destination.destination_id) || !id(destination.source) || !nonempty(destination.name)
    || (requestedId && destination.destination_id !== requestedId)
    || position?.type !== 'Point' || !validPosition(position.coordinates)
    || (destination.kind !== undefined && !destinationKinds.includes(destination.kind as string))
    || (destination.kind === 'safe_point' && !destination.destination_id.startsWith('safe_point_'))) return false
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
    || !Array.isArray(result.warnings) || !result.warnings.every(nonempty)
    || (result.origin_attachment_m !== undefined && !nonnegative(result.origin_attachment_m))
    // The echo is optional for earlier backends, but must match when present.
    || (result.travel_mode !== undefined && result.travel_mode !== request.travel_mode)) throw invalid()

  // already_safe: walking only, the start is already outside the modeled fire area (no route needed).
  if (result.status === 'no_route' || result.status === 'insufficient_data'
    || (result.status === 'already_safe' && (request.travel_mode ?? 'driving') === 'walking')) {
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
    || (result.minimum_time_margin_s !== undefined && !nonnegative(result.minimum_time_margin_s))
    || !validSummary(result.route_summary, result.distance_m)) {
    throw invalid()
  }
  const destination = result.destination as Destination
  if (destination.kind === 'safe_point'
    && !samePosition(destination.position.coordinates, (line.coordinates as Position[]).at(-1))) throw invalid()
  return result as RouteResult
}

const strategies = ['fastest', 'static', 'adaptive']
const outcomes = ['route_found', 'no_route', 'insufficient_data', 'not_evaluated']
const constraints = ['horizon_exceeded', 'coverage_unknown', 'already_affected', 'hazard_deadline']

function validComparison(value: unknown, index: number) {
  const entry = record(value)
  if (!entry || entry.strategy !== strategies[index] || typeof entry.outcome !== 'string' || !outcomes.includes(entry.outcome)
    || entry.geometry !== undefined
    || (entry.distance_m !== undefined && !nonnegative(entry.distance_m))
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

const travelModes: TravelMode[] = ['driving', 'walking']

// POST /api/routes/options returns one RouteResult per mode. Each side must echo its own travel mode.
export function parseRouteOptions(value: unknown, request: RouteOptionsRequest): RouteOptions {
  const options = record(value)
  if (!options || Object.keys(options).some((key) => !travelModes.includes(key as TravelMode))) {
    throw new ApiError('The route options could not be verified.')
  }
  const parsed = {} as RouteOptions
  for (const mode of travelModes) {
    const side = record(options[mode])
    if (!side || side.travel_mode !== mode) throw new ApiError('The route options could not be verified.')
    parsed[mode] = parseRouteResult(side, { ...request, travel_mode: mode })
  }
  return parsed
}
