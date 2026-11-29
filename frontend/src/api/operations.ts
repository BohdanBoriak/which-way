import { apiGet, apiPost } from './client'
import { parseLiveFires, type Bbox } from './liveFires'
import { parseComparedRoutes, parseRouteOptions, parseRouteResult } from './routeResult'
import type {
  DecodeAlertRequest, DecodeAlertResult, EncodeAlertRequest, EncodeAlertResult, Forecast, Incident,
  Point, RouteOptionsRequest, RouteRequest, Scenario, ScenarioDetail, StartForecast,
} from './types'

export const api = {
  assessLocation: (body: { position: Point; source: 'geolocation' | 'manual'; accuracy_m: number | null; observed_at: string }, signal: AbortSignal) =>
    apiPost<unknown>('/api/location/assessment', body, signal),
  liveFires: async (bbox: Bbox, signal: AbortSignal) =>
    parseLiveFires(await apiGet<unknown>(`/api/live-fires?bbox=${bbox.join(',')}`, signal)),
  scenarios: (signal?: AbortSignal) => apiGet<Scenario[]>('/api/scenarios', signal),
  scenario: (id: string, signal?: AbortSignal) =>
    apiGet<ScenarioDetail>(`/api/scenarios/${encodeURIComponent(id)}`, signal),
  createIncident: (scenario_id: string, signal?: AbortSignal) =>
    apiPost<Incident>('/api/incidents', { scenario_id }, signal),
  incident: (id: string, signal?: AbortSignal) =>
    apiGet<Incident>(`/api/incidents/${encodeURIComponent(id)}`, signal),
  startForecast: (id: string, body: StartForecast, signal?: AbortSignal) =>
    apiPost<{ forecast_id: string; status: 'pending' }>(
      `/api/incidents/${encodeURIComponent(id)}/forecasts`, body, signal,
    ),
  forecast: (id: string, signal?: AbortSignal) =>
    apiGet<Forecast>(`/api/forecasts/${encodeURIComponent(id)}`, signal),
  route: async (body: RouteRequest, signal?: AbortSignal) =>
    parseRouteResult(await apiPost<unknown>('/api/routes', body, signal), body),
  routeOptions: async (body: RouteOptionsRequest, signal?: AbortSignal) =>
    parseRouteOptions(await apiPost<unknown>('/api/routes/options', body, signal), body),
  compareRoutes: async (body: RouteRequest, signal?: AbortSignal) =>
    parseComparedRoutes(await apiPost<unknown>('/api/routes?include_explanation=true', body, signal), body),
  encodeAlert: (body: EncodeAlertRequest, signal?: AbortSignal) =>
    apiPost<EncodeAlertResult>('/api/alerts/encode', body, signal),
  decodeAlert: (body: DecodeAlertRequest, signal?: AbortSignal) =>
    apiPost<DecodeAlertResult>('/api/alerts/decode', body, signal),
}
