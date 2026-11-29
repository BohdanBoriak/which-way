// API shapes from contracts/openapi.yaml and its referenced GeoJSON schema.
export type Position = [longitude: number, latitude: number]
export type Bounds = [west: number, south: number, east: number, north: number]
export type Point = { type: 'Point'; coordinates: Position }
export type LineString = { type: 'LineString'; coordinates: Position[] }
export type ScenarioType = 'historical' | 'current' | 'synthetic'
export type Provenance = 'observed' | 'modeled' | 'synthetic'
export type Source = {
  source_id: string
  name: string
  provenance: 'observed' | 'synthetic'
  dataset_reference: string
}
export type Observation = {
  observation_id: string
  source_id: string
  observed_at: string
  received_at: string
}
export type DestinationProperties = {
  destination_id: string
  name: string
  source: string
  provenance: 'observed' | 'synthetic'
  verification_status: 'demonstration' | 'unverified' | 'officially_verified'
  // Absent means named_place. A safe_point is a routable node outside the modeled fire, not in the published list.
  kind?: DestinationKind
}
export type DestinationKind = 'named_place' | 'safe_point'
export type Destination = DestinationProperties & { position: Point }
export type Scenario = {
  scenario_id: string
  name: string
  description: string
  hazard_type: 'wildfire'
  scenario_type: ScenarioType
  bounds: Bounds
  reference_time: string
  data_sources: Source[]
}
export type ScenarioDetail = Scenario & {
  initial_observations: Observation[]
  demonstration_start_positions: { id: string; name: string; position: Point; provenance: 'synthetic' }[]
  evacuation_points: Destination[]
}
export type Incident = { incident_id: string; scenario_id: string; created_at: string } &
  ({ status: 'created'; forecast_id: null } | { status: 'active'; forecast_id: string })
export type StartForecast = {
  initial_observation:
    | { kind: 'catalog_observation'; source_id: string; observation_id: string }
    | { kind: 'synthetic_ignition'; position: Point; observed_at: string }
  forecast_reference_time: string
  forecast_horizon_s: number
  forecast_step_s: number
  demo_weather_override?: { demonstration_only: true; wind_speed_m_s: number; wind_from_deg: number }
}
export type ErrorDetail = { code: string; message: string }
export type Forecast = { forecast_id: string; incident_id: string; created_at: string } &
  ({ status: 'pending' | 'running' } | { status: 'completed'; manifest_url: string } |
   { status: 'failed'; error: ErrorDetail })
export type RouteRequest = {
  incident_id: string
  forecast_id: string
  origin: Point
  departure_time: string
  travel_mode: TravelMode
  destination_id?: string
}
export type TravelMode = 'driving' | 'walking'
export type RouteOptionsRequest = Omit<RouteRequest, 'travel_mode'>
// origin_attachment_m: straight-line metres from the requested origin to the graph node where the route starts.
// Present only when the backend attached an off-graph origin. That access leg is not evaluated against the hazard.
export type RouteRiskLevel = 'safe' | 'caution' | 'unsafe'
export type RouteRiskReason = { code: string; severity: 'info' | 'caution' | 'unsafe'; message: string; at?: string | null }
export type RouteRisk = { level: RouteRiskLevel; reasons: RouteRiskReason[] }

export type RoadType = 'paved_road' | 'unpaved_road' | 'path' | 'steps'
// Distances to the "fire": all hazard frames up to the horizon plus active detections. null when the forecast has no hazard geometry.
export type RouteSummary = {
  road_types: { type: RoadType; distance_m: number }[]
  min_distance_to_fire_m?: number | null
  destination_distance_to_fire_m?: number | null
}

export type RouteResult = { forecast_id: string; travel_mode?: TravelMode; warnings: string[]; origin_attachment_m?: number; risk?: RouteRisk } &
  ({
    status: 'route_found'
    geometry: LineString
    destination: Destination
    distance_m: number
    duration_s: number
    estimated_arrival_time: string
    minimum_time_margin_s?: number
    route_summary?: RouteSummary
  } | { status: 'no_route' | 'insufficient_data' | 'already_safe'; reason: string })

export type RouteComparison = {
  strategy: 'fastest' | 'static' | 'adaptive'
  outcome: RouteResult['status'] | 'not_evaluated'
  distance_m?: number
  duration_s?: number
  minimum_time_margin_s?: number
  first_blocking_constraint?: {
    code: 'horizon_exceeded' | 'coverage_unknown' | 'already_affected' | 'hazard_deadline'
    edge_id: string
    exit_time?: string
    hazard_arrival_time?: string
    margin_s?: number
  }
}
export type RouteOptions = Record<TravelMode, RouteResult>
export type ComparedRoutes = {
  route: RouteResult
  explanation?: { destination_id?: string; comparisons: RouteComparison[] }
}
type AlertDemonstration = { specification_version: '1.2'; demonstration_only: true }
type AlertFields = {
  hazard_type: 'wildfire'
  area: { center: Point; semi_major_axis_m: number; semi_minor_axis_m: number; azimuth_deg: number }
  onset_time: string
  recommended_action: 'evacuate'
}
type AlertValidation = { validation: { status: 'valid'; warnings: string[] } }
export type EncodeAlertRequest = AlertDemonstration & {
  reference_time: string
  alert: AlertFields & { duration_s: number }
}
export type DecodeAlertRequest = AlertDemonstration & { reference_time: string; encoded_message: string }
export type EncodeAlertResult = AlertDemonstration & AlertValidation & { encoded_message: string }
export type DecodeAlertResult = AlertDemonstration & AlertValidation & {
  alert: AlertFields & { duration_band: 'unknown' | 'under_6_hours' | 'between_6_and_12_hours' | 'between_12_and_24_hours' }
}
