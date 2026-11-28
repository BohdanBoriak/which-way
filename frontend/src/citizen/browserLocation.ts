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

export function readBrowserLocation(): Promise<LocationSelection> {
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
    }, { maximumAge: 0, timeout: 10000, enableHighAccuracy: true })
  })
}
