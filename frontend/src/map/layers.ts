import type { FeatureCollection } from 'geojson'
import type { ExpressionSpecification, MapLibreMap } from 'maplibre-gl'
import type { Bounds, LineString, RouteRiskLevel, TravelMode } from '../api/types'
import { riskColors } from '../api/routeRisk'
import type { ForecastData, ObservationType, RoadProperties, RoadStatus } from './artifacts'
import { deadlineLegend, deadlineState } from './deadlines'

export const roadLegend: Record<RoadStatus, { label: string; color: string }> = {
  already_affected: { label: 'Affected at selected time', color: '#ef493f' },
  predicted_affected: { label: 'Predicted to be affected later', color: '#ffba27' },
  not_affected_within_horizon: { label: 'No modeled impact within the horizon', color: '#5df385' },
  unknown: { label: 'Unknown coverage', color: '#768090' },
}

export const observationLegend: Record<ObservationType, { label: string; color: string }> = {
  thermal_anomaly: { label: 'Thermal anomaly', color: '#c46112' },
  active_fire: { label: 'Active fire', color: '#a21529' },
  burned_area: { label: 'Burned area', color: '#735446' },
  synthetic_ignition: { label: 'Synthetic ignition', color: '#7946ae' },
}

// Route colour when no risk assessment is attached (for example an operator preview).
export const neutralRouteColor = '#61daf7'
export const alternativeRouteColor = '#9aa8b4'

export function routeColor(risk?: RouteRiskLevel) {
  return risk ? riskColors[risk] : neutralRouteColor
}

export function roadStatus(properties: RoadProperties, offset: number): RoadStatus {
  if (properties.availability_status === 'predicted_affected'
    && properties.seconds_to_hazard !== null && offset >= properties.seconds_to_hazard) return 'already_affected'
  return properties.availability_status
}

export function initialRouteBearing(route?: LineString) {
  const start = route?.coordinates[0]
  const next = start && route?.coordinates.find(([longitude, latitude]) => longitude !== start[0] || latitude !== start[1])
  if (!start || !next) return undefined
  const radians = Math.PI / 180
  const latitude = start[1] * radians
  const nextLatitude = next[1] * radians
  const delta = (next[0] - start[0]) * radians
  return Math.atan2(Math.sin(delta) * Math.cos(nextLatitude),
    Math.cos(latitude) * Math.sin(nextLatitude) - Math.sin(latitude) * Math.cos(nextLatitude) * Math.cos(delta)) / radians
}

export function mapFeatures(data: ForecastData | undefined, offset: number, route?: LineString, bounds?: Bounds,
  bearing?: number, roadOffset = offset, deadlineTime?: string, deadlineNode?: string, futureHazards = false,
  access?: LineString, risk?: RouteRiskLevel, blockers: readonly string[] = [], mode: TravelMode = 'driving',
  alternative?: LineString): FeatureCollection {
  const collection: FeatureCollection = { type: 'FeatureCollection', features: [] }
  if (bounds) {
    const [west, south, east, north] = bounds
    collection.features.push({
      type: 'Feature', properties: { role: 'scenario_extent' },
      geometry: { type: 'LineString', coordinates: [[west, south], [east, south], [east, north], [west, north], [west, south]] },
    })
  }
  for (const layer of data?.layers ?? []) {
    if (layer.role === 'evacuation_deadlines') {
      if (deadlineTime) {
        for (const feature of layer.features) {
          const color = deadlineLegend[deadlineState(feature.properties, deadlineTime)].color
          collection.features.push({ ...feature, properties: {
            ...feature.properties, role: layer.role, color, selected: feature.properties.node_id === deadlineNode,
          } })
        }
      }
      continue
    }
    for (const feature of layer.features) {
      if ('offset_s' in feature.properties && feature.properties.offset_s !== offset) {
        if (futureHazards && feature.properties.offset_s > offset) {
          collection.features.push({ ...feature, properties: { ...feature.properties, role: 'future_hazard' } })
        }
        continue
      }
      const properties = { ...feature.properties, role: layer.role, color: '' }
      if ('availability_status' in feature.properties) properties.color = roadLegend[roadStatus(feature.properties, roadOffset)].color
      if ('observation_type' in feature.properties) properties.color = observationLegend[feature.properties.observation_type].color
      collection.features.push({ ...feature, properties })
      if ('edge_id' in feature.properties && layer.role === 'road_clock' && blockers.includes(feature.properties.edge_id)) {
        collection.features.push({ ...feature, properties: { role: 'comparison_blocker' } })
      }
    }
  }
  // Straight access leg from an off-graph start to the attached road node. It is not part of the evaluated route.
  if (route && access) collection.features.push({ type: 'Feature', geometry: access, properties: { role: 'route_access' } })
  // The other travel mode's route, thin and grey, only for comparison. Its style is the opposite mode's.
  if (route && alternative) {
    collection.features.push({ type: 'Feature', geometry: alternative,
      properties: { role: 'route_alternative', dotted: mode === 'driving' } })
  }
  if (route) {
    // Walking is always dotted; driving stays solid unless the assessment is caution or unsafe (dashed).
    const dotted = mode === 'walking'
    collection.features.push({ type: 'Feature', geometry: route,
      properties: { role: 'route', mode, color: routeColor(risk), dotted, dashed: !dotted && risk !== undefined && risk !== 'safe' } })
    const origin = route.coordinates[0]
    if (origin && bearing !== undefined) {
      collection.features.push({ type: 'Feature', geometry: { type: 'Point', coordinates: origin }, properties: { role: 'route_origin', bearing } })
    }
  }
  return collection
}

