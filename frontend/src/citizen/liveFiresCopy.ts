const copy = {
  caption: 'NASA FIRMS VIIRS · last 24 h',
  updated: 'updated {time}',
  stale: 'data is out of date',
  noGuarantee: 'No points does not mean no fire.',
  truncated: 'Showing {shown} of {count}. Zoom in to see all.',
  source: 'Data source',
  low: 'low',
  nominal: 'nominal',
  high: 'high',
  legend: 'Detection confidence',
  unavailable: 'Satellite fire data is unavailable right now.',
  disabled: 'Satellite fire layer is off on this server.',
  loading: 'Loading satellite fire data…',
} as const

export type LiveFiresMessage = keyof typeof copy

export function liveFiresText(key: LiveFiresMessage, values?: Record<string, string | number>) {
  const text: string = copy[key]
  return values ? text.replace(/\{(\w+)\}/g, (token, name: string) => String(values[name] ?? token)) : text
}
