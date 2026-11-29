export function tr(message: string, values?: Record<string, string | number>) {
  return values ? message.replace(/\{(\w+)\}/g, (token, key: string) => String(values[key] ?? token)) : message
}
