// Local test fixture shaped like the planned historical Copernicus EMS scenario (EMSR435, Chornobyl 2020).
// Values are illustrative for UI tests only. They are not contract examples.
import type { ScenarioDetail } from '../../api/types'
import type { ForecastData } from '../../map/artifacts'

export const historicalScenario: ScenarioDetail = {
  scenario_id: 'scenario_emsr435',
  name: 'Chornobyl Exclusion Zone wildfire, April 2020',
  description: 'Historical replay from Copernicus EMS rapid mapping EMSR435 with OpenStreetMap roads.',
  hazard_type: 'wildfire',
  scenario_type: 'historical',
  bounds: [29.6, 51.2, 30.4, 51.6],
  reference_time: '2020-04-05T09:00:00Z',
  data_sources: [
    { source_id: 'copernicus_ems_emsr435', name: 'Copernicus EMS Rapid Mapping EMSR435', provenance: 'observed',
      dataset_reference: 'https://emergency.copernicus.eu/mapping/list-of-components/EMSR435' },
    { source_id: 'osm_roads', name: 'OpenStreetMap roads', provenance: 'observed', dataset_reference: 'osm:ukraine-2020-04' },
  ],
  initial_observations: [
    { observation_id: 'emsr435_aoi01_delineation', source_id: 'copernicus_ems_emsr435',
      observed_at: '2020-04-05T09:12:00Z', received_at: '2020-04-06T14:30:00Z' },
    { observation_id: 'emsr435_aoi02_delineation', source_id: 'copernicus_ems_emsr435',
      observed_at: '2020-04-08T08:50:00Z', received_at: '2020-04-08T20:05:00Z' },
  ],
  demonstration_start_positions: [
    { id: 'start_node_101', name: 'Village road junction', position: { type: 'Point', coordinates: [30.0512, 51.3871] }, provenance: 'synthetic' },
    { id: 'start_node_202', name: 'Forest road crossing', position: { type: 'Point', coordinates: [29.9123, 51.4255] }, provenance: 'synthetic' },
  ],
  evacuation_points: [
    { destination_id: 'dest_ivankiv', name: 'Ivankiv town centre', source: 'osm_roads', provenance: 'observed',
      verification_status: 'unverified', position: { type: 'Point', coordinates: [29.8912, 50.9365] } },
    { destination_id: 'dest_chornobyl', name: 'Chornobyl town', source: 'osm_roads', provenance: 'observed',
      verification_status: 'unverified', position: { type: 'Point', coordinates: [30.2219, 51.2706] } },
  ],
}

const ring = (west: number, south: number, east: number, north: number) =>
  [[[west, south], [east, south], [east, north], [west, north], [west, south]]]

export const historicalForecast = {
  manifest: {
    schema_version: '1.0',
    forecast_id: 'forecast_hist_01',
    incident_id: 'incident_hist_01',
    scenario_id: 'scenario_emsr435',
    scenario_type: 'historical',
    hazard_type: 'wildfire',
    created_at: '2026-11-29T08:00:00Z',
    forecast_reference_time: '2020-04-06T14:30:00Z',
    forecast_horizon_s: 10800,
    forecast_step_s: 1800,
    bounds: [29.6, 51.2, 30.4, 51.6],
    model: { name: 'pyretechnics', version: '2025.1' },
    sources: [{ ...historicalScenario.data_sources[0]!, observed_at: '2020-04-05T09:12:00Z', received_at: '2020-04-06T14:30:00Z' }],
    limitations: ['Weather is reanalysis, not the forecast available at the time.', 'Destinations are not officially verified.'],
    layers: [],
  },
  layers: [
    {
      type: 'FeatureCollection', role: 'hazard_forecast', forecast_id: 'forecast_hist_01',
      features: [0, 1800, 3600, 5400, 7200, 9000, 10800].map((offset, index) => ({
        type: 'Feature',
        properties: { forecast_id: 'forecast_hist_01', offset_s: offset, provenance: 'modeled',
          valid_at: new Date(Date.parse('2020-04-06T14:30:00Z') + offset * 1000).toISOString().replace('.000Z', 'Z') },
        geometry: { type: 'Polygon', coordinates: ring(29.98 - index * 0.01, 51.39, 30.02 + index * 0.02, 51.41 + index * 0.003) },
      })),
    },
  ],
} as unknown as ForecastData