export const forecastSource = 'which-way-forecast'

function addNavigationImages(map: MapLibreMap) {
  const canvas = document.createElement('canvas')
  canvas.width = canvas.height = 16
  const brush = canvas.getContext('2d')
  if (!brush) return
  brush.strokeStyle = '#ff5148'
  brush.lineWidth = 2
  brush.beginPath()
  for (const x of [-16, 0, 16]) {
    brush.moveTo(x, 16)
    brush.lineTo(x + 16, 0)
  }
  brush.stroke()
  map.addImage('navigation-hatch', brush.getImageData(0, 0, 16, 16))
  brush.clearRect(0, 0, 16, 16)
  brush.strokeStyle = '#f8be2d'
  brush.stroke()
  map.addImage('future-hatch', brush.getImageData(0, 0, 16, 16))

  canvas.width = canvas.height = 64
  brush.beginPath()
  brush.moveTo(32, 5)
  brush.lineTo(54, 54)
  brush.lineTo(32, 44)
  brush.lineTo(10, 54)
  brush.closePath()
  const blue = brush.createLinearGradient(11, 12, 53, 53)
  blue.addColorStop(0, '#70c9ff')
  blue.addColorStop(.5, '#238dff')
  blue.addColorStop(1, '#1552e5')
  brush.fillStyle = blue
  brush.fill()
  brush.strokeStyle = '#eef5ff'
  brush.lineWidth = 4
  brush.lineJoin = 'round'
  brush.stroke()
  map.addImage('navigation-heading', brush.getImageData(0, 0, 64, 64), { pixelRatio: 2 })
  return true
}

