import type { FeatureCollection } from 'geojson'
import type { ExpressionSpecification, MapLibreMap } from 'maplibre-gl'
import type { Bounds, LineString } from '../api/types'
import type { ForecastData, ObservationType, RoadProperties, RoadStatus } from './artifacts'

export const roadLegend: Record<RoadStatus, { label: string; color: string }> = {
  already_affected: { label: 'Affected at selected time', color: '#b42318' },
  predicted_affected: { label: 'Predicted to be affected later', color: '#b45309' },
  not_affected_within_horizon: { label: 'No modeled impact within the horizon', color: '#267163' },
  unknown: { label: 'Unknown coverage', color: '#586372' },
}

export const observationLegend: Record<ObservationType, { label: string; color: string }> = {
  thermal_anomaly: { label: 'Thermal anomaly', color: '#c46112' },
  active_fire: { label: 'Active fire', color: '#a21529' },
  burned_area: { label: 'Burned area', color: '#735446' },
  synthetic_ignition: { label: 'Synthetic ignition', color: '#7946ae' },
}

export function roadStatus(properties: RoadProperties, offset: number): RoadStatus {
  if (properties.availability_status === 'predicted_affected'
    && properties.seconds_to_hazard !== null && offset >= properties.seconds_to_hazard) return 'already_affected'
  return properties.availability_status
}

export function mapFeatures(data: ForecastData | undefined, offset: number, route?: LineString, bounds?: Bounds): FeatureCollection {
  const collection: FeatureCollection = { type: 'FeatureCollection', features: [] }
  if (bounds) {
    const [west, south, east, north] = bounds
    collection.features.push({
      type: 'Feature', properties: { role: 'scenario_extent' },
      geometry: { type: 'LineString', coordinates: [[west, south], [east, south], [east, north], [west, north], [west, south]] },
    })
  }
  for (const layer of data?.layers ?? []) {
    for (const feature of layer.features) {
      if ('offset_s' in feature.properties && feature.properties.offset_s !== offset) continue
      const properties = { ...feature.properties, role: layer.role, color: '' }
      if ('availability_status' in feature.properties) properties.color = roadLegend[roadStatus(feature.properties, offset)].color
      if ('observation_type' in feature.properties) properties.color = observationLegend[feature.properties.observation_type].color
      collection.features.push({ ...feature, properties })
    }
  }
  if (route) collection.features.push({ type: 'Feature', geometry: route, properties: { role: 'route' } })
  return collection
}

export const forecastSource = 'which-way-forecast'

export function addForecastLayers(map: MapLibreMap) {
  const source = forecastSource
  map.addSource(source, { type: 'geojson', data: mapFeatures(undefined, 0) })
  const featureColor: ExpressionSpecification = ['get', 'color']
  map.addLayer({
    id: 'hazard', type: 'fill', source, filter: ['==', ['get', 'role'], 'hazard_forecast'],
    paint: { 'fill-color': '#ef6944', 'fill-opacity': 0.36, 'fill-outline-color': '#a12816' },
  })
  map.addLayer({
    id: 'scenario-extent', type: 'line', source, filter: ['==', ['get', 'role'], 'scenario_extent'],
    paint: { 'line-color': '#1f5fbf', 'line-width': 2, 'line-dasharray': [4, 3] },
  })
  map.addLayer({
    id: 'observation-area', type: 'fill', source,
    filter: ['all', ['==', ['get', 'role'], 'observations'], ['==', ['geometry-type'], 'Polygon']],
    paint: { 'fill-color': featureColor, 'fill-opacity': 0.58 },
  })
  map.addLayer({
    id: 'road-clock', type: 'line', source, filter: ['==', ['get', 'role'], 'road_clock'],
    paint: { 'line-color': featureColor, 'line-width': 5 },
  })
  map.addLayer({
    id: 'route-outline', type: 'line', source, filter: ['==', ['get', 'role'], 'route'],
    paint: { 'line-color': '#fff', 'line-width': 9 },
  })
  map.addLayer({
    id: 'route', type: 'line', source, filter: ['==', ['get', 'role'], 'route'],
    paint: { 'line-color': '#1468cb', 'line-width': 5 },
  })
  map.addLayer({
    id: 'observation-point', type: 'circle', source,
    filter: ['all', ['==', ['get', 'role'], 'observations'], ['==', ['geometry-type'], 'Point']],
    paint: { 'circle-color': featureColor, 'circle-radius': 7, 'circle-stroke-color': '#fff', 'circle-stroke-width': 2 },
  })
  map.addLayer({
    id: 'destinations', type: 'circle', source, filter: ['==', ['get', 'role'], 'evacuation_points'],
    paint: { 'circle-color': '#087c8d', 'circle-radius': 7, 'circle-stroke-color': '#fff', 'circle-stroke-width': 2 },
  })
}
