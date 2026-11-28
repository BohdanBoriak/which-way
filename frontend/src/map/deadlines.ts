import type { DeadlineProperties } from './artifacts'

export const deadlineLegend = {
  deadline_open: { label: 'Within modeled departure time', color: '#64e5d2' },
  deadline_passed: { label: 'Modeled deadline passed', color: '#ff6c60' },
  no_route: { label: 'No admissible route in the model', color: '#d4a6ff' },
  insufficient_data: { label: 'Insufficient data', color: '#a4b1c0' },
} as const

export function deadlineState(properties: DeadlineProperties, modelTime: string): keyof typeof deadlineLegend {
  if (properties.status !== 'deadline_known') return properties.status
  return Date.parse(modelTime) <= Date.parse(properties.latest_departure_time) ? 'deadline_open' : 'deadline_passed'
}
