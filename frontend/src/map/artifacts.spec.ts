import { afterEach, describe, expect, it, vi } from 'vitest'
import examples from '../../../contracts/examples/api.json?raw'
import manifestFixture from '../../../contracts/examples/forecasts/forecast_demo_01/manifest.json?raw'
import hazardFixture from '../../../contracts/examples/forecasts/forecast_demo_01/hazard.geojson?raw'
import roadsFixture from '../../../contracts/examples/forecasts/forecast_demo_01/road-clock.geojson?raw'
import observationsFixture from '../../../contracts/examples/forecasts/forecast_demo_01/observations.geojson?raw'
import destinationsFixture from '../../../contracts/examples/forecasts/forecast_demo_01/evacuation-points.geojson?raw'
import { forecastDestinations, loadForecastData, type Manifest } from './artifacts'
import canonicalGeoSchema from '../../../contracts/schemas/geojson.schema.json?raw'
import canonicalManifestSchema from '../../../contracts/schemas/forecast-manifest.schema.json?raw'
import packagedGeoSchema from './schemas/geojson.schema.json?raw'
import packagedManifestSchema from './schemas/forecast-manifest.schema.json?raw'
import { mapFeatures, roadLegend } from './layers'

const expected = { incident_id: 'incident_demo_01', forecast_id: 'forecast_demo_01', scenario_id: 'scenario_demo_01' }
const base = '/data/forecasts/forecast_demo_01/'
const completed: unknown = JSON.parse(examples).cases.forecast_completed.response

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

describe('published forecast', () => {
  it('packages the canonical 1.0 schemas in the frontend build context', () => {
    expect(JSON.parse(packagedGeoSchema)).toEqual(JSON.parse(canonicalGeoSchema))
    expect(JSON.parse(packagedManifestSchema)).toEqual(JSON.parse(canonicalManifestSchema))
  })

  it('draws the scenario bounds as a closed outline before any forecast is published', () => {
    expect(mapFeatures(undefined, 0, undefined, [24, 49, 24.04, 49.04]).features).toEqual([{
      type: 'Feature', properties: { role: 'scenario_extent' },
      geometry: { type: 'LineString', coordinates: [[24, 49], [24.04, 49], [24.04, 49.04], [24, 49.04], [24, 49]] },
    }])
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
})
