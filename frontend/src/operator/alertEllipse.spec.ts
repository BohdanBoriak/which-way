import { describe, expect, it } from 'vitest'
import type { Position } from '../api/types'
import type { ForecastData } from '../map/artifacts'
import { alertDuration, fitEllipse, hazardVertices, minuteOnset, normalizeAzimuth } from './alertEllipse'

const lat0 = 51.4
const lon0 = 30.0
const ky = 6371008.8 * Math.PI / 180
const kx = ky * Math.cos(lat0 * Math.PI / 180)
const toLonLat = (x: number, y: number): Position => [lon0 + x / kx, lat0 + y / ky]
const rotate = (x: number, y: number, deg: number) => {
  const t = deg * Math.PI / 180
  return [x * Math.cos(t) - y * Math.sin(t), x * Math.sin(t) + y * Math.cos(t)] as const
}
const rectangle = (halfW: number, halfH: number, deg = 0) =>
  ([[-halfW, -halfH], [halfW, -halfH], [halfW, halfH], [-halfW, halfH]] as const)
    .map(([x, y]) => toLonLat(...rotate(x, y, deg)))

function inside(ellipse: NonNullable<ReturnType<typeof fitEllipse>>, point: Position) {
  const cx = (ellipse.center[0] - lon0) * kx
  const cy = (ellipse.center[1] - lat0) * ky
  const x = (point[0] - lon0) * kx - cx
  const y = (point[1] - lat0) * ky - cy
  const t = ellipse.azimuth_deg * Math.PI / 180
  const u = x * Math.cos(t) + y * Math.sin(t)
  const v = -x * Math.sin(t) + y * Math.cos(t)
  return (u / ellipse.semi_major_axis_m) ** 2 + (v / ellipse.semi_minor_axis_m) ** 2 <= 1 + 1e-6
}

describe('fitEllipse', () => {
  it('fits an axis-aligned rectangle with the minimum circumscribed ellipse', () => {
    const points = rectangle(2000, 500)
    const ellipse = fitEllipse(points)!
    expect(ellipse.azimuth_deg).toBe(0)
    expect(ellipse.semi_major_axis_m).toBeCloseTo(2000 * Math.SQRT2, -1)
    expect(ellipse.semi_minor_axis_m).toBeCloseTo(500 * Math.SQRT2, -1)
    expect(ellipse.center[0]).toBeCloseTo(lon0, 5)
    expect(ellipse.center[1]).toBeCloseTo(lat0, 5)
    expect(points.every((point) => inside(ellipse, point))).toBe(true)
  })

  it('orients a north-south rectangle at -90 degrees', () => {
    const ellipse = fitEllipse(rectangle(300, 1500))!
    expect(ellipse.azimuth_deg).toBe(-90)
    expect(ellipse.semi_major_axis_m).toBeGreaterThan(ellipse.semi_minor_axis_m)
  })

  it.each([30, -45, 60, 75])('recovers a rectangle rotated %d degrees east toward north', (deg) => {
    const points = rectangle(3000, 800, deg)
    const ellipse = fitEllipse(points)!
    expect(ellipse.azimuth_deg).toBeCloseTo(deg, 0)
    expect(ellipse.semi_major_axis_m / ellipse.semi_minor_axis_m).toBeCloseTo(3000 / 800, 1)
    expect(points.every((point) => inside(ellipse, point))).toBe(true)
  })

  it('covers an irregular rotated shape and keeps the azimuth in [-90, 90)', () => {
    const shape = [[0, 0], [4000, 200], [5200, 1200], [3000, 1600], [800, 900], [2500, 700]] as const
    for (const deg of [-170, -95, -10, 100, 135, 179]) {
      const points = shape.map(([x, y]) => toLonLat(...rotate(x, y, deg)))
      const ellipse = fitEllipse(points)!
      expect(ellipse.azimuth_deg).toBeGreaterThanOrEqual(-90)
      expect(ellipse.azimuth_deg).toBeLessThan(90)
      expect(ellipse.semi_major_axis_m).toBeGreaterThanOrEqual(ellipse.semi_minor_axis_m)
      expect(points.every((point) => inside(ellipse, point))).toBe(true)
    }
  })

  it('gives a single point a small circle and rejects empty input', () => {
    const ellipse = fitEllipse([[lon0, lat0]])!
    expect(ellipse.semi_minor_axis_m).toBeGreaterThanOrEqual(50)
    expect(fitEllipse([])).toBeUndefined()
  })
})

it('normalizes axis directions to [-90, 90)', () => {
  expect(normalizeAzimuth(90)).toBe(-90)
  expect(normalizeAzimuth(-90)).toBe(-90)
  expect(normalizeAzimuth(120)).toBe(-60)
  expect(normalizeAzimuth(-135)).toBe(45)
  expect(normalizeAzimuth(180)).toBe(0)
})

it('rounds the onset to the minute and keeps durations off band boundaries', () => {
  expect(minuteOnset('2020-04-05T09:17:42Z')).toBe('2020-04-05T09:17:00Z')
  expect(minuteOnset('2020-04-05T09:17:00Z')).toBe('2020-04-05T09:17:00Z')
  expect(alertDuration(3600)).toBe(3600)
  expect(alertDuration(21600)).toBe(21599)
  expect(alertDuration(100000)).toBe(86399)
})

it('collects hazard vertices up to the selected frame', () => {
  const polygon = (offset: number, ring: Position[]) => ({
    type: 'Feature', properties: { offset_s: offset }, geometry: { type: 'Polygon', coordinates: [ring] },
  })
  const data = {
    manifest: { forecast_horizon_s: 3600 },
    layers: [{ role: 'hazard_forecast', features: [
      polygon(0, [[30, 51], [30.1, 51], [30, 51.1], [30, 51]]),
      { type: 'Feature', properties: { offset_s: 1800 }, geometry: { type: 'MultiPolygon', coordinates: [[[[31, 52], [31.1, 52], [31, 52]]]] } },
      polygon(3600, [[32, 53], [32.1, 53], [32, 53]]),
    ] }],
  } as unknown as ForecastData
  expect(hazardVertices(data, 0)).toHaveLength(4)
  expect(hazardVertices(data, 1800)).toHaveLength(7)
  expect(hazardVertices(data, 3600)).toHaveLength(10)
})
