import { apiGet, apiPost } from './client'
import type {
  DecodeAlertRequest, DecodeAlertResult, EncodeAlertRequest, EncodeAlertResult, Forecast, Incident,
  RouteRequest, RouteResult, Scenario, ScenarioDetail, StartForecast,
} from './types'

export const api = {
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
  route: (body: RouteRequest, signal?: AbortSignal) => apiPost<RouteResult>('/api/routes', body, signal),
  encodeAlert: (body: EncodeAlertRequest, signal?: AbortSignal) =>
    apiPost<EncodeAlertResult>('/api/alerts/encode', body, signal),
  decodeAlert: (body: DecodeAlertRequest, signal?: AbortSignal) =>
    apiPost<DecodeAlertResult>('/api/alerts/decode', body, signal),
}
