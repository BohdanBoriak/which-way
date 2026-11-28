import { ApiError } from './client'
import type { RouteRequest, RouteResult } from './types'

function record(value: unknown): Record<string, unknown> | undefined {
  return value && typeof value === 'object' && !Array.isArray(value) ? value as Record<string, unknown> : undefined
}

const nonempty = (value: unknown) => typeof value === 'string' && value.trim().length > 0
const id = (value: unknown) => typeof value === 'string' && /^[A-Za-z0-9_-]+$/.test(value)
const nonnegative = (value: unknown): value is number => typeof value === 'number' && Number.isFinite(value) && value >= 0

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
    if (!nonempty(result.reason)) throw invalid()
    return result as RouteResult
  }

  const line = record(result.geometry)
  const eta = typeof result.estimated_arrival_time === 'string' && /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(?:\.\d+)?Z$/.test(result.estimated_arrival_time)
    ? Date.parse(result.estimated_arrival_time) : NaN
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
