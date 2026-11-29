export function formatDistance(metres: number) {
  if (metres < 1000) return `${Math.round(metres)} m`
  return `${(metres / 1000).toFixed(1)} km`
}

export function formatAverageSpeed(metres: number, seconds: number) {
  if (seconds <= 0) return undefined
  return `${(metres / seconds * 3.6).toFixed(1)} km/h`
}

export function attachmentText(metres: number | undefined) {
  return metres === undefined ? '' : `Starts at the nearest road, ${Math.round(metres)} m away`
}

export const speedAssumptions = 'Car speeds follow OSM road class and speed limits, up to 90 km/h. Walking assumes 1.2 m/s on roads, 1.0 m/s on unpaved paths and 0.5 m/s on steps.'
