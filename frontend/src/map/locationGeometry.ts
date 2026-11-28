import type { FeatureCollection, Point, Polygon, Position } from 'geojson'
import type { LocationSelection } from '../citizen/browserLocation'

const earthRadius = 6_371_008.8
const radians = Math.PI / 180

export function locationGeometry(location?: LocationSelection): FeatureCollection<Point | Polygon> {
  if (!location) return { type: 'FeatureCollection', features: [] }
  const { coordinates, accuracy } = location
  const features: FeatureCollection<Point | Polygon>['features'] = [{
    type: 'Feature', geometry: { type: 'Point', coordinates }, properties: {},
  }]
  if (accuracy && accuracy <= Math.PI * earthRadius) {
    const [lng, lat] = coordinates
    const latitude = lat * radians
    const radius = accuracy / earthRadius
    const ring = Array.from({ length: 48 }, (_, index): Position => {
      const bearing = -index * Math.PI / 24
      const sine = Math.sin(latitude) * Math.cos(radius) + Math.cos(latitude) * Math.sin(radius) * Math.cos(bearing)
      const north = Math.asin(Math.max(-1, Math.min(1, sine)))
      const east = Math.atan2(Math.sin(bearing) * Math.sin(radius) * Math.cos(latitude),
        Math.cos(radius) - Math.sin(latitude) * Math.sin(north))
      // Keep the ring continuous when it crosses the antimeridian. MapLibre wraps it for display.
      return [lng + east / radians, north / radians]
    })
    ring.push(ring[0]!)
    features.unshift({ type: 'Feature', geometry: { type: 'Polygon', coordinates: [ring] }, properties: {} })
  }
  return { type: 'FeatureCollection', features }
}
