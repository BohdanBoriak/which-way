import { describe, expect, it, vi } from 'vitest'
import type { MapLibreMap } from 'maplibre-gl'
import type { LineString } from '../api/types'
import { riskColors } from '../api/routeRisk'
import { addForecastLayers, mapFeatures, neutralRouteColor } from './layers'

const route: LineString = { type: 'LineString', coordinates: [[24.006, 49.01], [24.012, 49.011]] }
const other: LineString = { type: 'LineString', coordinates: [[24.006, 49.01], [24.02, 49.02]] }
const drawn = (...args: Parameters<typeof mapFeatures>) => mapFeatures(...args).features
  .filter(({ properties }) => properties?.role === 'route' || properties?.role === 'route_alternative')
  .map(({ properties }) => properties)

describe('route styles', () => {
  it('preserves walking risk colours', () => {
    for (const risk of ['safe', 'caution', 'unsafe'] as const) {
      expect(drawn(undefined, 0, route, undefined, undefined, 0, undefined, undefined, false, undefined, risk, [], 'walking'))
        .toEqual([{ role: 'route', mode: 'walking', color: riskColors[risk] }])
    }
  })

  it('preserves driving risk colours', () => {
    const style = (risk: 'safe' | 'caution' | 'unsafe') =>
      drawn(undefined, 0, route, undefined, undefined, 0, undefined, undefined, false, undefined, risk)[0]
    expect(style('safe')).toMatchObject({ mode: 'driving', color: riskColors.safe })
    expect(style('caution')).toMatchObject({ mode: 'driving', color: riskColors.caution })
    expect(style('unsafe')).toMatchObject({ mode: 'driving', color: riskColors.unsafe })
  })

  it('uses a neutral solid line when no risk is attached', () => {
    expect(drawn(undefined, 0, route)).toEqual([{ role: 'route', mode: 'driving', color: neutralRouteColor }])
  })

  it('uses a solid driving line and walking symbols whose size and spacing follow zoom', () => {
    const map = { addLayer: vi.fn(), addImage: vi.fn(), addSource: vi.fn() }
    addForecastLayers(map as unknown as MapLibreMap)
    const layer = (id: string) => map.addLayer.mock.calls.find(([spec]) => spec.id === id)?.[0]
    expect(layer('route').paint['line-width'][0]).toBe('interpolate')
    expect(layer('route-outline').paint['line-width'][0]).toBe('interpolate')
    expect(layer('route').paint['line-dasharray']).toBeUndefined()
    for (const id of ['route-walk', 'route-alternative-walk']) {
      expect(layer(id)).toMatchObject({ type: 'symbol', layout: {
        'symbol-placement': 'line', 'icon-image': 'route-dot',
      } })
      expect(layer(id).layout['symbol-spacing'][0]).toBe('interpolate')
      expect(layer(id).layout['icon-size'][0]).toBe('interpolate')
    }
    expect(map.addImage).toHaveBeenCalledWith('route-dot', expect.any(Object), { sdf: true, pixelRatio: 2 })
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
