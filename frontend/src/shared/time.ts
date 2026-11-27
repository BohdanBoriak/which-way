export function utcInput(timestamp: string) {
  return timestamp.slice(0, 19)
}

export function fromUtcInput(value: string) {
  return new Date(`${value}Z`).toISOString().replace(/\.000Z$/, 'Z')
}

export function atOffset(reference: string, seconds: number) {
  return new Date(Date.parse(reference) + seconds * 1000).toISOString()
}

export function formatUtc(timestamp: string) {
  return new Intl.DateTimeFormat('en-GB', {
    dateStyle: 'medium', timeStyle: 'medium', timeZone: 'UTC',
  }).format(new Date(timestamp)) + ' UTC'
}
