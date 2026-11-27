import { ApiError, apiGet } from './client'

// GET /api/health is the only endpoint confirmed by the backend foundation.
// Types for other endpoints must come from the agreed OpenAPI contract in contracts/.
export interface HealthResponse {
  status: 'ok'
}

export async function getHealth(signal?: AbortSignal): Promise<HealthResponse> {
  const body = await apiGet<HealthResponse>('/api/health', signal)
  if (body?.status !== 'ok') {
    throw new ApiError('Unexpected health response')
  }
  return body
}
