import { describe, expect, it } from 'vitest'
import { parseLiveGuidance, withinThreatRadius } from './liveGuidance'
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

describe('false-trigger guard', () => {
  it('offers a live route only within the threat radius', () => {
    expect(withinThreatRadius([4200, 2950])).toBe(true)
    expect(withinThreatRadius([3000])).toBe(true)
    expect(withinThreatRadius([3001, 4200])).toBe(false)
    expect(withinThreatRadius([])).toBe(false)
  })

  it('parses a no_nearby_threat result with the detection and the radius', () => {
    const parsed = parseLiveGuidance({
      status: 'no_nearby_threat', reason: null, scenario_id: null, incident_id: null, forecast_id: null,
      hotspot: {
        position: { type: 'Point', coordinates: [24.018, 49.026] }, source_id: 'firms_viirs_noaa20_nrt',
        observed_at: '2026-11-27T10:53:00Z', confidence: 'nominal', frp_mw: 16.6,
      },
      distance_m: 4109, reused: false, limitations: ['Experimental.'], threat_radius_m: 3000,
    })
    expect(parsed).toMatchObject({ status: 'no_nearby_threat', distanceM: 4109, threatRadiusM: 3000, incidentId: null })
  })
})
