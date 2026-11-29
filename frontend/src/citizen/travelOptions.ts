import { alreadySafe, riskSummary, routeRisk, walkingTooFar } from '../api/routeRisk'
import type { RouteOptions, RouteResult, RouteRiskLevel, TravelMode } from '../api/types'
import { formatDistance } from '../shared/routeMetrics'

export const travelModes: readonly TravelMode[] = ['driving', 'walking']
export const modeNames: Record<TravelMode, string> = { driving: 'Car', walking: 'Walk' }
export const modeHeadings: Record<TravelMode, string> = { driving: 'By car', walking: 'On foot' }

// The backend reports a scenario without walkable data as insufficient_data with risk code mode_not_supported.
export function modeSupported(route: RouteResult) {
  return !(route.status !== 'route_found' && route.risk?.reasons.some(({ code }) => code === 'mode_not_supported'))
}

const riskRank: Record<RouteRiskLevel, number> = { safe: 0, caution: 1, unsafe: 2 }

// Lower is better: any non-unsafe option beats an unsafe one, then a found route beats none, then the lower risk.
function score(route: RouteResult) {
  if (alreadySafe(route)) return -1 // the best news: no evacuation route is needed
  const level = routeRisk(route).level
  return (level === 'unsafe' ? 100 : 0) + (route.status === 'route_found' ? 0 : 10) + riskRank[level]
}

// Car is the default unless walking is strictly better. An unsupported mode is never selected.
export function defaultTravelMode(options: RouteOptions): TravelMode {
  if (!modeSupported(options.walking)) return 'driving'
  if (!modeSupported(options.driving)) return 'walking'
  return score(options.walking) < score(options.driving) ? 'walking' : 'driving'
}

export function formatDuration(seconds: number) {
  const minutes = Math.floor(seconds / 60)
  if (minutes < 20) return `${minutes} min ${seconds % 60} s`
  const rounded = Math.round(seconds / 60)
  return rounded < 60 ? `${rounded} min` : `${Math.floor(rounded / 60)} h ${rounded % 60} min`
}

export type TravelOption = {
  mode: TravelMode
  name: string
  available: boolean
  distance?: string
  duration?: string
  level?: RouteRiskLevel
  label: string
  reason: string
  // Shown after the mode name instead of distance and duration, e.g. "Walk · too far (over 5 km)".
  note?: string
}

// "Safe" would read as a guarantee; the model only says no modeled fire reaches the route.
const shortLabels: Record<RouteRiskLevel, string> = { safe: 'No modeled fire', caution: 'Caution', unsafe: 'Unsafe' }

export function travelOption(mode: TravelMode, route: RouteResult): TravelOption {
  const name = modeNames[mode]
  if (!modeSupported(route)) return { mode, name, available: false, label: 'Not available for this area', reason: '' }
  const risk = routeRisk(route)
  const found = route.status === 'route_found'
  // Walking is capped at 5 km. The option stays selectable so the refusal can be read, and the car stays available.
  if (alreadySafe(route)) return { mode, name, available: true, level: 'safe', note: 'already outside the fire area', label: 'No route needed', reason: route.status === 'already_safe' ? route.reason : '' }
  if (walkingTooFar(route)) return { mode, name, available: true, level: risk.level, note: 'too far (over 5 km)', label: 'No route', reason: 'Driving may be needed.' }
  return {
    mode, name, available: true, level: risk.level,
    distance: found ? formatDistance(route.distance_m) : undefined,
    duration: found ? formatDuration(route.duration_s) : undefined,
    label: found ? shortLabels[risk.level] : route.status === 'no_route' ? 'No route' : 'Not enough data',
    reason: riskSummary(risk, route),
  }
}

// Replays (historical and synthetic) run on the scenario clock, so their arrival is shown in UTC; live routes use local time.
// The date is added when arrival falls on a different calendar day than the departure.
export function arrivalText(timestamp: string, live: boolean, departure?: string) {
  const zone = live ? {} : { timeZone: 'UTC' }
  const time = new Intl.DateTimeFormat('en-GB', { hour: '2-digit', minute: '2-digit', hourCycle: 'h23', ...zone }).format(new Date(timestamp))
  const day = (value: string) => new Intl.DateTimeFormat('en-GB', { day: 'numeric', month: 'short', ...zone }).format(new Date(value))
  const date = departure && !Number.isNaN(Date.parse(departure)) && day(departure) !== day(timestamp) ? `${day(timestamp)} ` : ''
  return `Estimated arrival ${date}${time}${live ? '' : ' UTC'}`
}
