import { afterEach, describe, expect, it, vi } from 'vitest'
import apiFixtures from '../../../contracts/examples/api.json?raw'
import type { LocationSelection } from './browserLocation'
import { assessLocation } from './locationAssessment'

const { cases } = JSON.parse(apiFixtures)
const nearby = cases.location_nearby_observations.response
const active = cases.location_active_hazard.response
const noKnown = { ...nearby, status: 'no_known_hazards', observation_count: 0, observations: [] }
const timestamp = Date.UTC(2026, 10, 27, 11, 58, 35, 420)
const location: LocationSelection = { coordinates: [24.006, 49.01], source: 'geolocation', accuracy: 25, timestamp }

afterEach(() => vi.unstubAllGlobals())

describe('location assessment', () => {
  it.each([
    ['geolocation', 25],
    ['manual', undefined],
  ] as const)('posts the selected %s position with its capture time', async (source, accuracy) => {
    const fetch = vi.fn(async () => Response.json({ ...noKnown, position_source: source }))
    vi.stubGlobal('fetch', fetch)
    const { signal } = new AbortController()
    await expect(assessLocation({ ...location, source, accuracy }, signal)).resolves.toEqual({
      status: 'insufficient_coverage', reason: 'coverage_unverified',
    })
    expect(fetch).toHaveBeenCalledExactlyOnceWith('/api/location/assessment', expect.objectContaining({
      method: 'POST', cache: 'no-store', signal: expect.any(AbortSignal),
      body: JSON.stringify({
        position: { type: 'Point', coordinates: [24.006, 49.01] },
        source, accuracy_m: accuracy ?? null, observed_at: '2026-11-27T11:58:35.420Z',
      }),
    }))
  })

  it.each([
    [active, { status: 'active_hazard', incidentId: active.incident_id }],
    [nearby, { status: 'nearby_observations', count: 2, attribution: nearby.observation_data.attribution }],
    [noKnown, { status: 'insufficient_coverage', reason: 'coverage_unverified' }],
    [cases.location_insufficient_coverage.response, { status: 'insufficient_coverage' }],
    [cases.location_coverage_unverified.response, { status: 'insufficient_coverage', reason: 'coverage_unverified' }],
    [cases.location_unavailable.response, { status: 'unavailable' }],
  ])('maps the canonical status and reason from %#', async (reply, expected) => {
    vi.stubGlobal('fetch', vi.fn(async () => Response.json(reply)))
    const selected = { ...location, source: reply.position_source }
    await expect(assessLocation(selected, new AbortController().signal)).resolves.toMatchObject(expected)
  })

  it.each([
    { ...active, incident_id: 'bad/id' },
    { ...noKnown, reason: 'coverage_unverified' },
    { ...noKnown, assessed_at: '2026-02-30T10:00:00Z' },
    { ...noKnown, position_source: 'manual' },
    { ...nearby, observations: [] },
    { ...nearby, observations: [{ ...nearby.observations[0], position: { type: 'Point', coordinates: [24, 100] } }] },
    { status: 'unrecognized' },
    null,
  ])('defaults to unavailable for malformed response %#', async (reply) => {
    vi.stubGlobal('fetch', vi.fn(async () => Response.json(reply)))
    await expect(assessLocation(location, new AbortController().signal)).resolves.toEqual({ status: 'unavailable' })
  })

  it.each([
    () => new Response('invalid JSON'),
    () => Response.json(cases.location_invalid.response, { status: 422 }),
    () => { throw new Error('Network disconnected') },
  ])('defaults to unavailable for request failure %#', async (reply) => {
    vi.stubGlobal('fetch', vi.fn(async () => reply()))
    await expect(assessLocation(location, new AbortController().signal)).resolves.toEqual({ status: 'unavailable' })
  })
})
