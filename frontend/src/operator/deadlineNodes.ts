import { formatDistance } from '../shared/routeMetrics'

export type NamedPlace = { name: string; coordinates: readonly number[] }
type NodeFeature = { geometry: { coordinates: readonly number[] }; properties: { node_id: string } }

// Places further than this from a node are not used to name it.
const NEAR_LIMIT_M = 10_000

function metresBetween(a: readonly number[], b: readonly number[]) {
  const rad = Math.PI / 180
  const [lon1 = 0, lat1 = 0] = a
  const [lon2 = 0, lat2 = 0] = b
  const h = Math.sin((lat2 - lat1) * rad / 2) ** 2
    + Math.cos(lat1 * rad) * Math.cos(lat2 * rad) * Math.sin((lon2 - lon1) * rad / 2) ** 2
  return 2 * 6_371_000 * Math.asin(Math.min(1, Math.sqrt(h)))
}

/** Readable labels for deadline nodes: "Node near <place> · 1.2 km", else "Road node #N". Keyed by node ID. */
export function deadlineNodeLabels(features: readonly NodeFeature[], places: readonly NamedPlace[]) {
  const labels = new Map<string, string>()
  features.forEach(({ geometry, properties }, index) => {
    let best: { name: string; metres: number } | undefined
    for (const place of places) {
      const metres = metresBetween(geometry.coordinates, place.coordinates)
      if (Number.isFinite(metres) && (!best || metres < best.metres)) best = { name: place.name, metres }
    }
    labels.set(properties.node_id, best && best.metres <= NEAR_LIMIT_M
      ? `Node near ${best.name} · ${formatDistance(best.metres)}` : `Road node #${index + 1}`)
  })
  // Two nodes may share a nearest place and distance; keep every option distinct.
  const seen = new Map<string, number>()
  for (const [id, label] of labels) {
    const count = (seen.get(label) ?? 0) + 1
    seen.set(label, count)
    if (count > 1) labels.set(id, `${label} (${count})`)
  }
  return labels
}
