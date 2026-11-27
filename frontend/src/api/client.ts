import type { ErrorDetail } from './types'

export class ApiError extends Error {
  constructor(message: string, readonly status: number | null = null, readonly code?: string) {
    super(message)
    this.name = 'ApiError'
  }
}

async function request<T>(path: string, signal?: AbortSignal, body?: object): Promise<T> {
  let response: Response
  try {
    response = await fetch(path, {
      method: body ? 'POST' : 'GET',
      headers: { Accept: 'application/json', ...(body && { 'Content-Type': 'application/json' }) },
      body: body && JSON.stringify(body),
      cache: path.startsWith('/api/') ? 'no-store' : 'default',
      signal,
    })
  } catch (error) {
    if (signal?.aborted || (error instanceof DOMException && error.name === 'AbortError')) throw error
    throw new ApiError(path.startsWith('/api/') ? 'Backend is unreachable' : 'Forecast artifacts are unreachable', null, 'network_unavailable')
  }

  if (!response.ok) {
    const payload = await response.json().catch(() => null) as { error?: Partial<ErrorDetail> } | null
    const detail = payload?.error
    const code = typeof detail?.code === 'string' && /^[a-z][a-z0-9_]*$/.test(detail.code) ? detail.code : undefined
    if (code && response.status < 500 && typeof detail?.message === 'string' && detail.message.trim()) {
      throw new ApiError(detail.message, response.status, code)
    }
    const message = response.status === 404 ? 'The requested item was not found.'
      : response.status === 422 ? 'Check the request details and try again.'
        : 'The service could not complete the request. Try again.'
    throw new ApiError(message, response.status, code)
  }

  try {
    return await response.json() as T
  } catch (error) {
    if (signal?.aborted) throw error
    throw new ApiError('The server returned invalid JSON', response.status)
  }
}

function apiPath(path: string) {
  if (!path.startsWith('/api/')) throw new ApiError(`API path must start with /api/: ${path}`)
  return path
}

export async function apiGet<T>(path: string, signal?: AbortSignal) {
  return request<T>(apiPath(path), signal)
}

export async function apiPost<T>(path: string, body: object, signal?: AbortSignal) {
  return request<T>(apiPath(path), signal, body)
}

export function artifactGet(path: string, signal?: AbortSignal) {
  if (!/^\/data\/forecasts\/[A-Za-z0-9_-]+\/(manifest\.json|[A-Za-z0-9_-]+\.geojson)$/.test(path)) {
    throw new ApiError('Invalid forecast artifact URL')
  }
  return request<unknown>(path, signal)
}

export function describeError(error: unknown) {
  return error instanceof ApiError ? error.message : 'Could not complete the request. Try again.'
}

export function isConnectionError(error: unknown) {
  return error instanceof ApiError && (error.code === 'network_unavailable' || (error.status !== null && error.status >= 500))
}
