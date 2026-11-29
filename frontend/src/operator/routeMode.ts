import type { RouteRequest, RouteResult, TravelMode } from '../api/types'

export type { TravelMode }

// The shared RouteRequest now carries 'driving' | 'walking'; these aliases remain for the operator call sites.
export type OperatorRouteRequest = RouteRequest

export function routeRequest(request: OperatorRouteRequest): RouteRequest {
  return request
}

export const travelModes: readonly TravelMode[] = ['driving', 'walking']
export const modeLabels: Record<TravelMode, string> = { driving: 'Car', walking: 'Walk' }

/** The mode the backend echoed (older responses omit it, then the requested mode applies). */
export function resultMode(route: RouteResult, requested: TravelMode): TravelMode {
  const echoed = (route as { travel_mode?: unknown }).travel_mode
  if (echoed === undefined || echoed === null) return requested
  if (echoed !== 'driving' && echoed !== 'walking') throw new RangeError('unknown travel mode')
  return echoed
}

export function modeNotSupported(route: RouteResult) {
  return route.status !== 'route_found' && Boolean(route.risk?.reasons.some(({ code }) => code === 'mode_not_supported'))
}

export const modeNotSupportedMessage = 'Walking routes are not available for this scenario: its road data has no mapped footpaths. Switch to Car.'

/** Walking-time assumptions the backend sends as a warning (not part of the structured risk reasons). */
export function walkingWarnings(route: RouteResult) {
  return route.warnings.filter((message) => /^Walking times\b/i.test(message))
}

/** Walking durations are rough estimates (fixed pace), so they are shown rounded to whole minutes. */
export function walkingDuration(seconds: number) {
  return `about ${Math.max(1, Math.round(seconds / 60))} min on foot (estimate)`
}
