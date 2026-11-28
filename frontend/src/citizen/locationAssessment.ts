import type { LocationSelection } from './browserLocation'

export type LocationAssessment =
  | { status: 'active_hazard'; incidentId: string }
  | { status: 'no_known_hazards' | 'insufficient_coverage' | 'unavailable' }

export async function assessLocation(_location: LocationSelection, signal: AbortSignal): Promise<LocationAssessment> {
  signal.throwIfAborted()
  // The production backend has no agreed location assessment endpoint.
  return { status: 'unavailable' }
}
