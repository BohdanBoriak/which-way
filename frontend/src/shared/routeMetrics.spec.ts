import { expect, it } from 'vitest'
import { formatAverageSpeed, formatDistance } from './routeMetrics'

it('uses metres below one kilometre and shows one decimal in kilometres', () => {
  expect(formatDistance(850)).toBe('850 m')
  expect(formatDistance(1000)).toBe('1.0 km')
  expect(formatDistance(3886.6)).toBe('3.9 km')
})

it('calculates average speed from the same route distance and duration', () => {
  expect(formatAverageSpeed(3886.6, 689)).toBe('20.3 km/h')
  expect(formatAverageSpeed(100, 0)).toBeUndefined()
})
