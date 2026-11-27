// Centralized HTTP client for the WHICH WAY backend.
// All backend requests go through this module and use same-origin relative URLs (/api/...).

export class ApiError extends Error {
  readonly status: number | null

  constructor(message: string, status: number | null = null) {
    super(message)
    this.name = 'ApiError'
    this.status = status
  }
}

export async function apiGet<T>(path: string, signal?: AbortSignal): Promise<T> {
  if (!path.startsWith('/api/')) {
    throw new ApiError(`API path must start with /api/: ${path}`)
  }

  let response: Response
  try {
    response = await fetch(path, { headers: { Accept: 'application/json' }, signal })
  } catch (error) {
    if (error instanceof DOMException && error.name === 'AbortError') throw error
    throw new ApiError('Backend is unreachable')
  }

  if (!response.ok) {
    throw new ApiError(`Request failed with HTTP ${response.status}`, response.status)
  }

  try {
    return (await response.json()) as T
  } catch {
    throw new ApiError('Backend returned invalid JSON', response.status)
  }
}
