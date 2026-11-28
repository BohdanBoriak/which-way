export function parseIncidentId(value: unknown) {
  return typeof value === 'string' && /^[A-Za-z0-9_-]+$/.test(value) ? value : ''
}

export async function resolveConfiguredDemo(signal: AbortSignal): Promise<string> {
  signal.throwIfAborted()
  // Keep compatibility with existing builds until an agreed backend discovery API is available.
  return parseIncidentId(import.meta.env.VITE_DEMO_INCIDENT_ID)
}
