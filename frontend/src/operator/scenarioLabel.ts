// Short scenario label for the operator header. The full name stays in the option tooltip, the map label and the
// scenario panel. "Chornobyl exclusion zone wildfire, 23 April 2020 (Copernicus EMSR435)" -> "Chornobyl 2020 · EMSR435".
const MAX_LENGTH = 24

export function shortScenarioLabel(name: string) {
  const full = name.replace(/\s+/g, ' ').trim()
  if (full.length <= MAX_LENGTH) return full
  const code = full.match(/\bEMSR\d+\b/)?.[0]
  const year = full.match(/\b(19|20)\d{2}\b/)?.[0]
  const head = full.split(/[,(]/)[0]!.trim()
  if (code || year) {
    const place = head.split(' ')[0]!
    return [[place, year].filter(Boolean).join(' '), code].filter(Boolean).join(' · ')
  }
  let short = ''
  for (const word of head.split(' ')) {
    if ((short ? short.length + 1 : 0) + word.length > MAX_LENGTH - 1) break
    short = short ? `${short} ${word}` : word
  }
  return short && short.length < full.length ? `${short}…` : full
}
