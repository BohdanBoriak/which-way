import type { BrowserLocationIssue } from './browserLocation'
import type { LocationAssessment } from './locationAssessment'

export const locationIssues: Record<BrowserLocationIssue, string> = {
  unsupported: 'This browser does not support geolocation. You can select a point on the map.',
  insecure: 'Geolocation requires a secure connection. You can select a point on the map.',
  permission_denied: 'Location permission was denied. You can allow it in your browser settings or select a point on the map.',
  position_unavailable: 'Your location could not be obtained. Try again or select a point on the map.',
  timeout: 'Getting your location took too long. Try again or select a point on the map.',
}

export const assessmentCopy: Record<LocationAssessment['status'] | 'waiting' | 'checking', { title: string; description: string }> = {
  waiting: { title: 'Waiting for a location', description: 'Share your location or select a point to begin.' },
  checking: { title: 'Checking your location', description: 'Checking the available data for the selected location. This may take a few moments.' },
  active_hazard: { title: 'Active hazard detected', description: 'Open the incident to review the available information and route options.' },
  nearby_observations: {
    title: 'Satellite thermal anomalies nearby',
    description: 'These satellite observations can have several causes. They do not confirm a wildfire or a threat to your location.',
  },
  no_known_hazards: {
    title: 'No known active hazards within available coverage',
    description: 'This result is limited to the available coverage. Follow official local guidance.',
  },
  insufficient_coverage: {
    title: 'Insufficient coverage or data',
    description: 'Missing detections do not establish whether hazards are present. Follow official local guidance.',
  },
  unavailable: { title: 'Location assessment unavailable', description: 'WHICH WAY cannot assess hazards at this location right now.' },
}

export const homeCopy = {
  locationTitle: 'Your location',
  intro: 'Use your location or choose a point on the map to check what wildfire information is available nearby.',
  locationAction: 'Use my location',
  refreshLocation: 'Update my location',
  obtaining: 'Obtaining your location…',
  refining: 'Improving location accuracy…',
  gpsAvailable: 'Current location available',
  manualAvailable: 'Map point selected',
  accuracy: 'Estimated accuracy',
  lowAccuracy: 'Location accuracy is low. Try updating your location or choose a point on the map.',
  selectedAt: 'Position recorded',
  coordinates: 'Coordinates',
  mapLabel: 'Location map',
  chooseMap: 'Choose on map',
  chooseCenter: 'Use map center',
  pickHint: 'Tap the map, or move the map and use its center.',
  cancel: 'Cancel',
  mapLoading: 'Loading map…',
  mapUnavailable: 'The map could not be loaded.',
  help: 'Emergency help',
  call: 'Call 112 in Ukraine',
  demo: 'Demonstration',
  operator: 'Operator sign-in',
  openIncident: 'Open incident',
  disclaimer: 'Experimental decision-support prototype. Follow official instructions from emergency services.',
} as const

export const demoCopy = {
  unavailable: 'Demonstration unavailable',
  noIncident: 'No training incident is available right now. Open a demonstration link shared by an operator or try again later.',
  noForecast: 'This training incident has no published forecast yet.',
  noRoutes: 'Routing data is unavailable for this training incident.',
  syntheticOnly: 'This demonstration requires a synthetic training scenario.',
  home: 'Return to the location map',
} as const

export const observationCopy = {
  unverified: 'No recent thermal anomalies were found in the available data. Coverage is unconfirmed, so hazards may still be present.',
  total: 'Satellite thermal anomalies found nearby: {count}',
  distance: '{distance} from your selected location',
  confidence: 'Satellite detection confidence: {confidence}',
  listLimit: 'The list and map include the {shown} nearest anomalies out of {count} found.',
  source: 'Source: {source}',
} as const
