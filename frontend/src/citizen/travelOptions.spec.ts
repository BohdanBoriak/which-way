import { describe, expect, it } from 'vitest'
import fixtures from '../../../contracts/examples/api.json?raw'
import type { RouteOptions, RouteResult, RouteRiskLevel } from '../api/types'
import { riskSummary, routeRisk } from '../api/routeRisk'
import { attachmentText, closestFireText, destinationFireText, destinationLabel, roadTypesText } from '../shared/routeMetrics'
import { arrivalText, defaultTravelMode, formatDuration, modeSupported, travelOption } from './travelOptions'

const { cases } = JSON.parse(fixtures)
const car = { ...cases.route_found.response, travel_mode: 'driving' } as RouteResult
const walk = cases.route_found_walking.response as RouteResult
const unsupported = cases.walking_mode_not_supported.response as RouteResult
const blocked = cases.route_options.response.walking as RouteResult

const withRisk = (route: RouteResult, level: RouteRiskLevel): RouteResult =>
  ({ ...route, risk: { level, reasons: [{ code: 'test', severity: level === 'safe' ? 'info' : level, message: `${level} test` }] } })
const pick = (driving: RouteResult, walking: RouteResult) => defaultTravelMode({ driving, walking } as RouteOptions)

describe('travel mode selection', () => {
  it('prefers the car when it is found and not riskier than walking', () => {
    expect(pick(withRisk(car, 'safe'), withRisk(walk, 'safe'))).toBe('driving')
    expect(pick(withRisk(car, 'caution'), withRisk(walk, 'caution'))).toBe('driving')
    expect(pick(withRisk(car, 'caution'), blocked)).toBe('driving')
  })

  it('selects walking when it is strictly better', () => {
    expect(pick(withRisk(car, 'caution'), withRisk(walk, 'safe'))).toBe('walking')
    expect(pick(blocked, withRisk(walk, 'caution'))).toBe('walking')
  })

  it('never auto-picks an unsafe option over a non-unsafe one', () => {
    expect(pick(withRisk(car, 'unsafe'), withRisk(walk, 'caution'))).toBe('walking')
    expect(pick(withRisk(car, 'caution'), withRisk(walk, 'unsafe'))).toBe('driving')
    expect(pick(withRisk(car, 'unsafe'), { ...unsupported, risk: undefined } as RouteResult)).toBe('walking')
  })

  it('keeps the car when neither option is usable', () => {
    const insufficient = cases.insufficient_data.response as RouteResult
    const noRoute = cases.no_route.response as RouteResult
    expect(pick(insufficient, { ...insufficient, travel_mode: 'walking' } as RouteResult)).toBe('driving')
    expect(pick(withRisk(car, 'unsafe'), withRisk(walk, 'unsafe'))).toBe('driving')
    expect(pick(noRoute, unsupported)).toBe('driving')
    expect(travelOption('driving', insufficient)).toMatchObject({ available: true, label: 'Not enough data' })
  })

  it('never selects an unsupported walking mode', () => {
    expect(modeSupported(unsupported)).toBe(false)
    expect(modeSupported(walk)).toBe(true)
    expect(pick(withRisk(car, 'unsafe'), unsupported)).toBe('driving')
    expect(pick(blocked, unsupported)).toBe('driving')
  })
})

describe('travel option summaries', () => {
  it('shows mode, duration, short risk label and the primary reason', () => {
    expect(travelOption('driving', { ...car, duration_s: 689 } as RouteResult)).toMatchObject({ name: 'Car', duration: '11 min 29 s', label: 'No modeled fire', available: true })
    expect(travelOption('walking', { ...walk, duration_s: 3000 } as RouteResult)).toMatchObject({ name: 'Walk', duration: '50 min', level: 'safe' })
    expect(travelOption('walking', blocked)).toMatchObject({ label: 'No route', level: 'unsafe', available: true })
    expect(travelOption('walking', blocked).reason).not.toBe('')
  })

  it('disables walking where the area has no walkable data', () => {
    expect(travelOption('walking', unsupported)).toEqual({
      mode: 'walking', name: 'Walk', available: false, label: 'Not available for this area', reason: '',
    })
  })

  it('formats durations compactly', () => {
    expect(formatDuration(689)).toBe('11 min 29 s')
    expect(formatDuration(2990)).toBe('50 min')
    expect(formatDuration(4500)).toBe('1 h 15 min')
  })

  it('shows arrival in UTC for replays and local time for live routes', () => {
    expect(arrivalText('2020-04-05T19:11:40Z', false)).toBe('Estimated arrival 19:11 UTC')
    const local = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date('2020-04-05T19:11:40Z'))
    expect(arrivalText('2020-04-05T19:11:40Z', true)).toBe(`Estimated arrival ${local}`)
  })

  it('adds the date only when arrival falls on another calendar day than the departure', () => {
    expect(arrivalText('2020-04-05T19:11:40Z', false, '2020-04-05T18:30:00Z')).toBe('Estimated arrival 19:11 UTC')
    expect(arrivalText('2020-04-06T00:10:00Z', false, '2020-04-05T23:40:00Z')).toBe('Estimated arrival 6 Apr 00:10 UTC')
    expect(arrivalText('2020-04-06T00:10:00Z', false, '')).toBe('Estimated arrival 00:10 UTC')
    const day = (value: string) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short' }).format(new Date(value))
    const live = arrivalText('2020-04-06T12:00:00Z', true, '2020-04-04T12:00:00Z')
    expect(live.startsWith(`Estimated arrival ${day('2020-04-06T12:00:00Z')} `)).toBe(true)
  })

  it('describes an attached start even when the route is safe', () => {
    expect(attachmentText(31.4)).toBe('Starts at the nearest road, 31 m away')
    expect(attachmentText(undefined)).toBe('')
  })
})

