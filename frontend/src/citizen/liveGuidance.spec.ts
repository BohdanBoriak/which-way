import { describe, expect, it } from 'vitest'
import { parseLiveGuidance } from './liveGuidance'
import { queryPosition } from './queryStart'

const ready = {
  status: 'ready', reason: null, scenario_id: 'scenario_live_x', incident_id: 'incident_1', forecast_id: 'forecast_1',
  hotspot: { position: { type: 'Point', coordinates: [30.5, 50.4] }, source_id: 'firms_viirs_noaa20_nrt',
    observed_at: '2026-11-28T10:53:00Z', confidence: 'nominal', frp_mw: 3 },
  distance_m: 1200, reused: false, limitations: ['Experimental decision-support prototype.'],
}

describe('live guidance', () => {
  it('accepts ready results and requires ids for ready and pending', () => {
    expect(parseLiveGuidance(ready)).toMatchObject({ status: 'ready', incidentId: 'incident_1', forecastId: 'forecast_1', distanceM: 1200 })
    expect(parseLiveGuidance({ ...ready, status: 'pending', forecast_id: null })).toBeUndefined()
    expect(parseLiveGuidance({ ...ready, status: 'no_live_hotspot', hotspot: null, incident_id: null, forecast_id: null, distance_m: null }))
      .toMatchObject({ status: 'no_live_hotspot', incidentId: null })
    expect(parseLiveGuidance({ ...ready, status: 'safe' })).toBeUndefined()
  })

  it('reads a valid lon/lat start from the query only', () => {
    expect(queryPosition({ lon: '30.5', lat: '50.4' })).toEqual([30.5, 50.4])
    expect(queryPosition({ lon: '300', lat: '50' })).toBeUndefined()
    expect(queryPosition({ lon: 'x', lat: '50' })).toBeUndefined()
    expect(queryPosition({})).toBeUndefined()
  })
})
