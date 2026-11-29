import type { ActionState } from './engine'

export const guidance: Record<ActionState, { title: string; description: string }> = {
  alert_received: {
    title: 'Check the instructions for this incident',
    description: 'This simulated alert opens the incident in your browser.',
  },
  forecast_unavailable: {
    title: 'Check official instructions for your area',
    description: 'No forecast has been published yet.',
  },
  location_required: {
    title: 'Confirm where you would leave from',
    description: 'Choose a starting point to check a car or walking route for your departure time.',
  },
  route_available: {
    title: 'Review your route',
    description: 'The model found a route for the selected point and time. Follow official instructions.',
  },
  evacuating: {
    title: 'Keep the destination and route details in view',
    description: 'If you are driving, use this screen only after you have stopped safely. Follow official instructions and directions on the ground.',
  },
  route_invalidated: {
    title: 'Check the route again',
    description: 'The previous route has been withdrawn. Check the current forecast and departure details.',
  },
  no_route: {
    title: 'No route found',
    description: 'Follow official instructions from emergency services.',
  },
  already_safe: {
    title: 'You are already outside the modeled fire area',
    description: 'A walking route is not needed now. Stay alert and follow official instructions.',
  },
  insufficient_data: {
    title: 'Not enough route data',
    description: 'The available forecast or inputs cannot support a route recommendation.',
  },
  assistance_required: {
    title: 'Contact emergency services if you need help',
    description: 'If you are in Ukraine, use the emergency number 112. Be ready to describe your location and situation.',
  },
  arrived: {
    title: 'You marked arrival',
    description: 'Follow the instructions at the destination.',
  },
  connection_lost: {
    title: 'Check your connection',
    description: 'Current route information cannot be verified. Check official instructions. Emergency help remains available through your phone when service is available.',
  },
  data_stale: {
    title: 'Refresh the forecast before checking a route',
    description: 'The published forecast time window has ended. Current road conditions need to be checked again.',
  },
}
