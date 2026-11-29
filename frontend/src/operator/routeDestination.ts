import { ApiError } from '../api/client'
import { eligibleDestination } from '../api/routeResult'
import type { Destination, RouteResult, ScenarioType } from '../api/types'

/** Destinations the operator may request: scenario points plus any published only in the forecast. */
export function operatorDestinations(scenarioType: ScenarioType, scenarioPoints: readonly Destination[], published: readonly Destination[]) {
  const byId = new Map<string, Destination>()
  for (const point of [...published, ...scenarioPoints]) if (!byId.has(point.destination_id)) byId.set(point.destination_id, point)
  return [...byId.values()].filter((point) => scenarioType === 'synthetic'
    ? eligibleDestination(point, scenarioType)
    : point.provenance === 'observed' && point.verification_status !== 'demonstration')
}

/**
 * Checks a returned destination against the known candidates. Unlike the citizen flow, the operator
 * view accepts unverified real destinations for historical and current scenarios, labelled as such.
 */
export function verifyOperatorDestination(route: RouteResult, candidates: readonly Destination[]) {
  if (route.status !== 'route_found') return
  const destination = route.destination
  const known = candidates.filter((item) => item.destination_id === destination.destination_id)
  const match = known[0]
  if (known.length !== 1 || !match || match.verification_status !== destination.verification_status
    || match.provenance !== destination.provenance || match.source !== destination.source || match.name !== destination.name
    || match.position.coordinates.some((coordinate, index) => coordinate !== destination.position.coordinates[index])) {
    throw new ApiError('The route destination could not be verified against this scenario.')
  }
}
