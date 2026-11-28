import { describe, expect, it } from 'vitest'
import fixtures from '../../../contracts/examples/api.json?raw'
import { parseRouteResult } from './routeResult'
import type { RouteRequest } from './types'

const { cases } = JSON.parse(fixtures)
const request = cases.route_found.request as RouteRequest
const accepted = cases.route_found.response

describe('route response validation', () => {
  it.each(['route_found', 'no_route', 'insufficient_data'])('accepts the canonical %s response', (key) => {
    expect(parseRouteResult(cases[key].response, cases[key].request).status).toBe(key)
  })

  it.each([
    { status: 'unknown' }, { warnings: [42] }, { geometry: { type: 'LineString', coordinates: [[200, 49], [24, 49]] } },
    { duration_s: -1 }, { estimated_arrival_time: '2026-11-27T12:11:00Z' },
    { destination: { ...accepted.destination, verification_status: ['demonstration'] } },
  ])('rejects malformed or inconsistent route data %j', (change) => {
    expect(() => parseRouteResult({ ...accepted, ...change }, request)).toThrow('could not be verified')
  })

  it('rejects mismatched forecast and explicitly requested destination IDs', () => {
    expect(() => parseRouteResult({ ...accepted, forecast_id: 'old' }, request)).toThrow('different forecast')
    expect(() => parseRouteResult(accepted, { ...request, destination_id: 'another' })).toThrow('could not be verified')
  })
})
