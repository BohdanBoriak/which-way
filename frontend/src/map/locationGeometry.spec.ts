import { describe, expect, it } from 'vitest'
import { locationGeometry } from './locationGeometry'

describe('location display geometry', () => {
  it('draws the marker and a closed radius in meters around the recorded position', () => {
    const { features } = locationGeometry({ coordinates: [0, 0], source: 'geolocation', accuracy: 1000, timestamp: 0 })
    expect(features[1]?.geometry).toEqual({ type: 'Point', coordinates: [0, 0] })
    const area = features[0]?.geometry
    if (area?.type !== 'Polygon') throw new Error('Expected a polygon')
    const ring = area.coordinates[0]!
    expect(ring[0]?.[1]).toBeCloseTo(0.0089932, 6)
    expect(ring.at(-1)).toEqual(ring[0])
  })

  it('draws only a marker for a manually selected location', () => {
    expect(locationGeometry({ coordinates: [24, 49], source: 'manual', timestamp: 0 }).features).toEqual([
      { type: 'Feature', geometry: { type: 'Point', coordinates: [24, 49] }, properties: {} },
    ])
  })
})