// Walking contract v0.5: no safe point within 5 km on foot.
const tooFar = {
  forecast_id: walk.forecast_id, travel_mode: 'walking', status: 'no_route', warnings: [],
  reason: 'No safe point within 5 km on foot. Driving may be needed.',
  risk: { level: 'caution', reasons: [{ code: 'walking_too_far', severity: 'caution', message: 'No safe point within 5 km on foot. Driving may be needed.' }] },
} as RouteResult

describe('walking too far', () => {
  it('labels the walk option and keeps it selectable', () => {
    expect(travelOption('walking', tooFar)).toMatchObject({
      mode: 'walking', name: 'Walk', available: true, note: 'too far (over 5 km)', label: 'No route', reason: 'Driving may be needed.',
    })
    expect(travelOption('walking', tooFar).distance).toBeUndefined()
  })

  it('never picks a walking no_route over a found car route, whatever the car risk', () => {
    for (const level of ['safe', 'caution', 'unsafe'] as const) expect(pick(withRisk(car, level), tooFar)).toBe('driving')
    expect(pick(cases.insufficient_data.response as RouteResult, tooFar)).toBe('driving')
  })

  it('uses the short reason for walking_too_far and safe_point_destination', () => {
    expect(riskSummary(routeRisk(tooFar), tooFar)).toBe('No safe point within 5 km on foot. Driving may be needed.')
    const cautious = { ...walk, risk: { level: 'caution', reasons: [
      { code: 'safe_point_destination', severity: 'caution', message: 'long backend text' }] } } as RouteResult
    expect(riskSummary(routeRisk(cautious), cautious)).toBe('Destination is a safe point outside the modeled fire, not a named place.')
  })
})

describe('route summary text', () => {
  const summary = {
    road_types: [{ type: 'path', distance_m: 470.2 }, { type: 'paved_road', distance_m: 2310.4 }, { type: 'unpaved_road', distance_m: 820 },
      { type: 'steps', distance_m: 40 }],
    min_distance_to_fire_m: 1240, destination_distance_to_fire_m: 3100,
  } as const
  const found = walk as Extract<RouteResult, { status: 'route_found' }>

  it('lists road types longest first in a compact line', () => {
    expect(roadTypesText({ ...summary, road_types: [...summary.road_types] })).toBe('2.3 km road · 0.8 km track · 0.5 km path · 40 m steps')
    expect(roadTypesText(undefined)).toBe('')
  })

  it('describes the distance to the fire only when it is known', () => {
    expect(closestFireText({ ...summary, road_types: [] })).toBe('Closest to fire: 1.2 km')
    expect(destinationFireText({ ...summary, road_types: [] })).toBe('Destination 3.1 km from the fire')
    expect(closestFireText({ road_types: [], min_distance_to_fire_m: null, destination_distance_to_fire_m: null })).toBe('')
    expect(destinationFireText(undefined)).toBe('')
  })

  it('labels a safe point by its distance from the fire and keeps named places', () => {
    const safe = { ...found, destination: { ...found.destination, kind: 'safe_point' as const, name: 'Safe point · 1.4 km from the fire' } }
    expect(destinationLabel({ ...safe, route_summary: { ...summary, road_types: [], destination_distance_to_fire_m: 1400 } }))
      .toBe('Safe point · 1.4 km from the fire')
    expect(destinationLabel({ ...safe, route_summary: undefined })).toBe('Safe point · 1.4 km from the fire')
    expect(destinationLabel({ ...found, route_summary: { ...summary, road_types: [] } })).toBe(found.destination.name)
  })
})

describe('walking start already outside the fire area', () => {
  const alreadySafe = cases.walking_already_safe.response as RouteResult

  it('is preferred and shown as no route needed', () => {
    expect(pick(car, alreadySafe)).toBe('walking')
    expect(routeRisk(alreadySafe).level).toBe('safe')
    const option = travelOption('walking', alreadySafe)
    expect(option).toMatchObject({ available: true, level: 'safe', note: 'already outside the fire area', label: 'No route needed' })
    expect(option.reason).toMatch(/^You are already outside the modeled fire area/)
  })
})
