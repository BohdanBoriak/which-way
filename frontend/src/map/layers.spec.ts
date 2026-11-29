import { describe, expect, it } from 'vitest'
import type { LineString } from '../api/types'
import { riskColors } from '../api/routeRisk'
import { mapFeatures, neutralRouteColor } from './layers'

const route: LineString = { type: 'LineString', coordinates: [[24.006, 49.01], [24.012, 49.011]] }
const other: LineString = { type: 'LineString', coordinates: [[24.006, 49.01], [24.02, 49.02]] }
const drawn = (...args: Parameters<typeof mapFeatures>) => mapFeatures(...args).features
  .filter(({ properties }) => properties?.role === 'route' || properties?.role === 'route_alternative')
  .map(({ properties }) => properties)

describe('route styles', () => {
  it('draws walking routes dotted regardless of risk', () => {
    for (const risk of ['safe', 'caution', 'unsafe'] as const) {
      expect(drawn(undefined, 0, route, undefined, undefined, 0, undefined, undefined, false, undefined, risk, [], 'walking'))
        .toEqual([{ role: 'route', mode: 'walking', color: riskColors[risk], dotted: true, dashed: false }])
    }
  })

  it('keeps driving solid when safe and dashed for caution or unsafe', () => {
    const style = (risk: 'safe' | 'caution' | 'unsafe') =>
      drawn(undefined, 0, route, undefined, undefined, 0, undefined, undefined, false, undefined, risk)[0]
    expect(style('safe')).toMatchObject({ mode: 'driving', dotted: false, dashed: false })
    expect(style('caution')).toMatchObject({ dotted: false, dashed: true })
    expect(style('unsafe')).toMatchObject({ dotted: false, dashed: true, color: riskColors.unsafe })
  })

  it('uses a neutral solid line when no risk is attached', () => {
    expect(drawn(undefined, 0, route)).toEqual([{ role: 'route', mode: 'driving', color: neutralRouteColor, dotted: false, dashed: false }])
  })

  it('draws the other mode as a thin alternative in that mode’s style, only next to a selected route', () => {
    expect(drawn(undefined, 0, route, undefined, undefined, 0, undefined, undefined, false, undefined, 'safe', [], 'walking', other)[0])
      .toEqual({ role: 'route_alternative', dotted: false })
    expect(drawn(undefined, 0, route, undefined, undefined, 0, undefined, undefined, false, undefined, 'safe', [], 'driving', other)[0])
      .toEqual({ role: 'route_alternative', dotted: true })
    expect(drawn(undefined, 0, undefined, undefined, undefined, 0, undefined, undefined, false, undefined, 'safe', [], 'driving', other))
      .toEqual([])
  })
})
