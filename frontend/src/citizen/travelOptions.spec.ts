import { describe, expect, it } from 'vitest'
import fixtures from '../../../contracts/examples/api.json?raw'
import type { RouteOptions, RouteResult, RouteRiskLevel } from '../api/types'
import { attachmentText } from '../shared/routeMetrics'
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
    expect(travelOption('driving', { ...car, duration_s: 689 } as RouteResult)).toMatchObject({ name: 'Car', duration: '11 min 29 s', label: 'Safe', available: true })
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
    expect(arrivalText('2020-04-05T19:11:40Z', false)).toBe('Arrive 19:11 UTC')
    const local = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23' }).format(new Date('2020-04-05T19:11:40Z'))
    expect(arrivalText('2020-04-05T19:11:40Z', true)).toBe(`Arrive ${local}`)
  })

  it('describes an attached start even when the route is safe', () => {
    expect(attachmentText(31.4)).toBe('Starts at the nearest road, 31 m away')
    expect(attachmentText(undefined)).toBe('')
  })
})
