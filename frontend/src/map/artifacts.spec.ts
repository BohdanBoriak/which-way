import { afterEach, describe, expect, it, vi } from 'vitest'
import examples from '../../../contracts/examples/api.json?raw'
import manifestFixture from '../../../contracts/examples/forecasts/forecast_demo_01/manifest.json?raw'
import hazardFixture from '../../../contracts/examples/forecasts/forecast_demo_01/hazard.geojson?raw'
import roadsFixture from '../../../contracts/examples/forecasts/forecast_demo_01/road-clock.geojson?raw'
import observationsFixture from '../../../contracts/examples/forecasts/forecast_demo_01/observations.geojson?raw'
import destinationsFixture from '../../../contracts/examples/forecasts/forecast_demo_01/evacuation-points.geojson?raw'
import previewManifestFixture from '../../../contracts/examples/forecasts/forecast_analysis_demo_01/manifest.json?raw'
import previewHazardFixture from '../../../contracts/examples/forecasts/forecast_analysis_demo_01/hazard.geojson?raw'
import deadlineFixture from '../../../contracts/examples/forecasts/forecast_analysis_demo_01/evacuation-deadlines.geojson?raw'
import { forecastDestinations, loadForecastData, type Manifest } from './artifacts'
import canonicalGeoSchema from '../../../contracts/schemas/geojson.schema.json?raw'
import canonicalManifestSchema from '../../../contracts/schemas/forecast-manifest.schema.json?raw'
import canonicalPreviewSchema from '../../../contracts/schemas/forecast-manifest-1.1.schema.json?raw'
import canonicalEvacuationSchema from '../../../contracts/schemas/evacuation-layers.schema.json?raw'
import packagedGeoSchema from './schemas/geojson.schema.json?raw'
import packagedManifestSchema from './schemas/forecast-manifest.schema.json?raw'
import packagedPreviewSchema from './schemas/forecast-manifest-1.1.schema.json?raw'
import packagedEvacuationSchema from './schemas/evacuation-layers.schema.json?raw'
import { mapFeatures, roadLegend } from './layers'
import type { LineString } from '../api/types'
import { deadlineLegend } from './deadlines'

const expected = { incident_id: 'incident_demo_01', forecast_id: 'forecast_demo_01', scenario_id: 'scenario_demo_01' }
const base = '/data/forecasts/forecast_demo_01/'
const completed: unknown = JSON.parse(examples).cases.forecast_completed.response
const previewIdentity = { ...expected, forecast_id: 'forecast_analysis_demo_01' }
const previewBase = '/data/forecasts/forecast_analysis_demo_01/'

function mockForecast(overrides: Record<string, unknown> = {}) {
  const fixtures: Record<string, unknown> = {
    '/api/forecasts/forecast_demo_01': completed,
    [base + 'manifest.json']: JSON.parse(manifestFixture),
    [base + 'hazard.geojson']: JSON.parse(hazardFixture),
    [base + 'road-clock.geojson']: JSON.parse(roadsFixture),
    [base + 'observations.geojson']: JSON.parse(observationsFixture),
    [base + 'evacuation-points.geojson']: JSON.parse(destinationsFixture),
    ...overrides,
  }
  const fetch = vi.fn(async (path: string) => path in fixtures ? Response.json(fixtures[path]) : new Response(null, { status: 404 }))
  vi.stubGlobal('fetch', fetch)
  return fetch
}

afterEach(() => vi.unstubAllGlobals())

function mockPreview(deadlines = JSON.parse(deadlineFixture), manifest = JSON.parse(previewManifestFixture)) {
  return mockForecast({
    '/api/forecasts/forecast_analysis_demo_01': {
      ...completed as object, forecast_id: previewIdentity.forecast_id, manifest_url: previewBase + 'manifest.json',
    },
    [previewBase + 'manifest.json']: manifest,
    [previewBase + 'hazard.geojson']: JSON.parse(previewHazardFixture),
    [previewBase + 'evacuation-deadlines.geojson']: deadlines,
  })
}

