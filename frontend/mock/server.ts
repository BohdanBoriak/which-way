import { readFileSync } from 'node:fs'
import { readFile } from 'node:fs/promises'
import type { IncomingMessage, ServerResponse } from 'node:http'
import { isDeepStrictEqual } from 'node:util'
import type { Plugin } from 'vite'
import type { RouteRequest } from '../src/api/types'

type Reply<Body = unknown> = { status: number; response: Body; request?: unknown }
type ForecastReply = Reply<{ forecast_id: string }>
type FixtureCases = Record<'health' | 'scenario_list' | 'incident_active' | 'ewss_decode_invalid'
  | 'not_found' | 'route_found' | 'no_route' | 'insufficient_data' | 'live_fires_available'
  | 'walking_mode_not_supported', Reply> & {
    scenario_detail: Reply<{ scenario_id: string }>
    incident_created: Reply<{ incident_id: string }>
    forecast_accepted: ForecastReply
    forecast_replacement_accepted: ForecastReply
    forecast_pending: ForecastReply
    forecast_running: ForecastReply
    forecast_completed: ForecastReply
    forecast_failed: ForecastReply
  }
const missing = (entity: string): Reply => ({
  status: 404, response: { error: { code: `${entity}_not_found`, message: `Unknown ${entity}` } },
})
const rejected = (message: string): Reply => ({
  status: 422, response: { error: { code: 'mock_input_unsupported', message } },
})

async function readJson(request: IncomingMessage): Promise<unknown> {
  let body = ''
  for await (const chunk of request) {
    body += chunk
    if (body.length > 8192) throw new Error('Mock JSON body exceeds 8 KiB')
  }
  return JSON.parse(body) as unknown
}

