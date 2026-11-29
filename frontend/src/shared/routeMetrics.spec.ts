import { expect, it } from 'vitest'
import type { RouteResult } from '../api/types'
import { formatAverageSpeed, formatDistance, verificationText } from './routeMetrics'

it('uses metres below one kilometre and shows one decimal in kilometres', () => {
  expect(formatDistance(850)).toBe('850 m')
  expect(formatDistance(1000)).toBe('1.0 km')
  expect(formatDistance(3886.6)).toBe('3.9 km')
})

it('calculates average speed from the same route distance and duration', () => {
  expect(formatAverageSpeed(3886.6, 689)).toBe('20.3 km/h')
  expect(formatAverageSpeed(100, 0)).toBeUndefined()
})

it('names an unverified destination, distinguishing safe points', () => {
  const route = {
    status: 'route_found', forecast_id: 'f', warnings: [], distance_m: 1, duration_s: 1, estimated_arrival_time: '2020-04-05T09:00:00Z',
    geometry: { type: 'LineString', coordinates: [[30, 51], [30.1, 51.1]] },
    destination: { destination_id: 'd', name: 'Ivankiv', source: 'osm', provenance: 'observed', verification_status: 'unverified',
      position: { type: 'Point', coordinates: [30.1, 51.1] } },
  } as Extract<RouteResult, { status: 'route_found' }>
  expect(verificationText(route)).toBe('Unverified destination')
  expect(verificationText({ ...route, destination: { ...route.destination, kind: 'safe_point' } })).toBe('Safe point · unverified')
  expect(verificationText({ ...route, destination: { ...route.destination, verification_status: 'officially_verified' } })).toBe('')
  expect(verificationText({ ...route, destination: { ...route.destination, verification_status: 'demonstration' } })).toBe('')
})
