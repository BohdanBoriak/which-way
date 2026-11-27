import { ApiError, apiGet } from './client'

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
