const copy = {
  action: 'Get a route away from this fire',
  label: 'Current event · live satellite data, experimental forecast',
  building: 'Building a forecast from the satellite detection… ~20–40 s',
  waiting: 'The forecast is still running. Checking again…',
  opening: 'Forecast ready. Opening the route view…',
  noHotspot: 'No recent nominal or high confidence satellite detection is close enough to build a forecast.',
  noThreat: 'The nearest satellite detection is {distance} km away, beyond {radius} km. An evacuation route is not needed now. Follow official information.',
  tooFar: 'This point is too far from the detection for one forecast area. Choose a point closer to the fire.',
  busy: 'Another forecast is being prepared. Try again in a minute.',
  limit: 'The hourly limit for new live forecasts is reached. Try again later.',
  unavailable: 'A live forecast could not be prepared right now. Follow official instructions.',
  failed: 'The forecast could not be completed for this detection.',
  detection: 'Detection {distance} km away · {time}',
  assumptions: 'Assumptions and limits',
} as const

export type LiveGuidanceMessage = keyof typeof copy

export function guidanceText(key: LiveGuidanceMessage, values?: Record<string, string | number>) {
  const text: string = copy[key]
  return values ? text.replace(/\{(\w+)\}/g, (token, name: string) => String(values[name] ?? token)) : text
}
