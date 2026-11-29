import type { RoadType, RouteResult, RouteSummary } from '../api/types'

export function formatDistance(metres: number) {
  if (metres < 1000) return `${Math.round(metres)} m`
  return `${(metres / 1000).toFixed(1)} km`
}

const roadTypeNames: Record<RoadType, string> = { paved_road: 'road', unpaved_road: 'track', path: 'path', steps: 'steps' }

const shortDistance = (metres: number) => metres < 100 ? `${Math.round(metres)} m` : `${(metres / 1000).toFixed(1)} km`

/** "2.3 km road · 0.8 km track · 0.5 km path", longest first. Empty when the backend sent no summary. */
export function roadTypesText(summary: RouteSummary | undefined) {
  return [...summary?.road_types ?? []].sort((a, b) => b.distance_m - a.distance_m)
    .map(({ type, distance_m }) => `${shortDistance(distance_m)} ${roadTypeNames[type]}`).join(' · ')
}

export function closestFireText(summary: RouteSummary | undefined) {
  const metres = summary?.min_distance_to_fire_m
  return metres == null ? '' : `Closest to fire: ${formatDistance(metres)}`
}

export function destinationFireText(summary: RouteSummary | undefined) {
  const metres = summary?.destination_distance_to_fire_m
  return metres == null ? '' : `Destination ${formatDistance(metres)} from the fire`
}

/** Named places keep their name. A safe point is labelled by its distance from the fire. */
export function destinationLabel(route: Extract<RouteResult, { status: 'route_found' }>) {
  if (route.destination.kind !== 'safe_point') return route.destination.name
  const metres = route.route_summary?.destination_distance_to_fire_m
  return metres == null ? route.destination.name : `Safe point · ${formatDistance(metres)} from the fire`
}

/** Shown next to the destination name on the citizen card; empty unless the destination is unverified. */
export function verificationText(route: Extract<RouteResult, { status: 'route_found' }>) {
  if (route.destination.verification_status !== 'unverified') return ''
  return route.destination.kind === 'safe_point' ? 'Safe point · unverified' : 'Unverified destination'
}

export function formatAverageSpeed(metres: number, seconds: number) {
  if (seconds <= 0) return undefined
  return `${(metres / seconds * 3.6).toFixed(1)} km/h`
}

export function attachmentText(metres: number | undefined) {
  return metres === undefined ? '' : `Starts at the nearest road, ${Math.round(metres)} m away`
}

export const speedAssumptions = 'Car speeds follow OSM road class and speed limits, up to 90 km/h. Walking assumes 1.2 m/s on roads, 1.0 m/s on unpaved paths and 0.5 m/s on steps.'
