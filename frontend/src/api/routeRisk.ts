import type { RouteComparison, RouteResult, RouteRisk, RouteRiskLevel, RouteRiskReason } from './types'
import { nonempty, record, utcTimestamp } from './validation'

const levels: RouteRiskLevel[] = ['safe', 'caution', 'unsafe']
const severityRank = { info: 0, caution: 1, unsafe: 2 }

export const riskLabels: Record<RouteRiskLevel, string> = {
  safe: 'No modeled fire on this route within the forecast',
  caution: 'Caution',
  unsafe: 'Unsafe',
}

export const riskColors: Record<RouteRiskLevel, string> = {
  safe: '#4db58d',
  caution: '#e7b459',
  unsafe: '#ec7772',
}

const shortReasons: Record<string, string> = {
  destination_at_risk: 'The destination may be reached by the modeled fire.',
  fallback_destination: 'Only a fallback destination is reachable.',
  destination_unknown_coverage: 'Fire exposure at the destination is unknown.',
  near_active_detection: 'The route passes near a satellite fire detection.',
  access_leg_unevaluated: 'The leg to the nearest road was not evaluated.',
  no_safe_route: 'Modeled fire reaches every available destination too soon.',
  no_route: 'Road access and fire restrictions rule out a route.',
  outside_forecast: 'The route falls outside the forecast window.',
  origin_outside_road_network: 'The starting point is too far from mapped roads.',
  unclassified: 'A route was found. Check the forecast limits.',
  walking_too_far: 'No safe point within 5 km on foot. Driving may be needed.',
  safe_point_destination: 'Destination is a safe point outside the modeled fire, not a named place.',
}

export function alreadySafe(route: RouteResult) {
  return route.status === 'already_safe'
}

export function walkingTooFar(route: RouteResult) {
  return route.status !== 'route_found' && Boolean(route.risk?.reasons.some(({ code }) => code === 'walking_too_far'))
}

const legacyReasons = [
  [/^Destination .* may be reached by the modeled fire/i, 'destination_at_risk'],
  [/^No destination outside the modeled fire spread is reachable/i, 'fallback_destination'],
  [/forecast does not cover the surroundings of destination|destination .*not covered/i, 'destination_unknown_coverage'],
  [/route passes .* satellite fire detection/i, 'near_active_detection'],
  [/start attached to the nearest road node/i, 'access_leg_unevaluated'],
] as const

function structuredRisk(value: unknown): RouteRisk | undefined {
  const risk = record(value)
  if (!risk || !levels.includes(risk.level as RouteRiskLevel) || !Array.isArray(risk.reasons)) return undefined
  const reasons: RouteRiskReason[] = []
  for (const item of risk.reasons as unknown[]) {
    const reason = record(item)
    if (!reason || !nonempty(reason.code) || !nonempty(reason.message)
      || (reason.severity !== 'info' && reason.severity !== 'caution' && reason.severity !== 'unsafe')
      || (reason.at != null && !utcTimestamp(reason.at))) return undefined
    reasons.push({ code: reason.code, severity: reason.severity, message: reason.message,
      ...(reason.at !== undefined ? { at: reason.at as string | null } : {}) })
  }
  return { level: risk.level as RouteRiskLevel, reasons }
}

export function routeRisk(route: RouteResult): RouteRisk {
  const given = structuredRisk(route.risk)
  if (route.status !== 'route_found') {
    if (route.status === 'already_safe') {
      return { level: 'safe', reasons: given?.reasons.length ? given.reasons
        : [{ code: 'already_outside_fire', severity: 'info', message: route.reason }] }
    }
    const level = route.status === 'no_route' || given?.level === 'unsafe' ? 'unsafe' : 'caution'
    const primary: RouteRiskReason[] = given?.reasons.length ? given.reasons
      : [{ code: route.status, severity: level, message: route.reason }]
    const warnings = route.warnings.filter((message) => !primary.some((reason) => reason.message === message))
    return { level, reasons: [...primary, ...warnings.map((message): RouteRiskReason => ({ code: 'warning', severity: 'info', message }))] }
  }
  if (given) return given

  const reasons: RouteRiskReason[] = legacyReasons.flatMap(([pattern, code]) =>
    route.warnings.filter((message) => pattern.test(message)).map((message): RouteRiskReason => ({ code, severity: 'caution', message })))
  if (route.origin_attachment_m !== undefined && !reasons.some(({ code }) => code === 'access_leg_unevaluated')) {
    reasons.push({ code: 'access_leg_unevaluated', severity: 'caution', message: shortReasons.access_leg_unevaluated! })
  }
  const known = reasons.length > 0
  const positive = route.warnings.some((message) => /^Destination chosen outside the modeled fire spread/i.test(message))
  if (!known && !positive) reasons.push({ code: 'unclassified', severity: 'caution', message: shortReasons.unclassified! })
  for (const message of route.warnings) {
    if (!reasons.some((reason) => reason.message === message)) reasons.push({ code: 'warning', severity: 'info', message })
  }
  return { level: !known && positive ? 'safe' : 'caution', reasons }
}

export function riskSummary(risk: RouteRisk, route: RouteResult) {
  if (risk.level === 'safe') return ''
  const reason = risk.reasons.reduce<RouteRiskReason | undefined>((primary, item) =>
    !primary || severityRank[item.severity] > severityRank[primary.severity] ? item : primary, undefined)
  if (route.status !== 'route_found') {
    const short = reason && route.risk ? shortReasons[reason.code] : undefined
    return short ?? reason?.message ?? route.reason
  }
  return reason ? shortReasons[reason.code] ?? reason.message : 'Check the route details before continuing.'
}

export function destinationAtRisk(risk?: RouteRisk) {
  return Boolean(risk?.reasons.some(({ code }) => code === 'destination_at_risk'))
}

const blockerText = {
  horizon_exceeded: 'The road would be reached outside the forecast window.',
  coverage_unknown: 'The forecast does not cover this road segment.',
  already_affected: 'The road is already affected at the modeled departure.',
  hazard_deadline: 'The road cannot be cleared before the modeled fire arrival and time margin.',
}

export function comparisonProblem(entry: RouteComparison) {
  if (entry.first_blocking_constraint) return blockerText[entry.first_blocking_constraint.code]
  if (entry.outcome === 'no_route') return 'No route meets these constraints.'
  if (entry.outcome === 'insufficient_data') return 'There is not enough forecast data for this option.'
  if (entry.outcome === 'route_found' && entry.minimum_time_margin_s !== undefined && entry.minimum_time_margin_s <= 0) {
    return 'The modeled fire leaves no time margin on this option.'
  }
}
