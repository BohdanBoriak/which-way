import { validPosition } from '../api/routeResult'
import type { Position } from '../api/types'

export type BrowserLocationIssue = 'unsupported' | 'insecure' | 'permission_denied' | 'position_unavailable' | 'timeout'
export type LocationSelection = {
  coordinates: Position
  source: 'geolocation' | 'manual'
  accuracy?: number
  timestamp: number
}

export class BrowserLocationError extends Error {
  constructor(readonly issue: BrowserLocationIssue) {
    super(issue)
  }
}

export function locationAvailability(): BrowserLocationIssue | undefined {
  if (!window.isSecureContext) return 'insecure'
  if (!navigator.geolocation) return 'unsupported'
}

export const preferredMapAccuracy = 100
export const quickMapPosition: PositionOptions = { maximumAge: 30_000, timeout: 5_000, enableHighAccuracy: false }

// Existing route requests keep a fresh, high-accuracy fix. A cached map position is display-only.
export function readBrowserLocation(
  options: PositionOptions = { maximumAge: 0, timeout: 10_000, enableHighAccuracy: true },
): Promise<LocationSelection & { source: 'geolocation'; accuracy: number }> {
  return new Promise((resolve, reject) => {
    const unavailable = locationAvailability()
    if (unavailable) {
      reject(new BrowserLocationError(unavailable))
      return
    }
    navigator.geolocation.getCurrentPosition(({ coords, timestamp }) => {
      const coordinates = [coords.longitude, coords.latitude]
      if (!validPosition(coordinates) || !Number.isFinite(coords.accuracy) || coords.accuracy < 0
        || !Number.isFinite(timestamp) || timestamp < 0 || !Number.isFinite(new Date(timestamp).getTime())) {
        reject(new BrowserLocationError('position_unavailable'))
        return
      }
      resolve({ coordinates, source: 'geolocation', accuracy: coords.accuracy, timestamp })
    }, ({ code }) => {
      const issue = code === 1 ? 'permission_denied' : code === 3 ? 'timeout' : 'position_unavailable'
      reject(new BrowserLocationError(issue))
    }, options)
  })
}

export type ManualCoordinatesResult =
  | { ok: true; position: Position }
  | { ok: false; field: 'latitude' | 'longitude'; message: string }

function coordinate(text: string, limit: number) {
  const value = text.trim().replace(/\s+/g, '').replace(',', '.')
  if (!/^[+-]?(\d+(\.\d*)?|\.\d+)$/.test(value)) return undefined
  const number = Number(value)
  return Number.isFinite(number) && Math.abs(number) <= limit ? number : undefined
}

/** Validate typed decimal degrees (a comma decimal separator is accepted) for the no-map fallback. */
export function parseManualCoordinates(latitude: string, longitude: string): ManualCoordinatesResult {
  const lat = coordinate(latitude, 90)
  if (lat === undefined) return { ok: false, field: 'latitude', message: 'Enter a latitude between -90 and 90, for example 50.4501.' }
  const lon = coordinate(longitude, 180)
  if (lon === undefined) return { ok: false, field: 'longitude', message: 'Enter a longitude between -180 and 180, for example 30.5234.' }
  const position: Position = [lon, lat]
  return validPosition(position) ? { ok: true, position }
    : { ok: false, field: 'latitude', message: 'These coordinates are not valid.' }
}
