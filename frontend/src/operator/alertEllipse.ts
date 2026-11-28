import type { Position } from '../api/types'
import type { ForecastData } from '../map/artifacts'

export type AlertEllipse = {
  center: Position
  semi_major_axis_m: number
  semi_minor_axis_m: number
  /** Major-axis direction in degrees from east toward north, within [-90, 90). */
  azimuth_deg: number
}

const earthRadius = 6371008.8
const minimumAxis = 50

/** Normalizes an axis direction to the CAMF range [-90, 90). */
export function normalizeAzimuth(degrees: number) {
  const value = ((((degrees + 90) % 180) + 180) % 180) - 90
  return Object.is(value, -0) ? 0 : value
}

/**
 * Encloses every vertex in an ellipse. Each candidate orientation takes the vertex bounding box in the
 * rotated frame and scales its half-widths until all vertices fit. The smallest-area candidate wins.
 * An ellipse is convex, so covering the vertices also covers the polygons.
 */
export function fitEllipse(points: readonly Position[], stepDeg = 0.25): AlertEllipse | undefined {
  const valid = points.filter(([lon, lat]) => Number.isFinite(lon) && Number.isFinite(lat))
  if (!valid.length) return undefined
  const lon0 = valid.reduce((sum, [lon]) => sum + lon, 0) / valid.length
  const lat0 = valid.reduce((sum, [, lat]) => sum + lat, 0) / valid.length
  const kx = earthRadius * Math.PI / 180 * Math.cos(lat0 * Math.PI / 180)
  const ky = earthRadius * Math.PI / 180
  const xy = valid.map(([lon, lat]) => [(lon - lon0) * kx, (lat - lat0) * ky] as const)
  const angles: number[] = [0]
  for (let angle = stepDeg; angle <= 90; angle += stepDeg) angles.push(angle, -angle)

  let best: { area: number; angle: number; u: number; v: number; a: number; b: number } | undefined
  for (const angle of angles) {
    if (angle >= 90) continue
    const t = angle * Math.PI / 180
    const cos = Math.cos(t)
    const sin = Math.sin(t)
    let uMin = Infinity, uMax = -Infinity, vMin = Infinity, vMax = -Infinity
    const uv = xy.map(([x, y]) => {
      const u = x * cos + y * sin
      const v = -x * sin + y * cos
      uMin = Math.min(uMin, u); uMax = Math.max(uMax, u)
      vMin = Math.min(vMin, v); vMax = Math.max(vMax, v)
      return [u, v] as const
    })
    const uc = (uMin + uMax) / 2
    const vc = (vMin + vMax) / 2
    const a0 = Math.max((uMax - uMin) / 2, minimumAxis)
    const b0 = Math.max((vMax - vMin) / 2, minimumAxis)
    const scale = Math.max(1, ...uv.map(([u, v]) => Math.hypot((u - uc) / a0, (v - vc) / b0)))
    const area = a0 * b0 * scale * scale
    if (!best || area < best.area * (1 - 1e-9)) best = { area, angle, u: uc, v: vc, a: a0 * scale, b: b0 * scale }
  }
  if (!best) return undefined
  const t = best.angle * Math.PI / 180
  const x = best.u * Math.cos(t) - best.v * Math.sin(t)
  const y = best.u * Math.sin(t) + best.v * Math.cos(t)
  const swap = best.b > best.a
  return {
    center: [Number((lon0 + x / kx).toFixed(6)), Number((lat0 + y / ky).toFixed(6))],
    semi_major_axis_m: Math.ceil(Math.max(best.a, best.b)),
    semi_minor_axis_m: Math.ceil(Math.min(best.a, best.b)),
    azimuth_deg: Number(normalizeAzimuth(best.angle + (swap ? 90 : 0)).toFixed(4)),
  }
}

/** Forecast frame used for the alert area: the selected frame, or the full horizon at offset zero. */
export function alertFrameOffset(data: ForecastData, offset: number) {
  return offset > 0 ? offset : data.manifest.forecast_horizon_s
}

/** Vertices of every hazard polygon published at or before the given frame. */
export function hazardVertices(data: ForecastData, throughOffset: number): Position[] {
  const hazard = data.layers.find((layer) => layer.role === 'hazard_forecast')
  if (!hazard || hazard.role !== 'hazard_forecast') return []
  const points: Position[] = []
  for (const feature of hazard.features) {
    if (feature.properties.offset_s > throughOffset) continue
    const geometry = feature.geometry
    const polygons = geometry.type === 'Polygon' ? [geometry.coordinates] : geometry.coordinates
    for (const polygon of polygons) for (const ring of polygon) for (const [lon, lat] of ring) points.push([lon, lat])
  }
  return points
}

/** CAMF accepts whole-minute onsets. The prefill takes the minute at or before the reference time. */
export function minuteOnset(timestamp: string) {
  const time = Math.floor(Date.parse(timestamp) / 60000) * 60000
  return new Date(time).toISOString().replace(/\.000Z$/, 'Z')
}

/** Expected duration from the horizon, kept off the open CAMF band boundaries. */
export function alertDuration(horizonS: number) {
  const value = Math.min(Math.max(1, Math.round(horizonS)), 86399)
  return value === 21600 || value === 43200 ? value - 1 : value
}
