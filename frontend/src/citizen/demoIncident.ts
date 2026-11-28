import { apiGet } from '../api/client'
import { id, record } from '../api/validation'

export function parseIncidentId(value: unknown) {
  return id(value) ? value : ''
}

export type ConfiguredDemo = { incidentId: string; routeDataAvailable: boolean }

export async function resolveConfiguredDemo(signal: AbortSignal): Promise<ConfiguredDemo | undefined> {
  signal.throwIfAborted()
  try {
    const result = record(await apiGet<unknown>('/api/demo', signal))
    signal.throwIfAborted()
    if (result?.status !== 'available' || result.demonstration_only !== true || result.reason !== null
      || (result.selection !== 'configured' && result.selection !== 'latest_completed')
      || !id(result.scenario_id) || !id(result.incident_id) || !id(result.forecast_id)
      || result.manifest_url !== `/data/forecasts/${result.forecast_id}/manifest.json`
      || typeof result.route_data_available !== 'boolean') return
    return { incidentId: result.incident_id, routeDataAvailable: result.route_data_available }
  } catch {
    signal.throwIfAborted()
  }
}