export function addForecastLayers(map: MapLibreMap, navigation = false, operator = false) {
  const source = forecastSource
  map.addSource(source, { type: 'geojson', data: mapFeatures(undefined, 0) })
  const featureColor: ExpressionSpecification = ['get', 'color']
  map.addLayer({
    id: 'hazard', type: 'fill', source, filter: ['==', ['get', 'role'], 'hazard_forecast'],
    paint: { 'fill-color': navigation ? '#7e1e19' : '#ef6944', 'fill-opacity': 0.36, 'fill-outline-color': navigation ? '#ff5148' : '#a12816' },
  })
  const navigationImages = navigation && addNavigationImages(map)
  if (navigationImages) {
    map.addLayer({
      id: 'future-hazard-hatch', type: 'fill', source, filter: ['==', ['get', 'role'], 'future_hazard'],
      paint: { 'fill-pattern': 'future-hatch', 'fill-opacity': .38 },
    }, 'hazard')
    map.addLayer({
      id: 'future-hazard-outline', type: 'line', source, filter: ['==', ['get', 'role'], 'future_hazard'],
      paint: { 'line-color': '#f8be2d', 'line-width': 2, 'line-dasharray': [3, 2] },
    }, 'hazard')
    map.addLayer({
      id: 'navigation-hazard-hatch', type: 'fill', source, filter: ['==', ['get', 'role'], 'hazard_forecast'],
      paint: { 'fill-pattern': 'navigation-hatch', 'fill-opacity': .65 },
    })
    map.addLayer({
      id: 'navigation-hazard-outline', type: 'line', source, filter: ['==', ['get', 'role'], 'hazard_forecast'],
      paint: { 'line-color': '#ff5148', 'line-width': 1.5, 'line-opacity': .9 },
    })
  }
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
    id: 'route-access', type: 'line', source, filter: ['==', ['get', 'role'], 'route_access'],
    layout: { 'line-cap': 'round' },
    paint: { 'line-color': navigation ? '#d8e6f2' : '#1468cb', 'line-width': 3, 'line-dasharray': [1.5, 2] },
  })
  for (const dotted of [false, true]) {
    map.addLayer({
      id: dotted ? 'route-alternative-walk' : 'route-alternative', type: 'line', source,
      filter: ['all', ['==', ['get', 'role'], 'route_alternative'], ['==', ['get', 'dotted'], dotted]],
      layout: { 'line-join': 'round', 'line-cap': 'round' },
      paint: { 'line-color': alternativeRouteColor, 'line-width': dotted ? 4 : 3, 'line-opacity': .75,
        ...(dotted ? { 'line-dasharray': [0.1, 2] } : {}) },
    })
  }
  const drawn = (dashed: boolean): ExpressionSpecification =>
    ['all', ['==', ['get', 'role'], 'route'], ['==', ['get', 'dotted'], false], ['==', ['get', 'dashed'], dashed]]
  map.addLayer({
    id: 'route-outline', type: 'line', source, filter: ['all', ['==', ['get', 'role'], 'route'], ['==', ['get', 'dotted'], false]],
    paint: { 'line-color': navigation ? '#092b27' : '#fff', 'line-width': navigation ? 10 : 9 },
  })
  map.addLayer({
    id: 'route', type: 'line', source, filter: drawn(false),
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': featureColor, 'line-width': navigation ? 7 : 5 },
  })
  map.addLayer({
    id: 'route-risk', type: 'line', source, filter: drawn(true),
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': featureColor, 'line-width': navigation ? 7 : 5, 'line-dasharray': [2, 1.5] },
  })
  // Walking routes: round dots, clearly distinct from the solid or dashed driving line.
  map.addLayer({
    id: 'route-walk', type: 'line', source, filter: ['all', ['==', ['get', 'role'], 'route'], ['==', ['get', 'dotted'], true]],
    layout: { 'line-join': 'round', 'line-cap': 'round' },
    paint: { 'line-color': featureColor, 'line-width': navigation ? 9 : 7, 'line-dasharray': [0.1, 1.8] },
  })
  map.addLayer({
    id: 'comparison-blockers', type: 'line', source, filter: ['==', ['get', 'role'], 'comparison_blocker'],
    paint: { 'line-color': riskColors.unsafe, 'line-width': 8, 'line-dasharray': [1.4, 1] },
  })
  map.addLayer({
    id: 'observation-point', type: 'circle', source,
    filter: ['all', ['==', ['get', 'role'], 'observations'], ['==', ['geometry-type'], 'Point']],
    paint: { 'circle-color': featureColor, 'circle-radius': 7, 'circle-stroke-color': '#fff', 'circle-stroke-width': 2 },
  })
  map.addLayer({
    id: 'destinations', type: 'circle', source, filter: ['==', ['get', 'role'], 'evacuation_points'],
    paint: { 'circle-color': navigation ? '#62f5cb' : '#087c8d', 'circle-radius': 7, 'circle-stroke-color': '#fff', 'circle-stroke-width': 2 },
  })
  map.addLayer({
    id: 'evacuation-deadlines', type: 'circle', source, filter: ['==', ['get', 'role'], 'evacuation_deadlines'],
    paint: {
      'circle-color': featureColor, 'circle-radius': ['case', ['==', ['get', 'selected'], true], 10, 7],
      'circle-stroke-color': '#161d21', 'circle-stroke-width': 2,
    },
  })
  if (operator) {
    map.addLayer({
      id: 'navigation-origin', type: 'circle', source, filter: ['==', ['get', 'role'], 'route_origin'],
      paint: { 'circle-color': '#28cafd', 'circle-radius': 8, 'circle-stroke-color': '#091e2c', 'circle-stroke-width': 2 },
    })
  } else if (navigationImages) {
    map.addLayer({
      id: 'navigation-origin', type: 'symbol', source, filter: ['==', ['get', 'role'], 'route_origin'],
      layout: {
        'icon-image': 'navigation-heading', 'icon-rotate': ['number', ['get', 'bearing']],
        'icon-rotation-alignment': 'map', 'icon-allow-overlap': true, 'icon-ignore-placement': true,
      },
    })
  }
}
