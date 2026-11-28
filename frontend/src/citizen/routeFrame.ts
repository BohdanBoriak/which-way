import type { Manifest } from '../map/artifacts'

export function frameForDeparture(manifest: Manifest, departure: string) {
  const seconds = (Date.parse(departure) - Date.parse(manifest.forecast_reference_time)) / 1000
  if (!Number.isFinite(seconds) || seconds < 0 || seconds > manifest.forecast_horizon_s) return undefined
  return Math.floor(seconds / manifest.forecast_step_s) * manifest.forecast_step_s
}
