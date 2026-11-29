import { describe, expect, it } from 'vitest'
import fixtures from '../../../contracts/examples/api.json?raw'
import { eligibleDestination, parseComparedRoutes, parseRouteOptions, parseRouteResult, verifyRouteDestination } from './routeResult'
import type { Destination, RouteRequest } from './types'

const { cases } = JSON.parse(fixtures)
const request = cases.route_found.request as RouteRequest
const accepted = cases.route_found.response

describe('route response validation', () => {
  it.each(['route_found', 'no_route', 'insufficient_data'])('accepts the canonical %s response', (key) => {
    expect(parseRouteResult(cases[key].response, cases[key].request).status).toBe(key)
  })

  it('accepts an attached origin distance and rejects an invalid one', () => {
    const attached = cases.route_found_attached_origin
    expect(parseRouteResult(attached.response, attached.request)).toMatchObject({ origin_attachment_m: 31.3 })
    const unavailable = { ...cases.no_route.response, origin_attachment_m: 120 }
    expect(parseRouteResult(unavailable, cases.no_route.request)).toMatchObject({ origin_attachment_m: 120 })
    for (const value of [-1, '31', null, Number.NaN]) {
      expect(() => parseRouteResult({ ...attached.response, origin_attachment_m: value }, attached.request)).toThrow('could not be verified')
      expect(() => parseRouteResult({ ...unavailable, origin_attachment_m: value }, cases.no_route.request)).toThrow('could not be verified')
    }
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

  it('rejects geometry on an unavailable result', () => {
    expect(() => parseRouteResult({ ...cases.no_route.response, geometry: accepted.geometry }, request)).toThrow('could not be verified')
  })

  it('requires one matching eligible destination backed by the publication', () => {
    const route = parseRouteResult(accepted, request)
    const destination = accepted.destination as Destination
    expect(() => verifyRouteDestination(route, 'synthetic', [destination])).not.toThrow()
    for (const points of [[], [destination, destination], [{ ...destination, source: 'unrelated' }]]) {
      expect(() => verifyRouteDestination(route, 'synthetic', points)).toThrow('destination could not be verified')
    }
    expect(() => verifyRouteDestination(route, 'current', [destination])).toThrow('destination could not be verified')
    const unverified = { ...destination, provenance: 'observed', verification_status: 'unverified' } as const
    const ineligible = parseRouteResult({ ...accepted, destination: unverified }, request)
    expect(() => verifyRouteDestination(ineligible, 'synthetic', [unverified])).toThrow('destination could not be verified')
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
        { strategy: 'adaptive', outcome: 'route_found', distance_m: 850 },
    ],
  }
  it('preserves signed raw margins, unavailable values and the backend Adaptive geometry', () => {
    const result = parseComparedRoutes({ ...accepted, explanation }, request)
    expect(result.explanation).toEqual(explanation)
    expect(result.route).toMatchObject({ geometry: accepted.geometry })
    expect(result.explanation?.comparisons[1]?.minimum_time_margin_s).toBeUndefined()
    expect(result.explanation?.comparisons[0]?.first_blocking_constraint?.margin_s).toBe(60)
    expect(result.explanation?.comparisons[2]?.distance_m).toBe(850)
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
    expect(() => parseComparedRoutes({ ...accepted, explanation: { ...explanation, comparisons: [{ ...first, geometry: accepted.geometry }, ...rest] } }, request))
      .toThrow('comparison could not be verified')
  })
})

describe('destination eligibility', () => {
  const real = {
    destination_id: 'emsr435_leliv', name: 'Leliv checkpoint', source: 'source_osm', provenance: 'observed',
    verification_status: 'unverified', position: { type: 'Point', coordinates: [30.1, 51.3] },
  } as Destination

  it('accepts unverified real destinations only in historical and live scenarios', () => {
    expect(eligibleDestination(real, 'historical')).toBe(true)
    expect(eligibleDestination(real, 'current')).toBe(true)
    expect(eligibleDestination(real, 'synthetic')).toBe(false)
  })
})

describe('car and walking route options', () => {
  const options = cases.route_options
  const body = options.request as Parameters<typeof parseRouteOptions>[1]

  it('accepts the canonical options response and parses each side for its own mode', () => {
    const parsed = parseRouteOptions(options.response, body)
    expect(parsed.driving).toMatchObject({ status: 'route_found', travel_mode: 'driving' })
    expect(parsed.walking).toMatchObject({ status: 'no_route', travel_mode: 'walking' })
  })

  it.each([
    ['a swapped echo', { driving: { ...options.response.driving, travel_mode: 'walking' } }],
    ['a missing echo', { walking: { ...options.response.walking, travel_mode: undefined } }],
    ['a missing side', { walking: undefined }],
    ['an invalid side', { walking: { ...options.response.walking, status: 'unknown' } }],
    ['an unexpected mode', { cycling: options.response.walking }],
  ])('rejects %s', (_, change) => {
    expect(() => parseRouteOptions({ ...options.response, ...change }, body)).toThrow('could not be verified')
  })

  it('rejects a side tagged with another forecast', () => {
    expect(() => parseRouteOptions({ ...options.response, walking: { ...options.response.walking, forecast_id: 'old' } }, body))
      .toThrow('different forecast')
  })

  it('rejects a single route whose travel mode echo differs from the request', () => {
    expect(() => parseRouteResult({ ...accepted, travel_mode: 'walking' }, request)).toThrow('could not be verified')
    expect(parseRouteResult({ ...accepted, travel_mode: 'driving' }, request).status).toBe('route_found')
  })
})
