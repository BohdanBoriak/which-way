import { describe, expect, it } from 'vitest'
import fixtures from '../../../contracts/examples/api.json?raw'
import { ApiError } from './client'
import { layerUpdatedAt, parseLiveFires } from './liveFires'

const { cases } = JSON.parse(fixtures) as { cases: Record<string, { response: Record<string, unknown> }> }
const available = () => structuredClone(cases.live_fires_available!.response) as Record<string, any>
const unavailable = () => structuredClone(cases.live_fires_unavailable!.response) as Record<string, any>

function rejects(value: unknown) {
  try {
    parseLiveFires(value)
  } catch (error) {
    expect(error).toBeInstanceOf(ApiError)
    expect((error as ApiError).code).toBe('invalid_response')
    return
  }
  throw new Error('Expected the response to be rejected')
}

describe('parseLiveFires', () => {
  it('accepts the available contract fixture', () => {
    const layer = parseLiveFires(available())
    expect(layer.status).toBe('available')
    expect(layer.reason).toBeNull()
    expect(layer.count).toBe(3)
    expect(layer.hotspots[0]).toEqual({
      coordinates: [24.0512, 49.0213], sourceId: 'firms_viirs_noaa20_nrt', observedAt: '2026-11-27T11:00:00Z',
      confidence: 'high', frpMw: 18.4,
    })
    expect(layer.hotspots[2]?.frpMw).toBeNull()
    expect(layerUpdatedAt(layer)).toBe('2026-11-27T11:20:00Z')
  })

  it('accepts the unavailable contract fixture without hotspots', () => {
    const layer = parseLiveFires(unavailable())
    expect([layer.status, layer.reason, layer.hotspots.length]).toEqual(['unavailable', 'provider_unavailable', 0])
    expect(layerUpdatedAt(layer)).toBeUndefined()
  })

  it('accepts stale-only data that is still available', () => {
    const value = available()
    value.reason = 'observations_stale'
    expect(parseLiveFires(value).reason).toBe('observations_stale')
  })

  it('accepts a truncated layer only when features are fewer than count', () => {
    const value = available()
    value.count = 4500
    value.truncated = true
    expect(parseLiveFires(value).truncated).toBe(true)
    value.truncated = false
    rejects(value)
  })

  it.each([
    ['unknown status', (value: any) => { value.status = 'partial' }],
    ['unknown reason', (value: any) => { value.reason = 'cloudy' }],
    ['reason not allowed for available', (value: any) => { value.reason = 'provider_unavailable' }],
    ['unknown confidence', (value: any) => { value.features.features[0].properties.confidence = 'medium' }],
    ['unknown source status', (value: any) => { value.sources[0].status = 'ok' }],
    ['wrong provider', (value: any) => { value.provider = 'other' }],
    ['missing attribution', (value: any) => { delete value.attribution }],
    ['missing count', (value: any) => { delete value.count }],
    ['missing truncated', (value: any) => { delete value.truncated }],
    ['missing feature properties', (value: any) => { delete value.features.features[0].properties }],
    ['missing frp_mw', (value: any) => { delete value.features.features[0].properties.frp_mw }],
    ['negative frp', (value: any) => { value.features.features[0].properties.frp_mw = -1 }],
    ['observation time without Z', (value: any) => { value.features.features[0].properties.observed_at = '2026-11-27T11:00:00' }],
    ['observation time with offset', (value: any) => { value.features.features[0].properties.observed_at = '2026-11-27T13:00:00+02:00' }],
    ['source update without Z', (value: any) => { value.sources[0].updated_at = '2026-11-27T11:20:00' }],
    ['latest time without Z', (value: any) => { value.latest_observation_at = '2026-11-27 11:00' }],
    ['coordinates out of range', (value: any) => { value.features.features[0].geometry.coordinates = [200, 49] }],
    ['three coordinates', (value: any) => { value.features.features[0].geometry.coordinates = [24, 49, 0] }],
    ['non-point geometry', (value: any) => { value.features.features[0].geometry.type = 'LineString' }],
    ['not a feature collection', (value: any) => { value.features.type = 'Feature' }],
    ['count below features', (value: any) => { value.count = 1 }],
    ['fractional age', (value: any) => { value.max_observation_age_s = 1.5 }],
  ])('rejects %s', (_, change) => {
    const value = available()
    change(value)
    rejects(value)
  })

  it('rejects an unavailable layer that carries hotspots', () => {
    const value = unavailable()
    value.features.features = available().features.features
    value.count = 3
    rejects(value)
  })

  it.each([null, [], 'text', 42])('rejects a non-object response %s', (value) => rejects(value))
})
