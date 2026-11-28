import { describe, expect, it } from 'vitest'
import fixtures from '../../../contracts/examples/api.json?raw'
import { parseComparedRoutes, parseRouteResult } from './routeResult'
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

describe('operator route comparisons', () => {
  const explanation = {
    destination_id: accepted.destination.destination_id,
    comparisons: [
      { strategy: 'fastest', outcome: 'no_route', duration_s: 10, minimum_time_margin_s: -5.2, first_blocking_constraint: {
        code: 'hazard_deadline', edge_id: 'edge_a', margin_s: 60, exit_time: '2026-11-27T12:12:01.123456Z',
      } },
      { strategy: 'static', outcome: 'not_evaluated' },
      { strategy: 'adaptive', outcome: 'route_found' },
    ],
  }
  it('preserves signed raw margins, unavailable values and the backend Adaptive geometry', () => {
    const result = parseComparedRoutes({ ...accepted, explanation }, request)
    expect(result.explanation).toEqual(explanation)
    expect(result.route).toMatchObject({ geometry: accepted.geometry })
    expect(result.explanation?.comparisons[1]?.minimum_time_margin_s).toBeUndefined()
    expect(result.explanation?.comparisons[0]?.first_blocking_constraint?.margin_s).toBe(60)
  })
  it('accepts the base response when no preview explanation is returned', () => {
    expect(parseComparedRoutes(accepted, request).explanation).toBeUndefined()
  })
  it('rejects invalid comparison order, mismatched destination and bogus diagnostics', () => {
    expect(() => parseComparedRoutes({ ...accepted, explanation: { ...explanation, destination_id: 'elsewhere' } }, request))
      .toThrow('comparison could not be verified')
    expect(() => parseComparedRoutes({ ...accepted, explanation: { ...explanation, comparisons: [...explanation.comparisons].reverse() } }, request))
      .toThrow('comparison could not be verified')
    const [first, ...rest] = explanation.comparisons
    const invalid = { ...first, first_blocking_constraint: { ...first?.first_blocking_constraint, exit_time: '2026-11-31T12:00:00Z' } }
    expect(() => parseComparedRoutes({ ...accepted, explanation: { ...explanation, comparisons: [invalid, ...rest] } }, request))
      .toThrow('comparison could not be verified')
  })
})
