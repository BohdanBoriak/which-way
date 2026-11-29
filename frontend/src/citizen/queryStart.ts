import { watch, type Ref } from 'vue'
import type { LocationQuery } from 'vue-router'
import { validPosition } from '../api/routeResult'

/** Parse the lon/lat start that the citizen home passes for live guidance. */
export function queryPosition(query: LocationQuery): [number, number] | undefined {
  const lon = typeof query.lon === 'string' ? Number(query.lon) : NaN
  const lat = typeof query.lat === 'string' ? Number(query.lat) : NaN
  const position: [number, number] = [lon, lat]
  return Number.isFinite(lon) && Number.isFinite(lat) && validPosition(position) ? position : undefined
}

/**
 * Use the passed point as the manual start of a current (live) scenario and calculate the route once the forecast
 * is verified. It runs once per incident and never applies to synthetic or historical scenarios.
 */
export function useQueryStart(options: {
  query: () => LocationQuery
  incidentId: Ref<string>
  currentScenario: Ref<boolean>
  forecastReady: () => boolean
  confirmManual: (longitude: number, latitude: number) => void
  calculate: () => unknown
}) {
  let applied = ''
  watch([options.incidentId, options.currentScenario, options.forecastReady], ([incident, current, ready]) => {
    const position = queryPosition(options.query())
    if (!position || !incident || !current || !ready || applied === incident) return
    applied = incident
    options.confirmManual(...position)
    void options.calculate()
  }, { immediate: true })
}
