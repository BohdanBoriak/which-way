const copy = {
  updated: 'Satellite data updated at {time}',
  stale: 'Satellite data is out of date',
  truncated: 'Showing {shown} of {count}. Zoom in to see all.',
  unavailable: 'Satellite fire data is unavailable right now.',
  disabled: 'Satellite fire layer is off on this server.',
  loading: 'Loading satellite fire data…',
} as const

export type LiveFiresMessage = keyof typeof copy

export function liveFiresText(key: LiveFiresMessage, values?: Record<string, string | number>) {
  const text: string = copy[key]
  return values ? text.replace(/\{(\w+)\}/g, (token, name: string) => String(values[name] ?? token)) : text
}
