import type { LngLatLike } from 'maplibre-gl'

// Keyless public basemap. Replace if the team agrees on another tile source.
export const DEFAULT_STYLE_URL = 'https://tiles.openfreemap.org/styles/positron'

// Neutral initial view over Ukraine until an incident provides its own extent.
export const DEFAULT_CENTER: LngLatLike = [31.2, 48.4]
export const DEFAULT_ZOOM = 5
