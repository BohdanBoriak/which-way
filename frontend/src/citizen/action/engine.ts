import { routeRisk } from '../../api/routeRisk'
import type { RouteResult } from '../../api/types'

export type ActionState =
  | 'alert_received' | 'location_required' | 'forecast_unavailable'
  | 'route_available' | 'evacuating' | 'route_invalidated' | 'no_route' | 'insufficient_data' | 'already_safe'
  | 'assistance_required' | 'arrived' | 'connection_lost' | 'data_stale'

export type ActionContext = Readonly<{
  forecastId: string | null
  forecastReady: boolean
  route: RouteResult | null
  progress: 'idle' | 'evacuating' | 'arrived'
  invalidated: boolean
  connected: boolean
  stale: boolean
  needsAssistance: boolean
  officialInstruction: string | null
}>

export type ActionEvent =
  | { type: 'forecast_changed'; forecastId: string | null }
  | { type: 'forecast_confirmed'; forecastId: string }
  | { type: 'verification_failed' }
  | { type: 'route_resolved'; route: RouteResult }
  | { type: 'route_request_changed' }
  | { type: 'connection_changed'; connected: boolean }
  | { type: 'freshness_changed'; stale: boolean }
  | { type: 'official_instruction_changed'; instruction: string | null }
  | { type: 'assistance_changed'; needed: boolean }
  | { type: 'evacuation_started' | 'arrival_confirmed' }

export const initialAction: ActionContext = {
  forecastId: null, forecastReady: false, route: null, progress: 'idle', invalidated: false,
  connected: true, stale: false, needsAssistance: false, officialInstruction: null,
}

// Assistance and authenticated instructions precede model output.
export function actionState(context: ActionContext): ActionState {
  if (context.needsAssistance) return 'assistance_required'
  if (context.officialInstruction) return 'alert_received'
  if (!context.connected) return 'connection_lost'
  if (context.stale) return 'data_stale'
  if (context.progress === 'arrived') return 'arrived'
  if (!context.forecastId) return 'forecast_unavailable'
  if (context.invalidated) return 'route_invalidated'
  if (!context.forecastReady) return 'forecast_unavailable'
  switch (context.route?.status) {
    case 'route_found': return context.progress === 'evacuating' ? 'evacuating' : 'route_available'
    case 'no_route': return 'no_route'
    case 'insufficient_data': return 'insufficient_data'
    case 'already_safe': return 'already_safe'
    default: return 'location_required'
  }
}

export function routeUnsafe(route: RouteResult | null) {
  return route?.status === 'route_found' && routeRisk(route).level === 'unsafe'
}

function discardRoute(context: ActionContext): ActionContext {
  return {
    ...context, route: null,
    progress: context.progress === 'arrived' ? 'arrived' : 'idle',
    invalidated: context.invalidated || context.route?.status === 'route_found',
  }
}

export function transition(context: ActionContext, event: ActionEvent): ActionContext {
  switch (event.type) {
    case 'forecast_changed':
      return event.forecastId === context.forecastId ? context
        : { ...discardRoute(context), forecastId: event.forecastId, forecastReady: false, stale: false }
    case 'forecast_confirmed':
      return event.forecastId === context.forecastId ? { ...context, forecastReady: true } : context
    case 'verification_failed':
      return { ...discardRoute(context), forecastReady: false }
    case 'route_request_changed': {
      const next = discardRoute(context)
      return { ...next, progress: 'idle' }
    }
    case 'route_resolved':
      if (event.route.forecast_id !== context.forecastId || !context.forecastReady || !context.connected || context.stale
        || context.officialInstruction || context.progress === 'arrived') return context
      return { ...context, route: event.route, invalidated: false, progress: 'idle' }
    case 'connection_changed':
      return event.connected === context.connected ? context
        : { ...(event.connected ? context : discardRoute(context)), connected: event.connected }
    case 'freshness_changed':
      return event.stale === context.stale ? context
        : { ...(event.stale ? discardRoute(context) : context), stale: event.stale }
    case 'official_instruction_changed':
      return event.instruction === context.officialInstruction ? context
        : { ...discardRoute(context), officialInstruction: event.instruction }
    case 'assistance_changed':
      return { ...context, needsAssistance: event.needed }
    case 'evacuation_started':
      // An unsafe route can be reviewed but never started.
      return actionState(context) === 'route_available' && !routeUnsafe(context.route)
        ? { ...context, progress: 'evacuating' } : context
    case 'arrival_confirmed':
      return actionState(context) === 'evacuating' ? { ...context, route: null, progress: 'arrived' } : context
  }
}
