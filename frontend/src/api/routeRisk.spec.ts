import { describe, expect, it } from 'vitest'
import { comparisonProblem, destinationAtRisk, riskLabels, riskSummary, routeRisk } from './routeRisk'
import type { RouteResult } from './types'

const found: RouteResult = {
  status: 'route_found', forecast_id: 'forecast_1', warnings: [],
  destination: { destination_id: 'destination_1', name: 'Prypiat', source: 'osm', provenance: 'observed',
    verification_status: 'unverified', position: { type: 'Point', coordinates: [30.05, 51.4] } },
  geometry: { type: 'LineString', coordinates: [[30, 51], [30.05, 51.4]] },
  distance_m: 3887, duration_s: 480, estimated_arrival_time: '2020-04-23T19:08:00Z',
}

describe('route risk', () => {
  it('never labels a route as plainly safe', () => {
    expect(Object.values(riskLabels)).not.toContain('Safe')
    expect(riskLabels.safe).toBe('No modeled fire on this route within the forecast')
    expect(riskSummary(routeRisk({ ...found, risk: { level: 'safe', reasons: [] } }), found)).toBe('')
  })

  it('uses structured risk in preference to legacy warning classifications', () => {
    const route: RouteResult = { ...found, warnings: ['Destination chosen outside the modeled fire spread.'],
      risk: { level: 'unsafe', reasons: [{ code: 'destination_at_risk', severity: 'unsafe', message: 'Fire may reach the destination.',
        at: '2020-04-23T19:51:00Z' }] } }
    const risk = routeRisk(route)
    expect(risk).toEqual(route.risk)
    expect(destinationAtRisk(risk)).toBe(true)
    expect(riskSummary(risk, route)).toBe('The destination may be reached by the modeled fire.')
  })

  it('shows the highest-severity structured reason before informational ones', () => {
    const route: RouteResult = { ...found, risk: { level: 'caution', reasons: [
      { code: 'outside_modeled_spread', severity: 'info', message: 'The destination is outside the modeled spread.' },
      { code: 'near_active_detection', severity: 'caution', message: 'Detection near the route.' },
    ] } }
    expect(riskSummary(routeRisk(route), route)).toBe('The route passes near a satellite fire detection.')
  })

  it('keeps legacy destination, attachment and coverage warnings visible', () => {
    const route: RouteResult = { ...found, origin_attachment_m: 30, warnings: [
      'The forecast does not cover the surroundings of destination Prypiat; its exposure to the fire is unknown.',
      'Destination Prypiat may be reached by the modeled fire at 19:51 UTC.',
    ] }
    const risk = routeRisk(route)
    expect(risk.level).toBe('caution')
    expect(risk.reasons.map(({ code }) => code)).toEqual([
      'destination_at_risk', 'destination_unknown_coverage', 'access_leg_unevaluated',
    ])
  })

  it('requires positive forecast evidence before showing a green legacy label', () => {
    expect(routeRisk(found).level).toBe('caution')
    const risk = routeRisk({ ...found, warnings: ['Destination chosen outside the modeled fire spread within the 6 h forecast.'] })
    expect(risk.level).toBe('safe')
    expect(riskLabels[risk.level]).toBe('No modeled fire on this route within the forecast')
  })

  it('shows the route refusal and translates the comparison blocker', () => {
    const route: RouteResult = { status: 'no_route', forecast_id: 'forecast_1', warnings: [], reason: 'No road remains usable.' }
    const risk = routeRisk(route)
    expect(risk.level).toBe('unsafe')
    expect(riskSummary(risk, route)).toBe(route.reason)
    expect(comparisonProblem({ strategy: 'fastest', outcome: 'no_route',
      first_blocking_constraint: { code: 'hazard_deadline', edge_id: 'edge_1' } }))
      .toMatch(/before the modeled fire arrival/)
  })
})