describe('published forecast', () => {
  it('packages the four canonical schemas in the frontend build context', () => {
    expect(JSON.parse(packagedGeoSchema)).toEqual(JSON.parse(canonicalGeoSchema))
    expect(JSON.parse(packagedManifestSchema)).toEqual(JSON.parse(canonicalManifestSchema))
    expect(JSON.parse(packagedPreviewSchema)).toEqual(JSON.parse(canonicalPreviewSchema))
    expect(JSON.parse(packagedEvacuationSchema)).toEqual(JSON.parse(canonicalEvacuationSchema))
  })

  it('draws the scenario bounds as a closed outline before any forecast is published', () => {
    expect(mapFeatures(undefined, 0, undefined, [24, 49, 24.04, 49.04]).features).toEqual([{
      type: 'Feature', properties: { role: 'scenario_extent' },
      geometry: { type: 'LineString', coordinates: [[24, 49], [24.04, 49], [24.04, 49.04], [24, 49.04], [24, 49]] },
    }])
  })

  it('draws an attached start access leg only together with a route', () => {
    const route: LineString = { type: 'LineString', coordinates: [[24.006, 49.01], [24.012, 49.011]] }
    const access: LineString = { type: 'LineString', coordinates: [[24.0064, 49.0101], [24.006, 49.01]] }
    const roles = (features: ReturnType<typeof mapFeatures>) => features.features.map(({ properties }) => properties?.role)
    expect(roles(mapFeatures(undefined, 0, route, undefined, 10, 0, undefined, undefined, false, access)))
      .toEqual(['route_access', 'route', 'route_origin'])
    expect(roles(mapFeatures(undefined, 0, undefined, undefined, 10, 0, undefined, undefined, false, access))).toEqual([])
  })

  it('loads the four matching layers and changes hazard and Road Clock at the selected frame', async () => {
    mockForecast()
    const data = await loadForecastData(expected)
    expect(data.layers).toHaveLength(4)
    expect(forecastDestinations(data)[0]?.verification_status).toBe('demonstration')
    const initial = mapFeatures(data, 0)
    const later = mapFeatures(data, 900)
    expect(initial.features.find(({ properties }) => properties?.role === 'hazard_forecast')?.properties?.offset_s).toBe(0)
    expect(later.features.find(({ properties }) => properties?.role === 'hazard_forecast')?.properties?.offset_s).toBe(900)
    const roadColor = (collection: typeof initial) =>
      collection.features.find(({ properties }) => properties?.edge_id === 'edge_demo_predicted')?.properties?.color
    expect(roadColor(initial)).toBe(roadLegend.predicted_affected.color)
    expect(roadColor(later)).toBe(roadLegend.already_affected.color)
    const betweenFrames = mapFeatures(data, 0, undefined, undefined, undefined, 720)
    expect(roadColor(betweenFrames)).toBe(roadLegend.already_affected.color)
    expect(betweenFrames.features.find(({ properties }) => properties?.role === 'hazard_forecast')?.properties?.offset_s).toBe(0)
  })

  it('rejects manifest URLs targeting another forecast before fetching them', async () => {
    const fetch = mockForecast({
      '/api/forecasts/forecast_demo_01': { ...completed as object, manifest_url: '/data/forecasts/another/manifest.json' },
    })
    await expect(loadForecastData(expected)).rejects.toThrow('manifest URL does not match')
    expect(fetch).toHaveBeenCalledTimes(1)
  })

  it('rejects manifest IDs, collection IDs and per-feature forecast IDs independently', async () => {
    mockForecast({ [base + 'manifest.json']: { ...JSON.parse(manifestFixture), forecast_id: 'another' } })
    await expect(loadForecastData(expected)).rejects.toThrow('manifest identifiers do not match')
    const hazard = JSON.parse(hazardFixture)
    mockForecast({ [base + 'hazard.geojson']: { ...hazard, forecast_id: 'another' } })
    await expect(loadForecastData(expected)).rejects.toThrow('mismatched hazard_forecast')
    hazard.features[0].properties.forecast_id = 'another'
    mockForecast({ [base + 'hazard.geojson']: hazard })
    await expect(loadForecastData(expected)).rejects.toThrow('belongs to another forecast')
  })

  it('rejects invalid schemas, timestamps and duplicate layer roles', async () => {
    mockForecast({ [base + 'manifest.json']: { schema_version: '1.0' } })
    await expect(loadForecastData(expected)).rejects.toThrow('invalid manifest')
    const hazard = JSON.parse(hazardFixture)
    hazard.features[1].properties.valid_at = '2026-11-27T12:10:00Z'
    mockForecast({ [base + 'hazard.geojson']: hazard })
    await expect(loadForecastData(expected)).rejects.toThrow('invalid frame')
    const manifest = JSON.parse(manifestFixture) as Manifest
    manifest.layers = [manifest.layers[1]!, manifest.layers[1]!]
    mockForecast({ [base + 'manifest.json']: manifest })
    await expect(loadForecastData(expected)).rejects.toThrow('duplicate layers')
  })

  it('rejects duplicated layer IDs and observations with undeclared source attribution', async () => {
    const manifest = JSON.parse(manifestFixture) as Manifest
    manifest.layers[1]!.id = manifest.layers[0]!.id
    mockForecast({ [base + 'manifest.json']: manifest })
    await expect(loadForecastData(expected)).rejects.toThrow('duplicate layers')

    const observations = JSON.parse(observationsFixture)
    observations.features[0].properties.source_id = 'unrelated'
    mockForecast({ [base + 'observations.geojson']: observations })
    await expect(loadForecastData(expected)).rejects.toThrow('does not match its declared source')
  })

  it('loads matching preview layers, skips deferred roles and keeps deadlines operator-only', async () => {
    const fetch = mockPreview()
    const data = await loadForecastData(previewIdentity)
    expect(data.manifest.schema_version).toBe('1.1')
    expect(data.layers.map(({ role }) => role)).toEqual(['hazard_forecast', 'evacuation_deadlines'])
    expect(fetch.mock.calls.map(([path]) => path)).not.toContain(previewBase + 'critical-roads.geojson')
    expect(fetch.mock.calls.map(([path]) => path)).not.toContain(previewBase + 'evacuation-analytics.json')
    expect(mapFeatures(data, 0).features.some(({ properties }) => properties?.role === 'evacuation_deadlines')).toBe(false)
    const colors = (second: string) => mapFeatures(data, 0, undefined, undefined, undefined, 0, `2026-11-27T12:10:${second}Z`)
      .features.filter(({ properties }) => properties?.role === 'evacuation_deadlines').map(({ properties }) => properties?.color)
    expect(colors('00')).toEqual([deadlineLegend.deadline_open.color, deadlineLegend.no_route.color, deadlineLegend.insufficient_data.color])
    expect(colors('01')[0]).toBe(deadlineLegend.deadline_passed.color)
  })

  it.each([
    [{ node_id: 'demo_node_2' }, 'duplicate evacuation deadline node'],
    [{ forecast_id: 'other' }, 'belongs to another forecast'],
    [{ latest_departure_time: '2026-11-27T12:30:01Z' }, 'outside the forecast horizon'],
    [{ latest_departure_time: '2026-11-27T11:59:59Z' }, 'outside the forecast horizon'],
    [{ latest_departure_time: '2026-11-27T12:00:00.001Z' }, 'mismatched evacuation_deadlines'],
    [{ latest_departure_time: '2026-11-31T12:00:00Z' }, 'mismatched evacuation_deadlines'],
    [{ status: 'no_route' }, 'mismatched evacuation_deadlines'],
    [{ provenance: 'modeled' }, 'inconsistent evacuation_deadlines provenance'],
  ])('rejects invalid preview deadline data %j', async (updates, error) => {
    const deadlines = JSON.parse(deadlineFixture)
    Object.assign(deadlines.features[0].properties, updates)
    mockPreview(deadlines)
    await expect(loadForecastData(previewIdentity)).rejects.toThrow(error)
  })

  it('rejects a non-point deadline and a different collection forecast ID', async () => {
    const deadlines = JSON.parse(deadlineFixture)
    mockPreview({ ...deadlines, forecast_id: 'other' })
    await expect(loadForecastData(previewIdentity)).rejects.toThrow('mismatched evacuation_deadlines')
    deadlines.features[0].geometry = { type: 'LineString', coordinates: [[24.006, 49.01], [24.012, 49.011]] }
    mockPreview(deadlines)
    await expect(loadForecastData(previewIdentity)).rejects.toThrow('mismatched evacuation_deadlines')
  })
})
