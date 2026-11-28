import { describe, expect, it } from 'vitest'
import type { RouteResult } from '../../api/types'
import { actionState, initialAction, transition, type ActionEvent } from './engine'
import fixture from '../../../../contracts/examples/api.json?raw'

const { cases } = JSON.parse(fixture)
const found = cases.route_found.response as RouteResult
const primary = found.forecast_id
const apply = (...events: ActionEvent[]) => events.reduce(transition, initialAction)
const active = apply({ type: 'forecast_changed', forecastId: primary }, { type: 'forecast_confirmed', forecastId: primary }, { type: 'route_resolved', route: found })

describe('Citizen Action Engine', () => {
  it('opens and acknowledges a demo alert before a forecast exists', () => {
    expect(actionState(initialAction)).toBe('forecast_unavailable')
    const alert = transition(initialAction, { type: 'demo_alert_opened' })
    expect(actionState(alert)).toBe('alert_received')
    expect(actionState(transition(alert, { type: 'demo_alert_acknowledged' }))).toBe('forecast_unavailable')
    const pending = apply({ type: 'forecast_changed', forecastId: primary })
    expect(actionState(pending)).toBe('forecast_unavailable')
    expect(transition(pending, { type: 'route_resolved', route: found })).toBe(pending)
    expect(actionState(transition(pending, { type: 'forecast_confirmed', forecastId: primary }))).toBe('location_required')
  })

  it('advances from a matched route to evacuation and confirmed arrival', () => {
    expect(actionState(active)).toBe('route_available')
    const evacuating = transition(active, { type: 'evacuation_started' })
    expect(actionState(evacuating)).toBe('evacuating')
    const arrived = transition(evacuating, { type: 'arrival_confirmed' })
    expect(actionState(arrived)).toBe('arrived')
    expect(arrived.route).toBeNull()
  })

  it('invalidates on forecast replacement, rejects an old response, and accepts a new outcome', () => {
    const changed = transition(active, { type: 'forecast_changed', forecastId: 'replacement' })
    expect(actionState(changed)).toBe('route_invalidated')
    expect(changed.route).toBeNull()
    expect(transition(changed, { type: 'route_resolved', route: found })).toBe(changed)
    const ready = transition(changed, { type: 'forecast_confirmed', forecastId: 'replacement' })
    const updated = transition(ready, { type: 'route_resolved', route: { ...found, forecast_id: 'replacement' } })
    expect(actionState(updated)).toBe('route_available')
  })

  it('retains explicit no-route and insufficient-data outcomes without restoring old guidance', () => {
    for (const [key, state] of [['no_route', 'no_route'], ['insufficient_data', 'insufficient_data']] as const) {
      const changed = transition(active, { type: 'forecast_changed', forecastId: 'replacement' })
      const ready = transition(changed, { type: 'forecast_confirmed', forecastId: 'replacement' })
      const outcome = { ...cases[key].response, forecast_id: 'replacement' } as RouteResult
      expect(actionState(transition(ready, { type: 'route_resolved', route: outcome }))).toBe(state)
    }
    const changed = transition(active, { type: 'route_request_changed' })
    expect(actionState(changed)).toBe('route_invalidated')
    expect(changed.route).toBeNull()
  })

  it('clears the route on connection loss and keeps it invalidated after reconnection', () => {
    const offline = transition(active, { type: 'connection_changed', connected: false })
    expect(actionState(offline)).toBe('connection_lost')
    expect(offline.route).toBeNull()
    expect(transition(offline, { type: 'route_resolved', route: found })).toBe(offline)
    expect(actionState(transition(offline, { type: 'connection_changed', connected: true }))).toBe('route_invalidated')
  })

  it('separates stale data from connection state and requires a fresh route after recovery', () => {
    const stale = transition(active, { type: 'freshness_changed', stale: true })
    expect(actionState(stale)).toBe('data_stale')
    expect(transition(stale, { type: 'route_resolved', route: found })).toBe(stale)
    const offline = transition(stale, { type: 'connection_changed', connected: false })
    expect(actionState(offline)).toBe('connection_lost')
    expect(actionState(transition(stale, { type: 'freshness_changed', stale: false }))).toBe('route_invalidated')
  })

  it('gives official instructions priority and keeps assistance reachable', () => {
    const official = transition(active, { type: 'official_instruction_changed', instruction: 'Official instruction' })
    expect(actionState(official)).toBe('alert_received')
    expect(official.route).toBeNull()
    expect(transition(official, { type: 'route_resolved', route: found })).toBe(official)
    const help = transition(official, { type: 'assistance_changed', needed: true })
    expect(actionState(help)).toBe('assistance_required')
    expect(actionState(transition(help, { type: 'assistance_changed', needed: false }))).toBe('alert_received')
    expect(actionState(transition(official, { type: 'official_instruction_changed', instruction: null }))).toBe('route_invalidated')
  })
})