export function mockApi() {
  const { cases } = JSON.parse(readFileSync(new URL('../../contracts/examples/api.json', import.meta.url), 'utf8')) as { cases: FixtureCases }
  const scenario = cases.scenario_detail.response.scenario_id
  const incident = cases.incident_created.response.incident_id
  const completed = cases.forecast_completed.response.forecast_id
  const replacement = cases.forecast_failed.response.forecast_id
  let incidentCreated = false
  let activeForecast = false
  let failedReplacement = false
  let job: { id: string; startedAt: number } | undefined

  return async (method: string | undefined, path: string, request: IncomingMessage): Promise<Reply> => {
    if (job && Date.now() - job.startedAt >= 3000) {
      if (job.id === replacement) failedReplacement = true
      if (job.id === completed) activeForecast = true
      job = undefined
    }
    if (method === 'GET') {
      if (path === '/api/health') return cases.health
      if (path === '/api/live-fires') return cases.live_fires_available
      if (path === '/api/scenarios') return cases.scenario_list
      if (path.startsWith('/api/scenarios/')) {
        return path === `/api/scenarios/${scenario}` ? cases.scenario_detail : missing('scenario')
      }
      if (path.startsWith('/api/incidents/')) {
        if (!incidentCreated || path !== `/api/incidents/${incident}`) return missing('incident')
        return activeForecast ? cases.incident_active : { ...cases.incident_created, status: 200 }
      }
      if (path.startsWith('/api/forecasts/')) {
        const id = path.split('/').at(-1)
        if (job && id === job.id) {
          const elapsed = Date.now() - job.startedAt
          if (elapsed < 1000) return { ...cases.forecast_pending, response: { ...cases.forecast_pending.response, forecast_id: id } }
          return { ...cases.forecast_running, response: { ...cases.forecast_running.response, forecast_id: id } }
        }
        if (id === replacement && failedReplacement) return cases.forecast_failed
        if (id === completed && activeForecast) return cases.forecast_completed
        return cases.not_found
      }
    }

    if (method === 'POST') {
      const body = await readJson(request)
      if (path === '/api/incidents') {
        if (!isDeepStrictEqual(body, cases.incident_created.request)) return rejected('Select the synthetic fixture scenario.')
        incidentCreated = true
        return activeForecast ? { ...cases.incident_active, status: 201 } : cases.incident_created
      }
      if (path === `/api/incidents/${incident}/forecasts`) {
        if (!incidentCreated) return missing('incident')
        if (job) {
          return { status: 409, response: { error: { code: 'forecast_in_progress', message: 'A fixture forecast is running.' } } }
        }
        const requestBody = body as { initial_observation?: { kind?: string } } | null
        const accepted = requestBody?.initial_observation?.kind === 'synthetic_ignition'
          ? cases.forecast_replacement_accepted
          : cases.forecast_accepted
        if (accepted === cases.forecast_accepted && !isDeepStrictEqual(body, accepted.request)) {
          return rejected('Use the default catalog observation, time, 1800-second horizon and 900-second step to replay the fixture.')
        }
        job = { id: accepted.response.forecast_id, startedAt: Date.now() }
        return accepted
      }
      if (path === '/api/routes') {
        if (!activeForecast) return missing('forecast')
        for (const item of [cases.route_found, cases.no_route, cases.insufficient_data]) {
          const { destination_id, ...required } = item.request as RouteRequest
          if (isDeepStrictEqual(body, item.request) || isDeepStrictEqual(body, required)) return item
        }
        return rejected('Use the fixture start and a test departure of 12:05, 12:15 or 12:35 UTC.')
      }
      if (path === '/api/routes/options') {
        if (!activeForecast) return missing('forecast')
        // The canned driving outcomes pair with the walking "mode_not_supported" fixture.
        for (const item of [cases.route_found, cases.no_route, cases.insufficient_data]) {
          const { travel_mode: _mode, ...shared } = item.request as RouteRequest
          const { destination_id, ...required } = shared
          if (isDeepStrictEqual(body, shared) || isDeepStrictEqual(body, required)) {
            return { status: 200, response: {
              driving: { ...item.response as object, travel_mode: 'driving' },
              walking: cases.walking_mode_not_supported.response,
            } }
          }
        }
        return rejected('Use the fixture start and a test departure of 12:05, 12:15 or 12:35 UTC.')
      }
      if (path === '/api/alerts/encode') {
        return rejected('A validated CAMF encode response is unavailable in the contract fixtures.')
      }
      if (path === '/api/alerts/decode') {
        return isDeepStrictEqual(body, cases.ewss_decode_invalid.request) ? cases.ewss_decode_invalid
          : rejected('The contract fixtures only contain an invalid CAMF decode example.')
      }
    }
    return missing('operation')
  }
}

export function mockServer(): Plugin {
  const respond = mockApi()

  async function middleware(req: IncomingMessage, res: ServerResponse, next: () => void) {
    const path = req.url?.split('?')[0] ?? ''
    if (!path.startsWith('/api/') && !path.startsWith('/data/')) return next()
    if (path.startsWith('/data/')) {
      const match = /^\/data\/(forecasts\/[A-Za-z0-9_-]+\/(?:manifest\.json|[A-Za-z0-9_-]+\.geojson))$/.exec(path)
      const content = match && req.method === 'GET'
        ? await readFile(new URL(`../../contracts/examples/${match[1]}`, import.meta.url), 'utf8').catch(() => undefined)
        : undefined
      res.writeHead(content ? 200 : 404, { 'Content-Type': 'application/json' })
      res.end(content ?? JSON.stringify(missing('artifact').response))
      return
    }

    const reply = await respond(req.method, path, req).catch(() => rejected('Expected a valid JSON request.'))
    res.writeHead(reply.status, { 'Content-Type': 'application/json', 'Cache-Control': 'no-store' })
    res.end(JSON.stringify(reply.response))
  }

  return {
    name: 'which-way-mock-server',
    configureServer(server) { server.middlewares.use(middleware) },
    configurePreviewServer(server) { server.middlewares.use(middleware) },
  }
}
