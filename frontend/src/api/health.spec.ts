import { afterEach, describe, expect, it, vi } from 'vitest'
import { ApiError } from './client'
import { getHealth } from './health'

function mockFetch(impl: () => Promise<Response>) {
  const fetchMock = vi.fn(impl)
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('getHealth', () => {
  afterEach(() => vi.unstubAllGlobals())

  it('requests the same-origin health endpoint and returns the body', async () => {
    const fetchMock = mockFetch(async () => Response.json({ status: 'ok' }))

    await expect(getHealth()).resolves.toEqual({ status: 'ok' })
    expect(fetchMock).toHaveBeenCalledWith('/api/health', expect.anything())
  })

  it('reports HTTP errors with the status code', async () => {
    mockFetch(async () => new Response('', { status: 503 }))

    await expect(getHealth()).rejects.toMatchObject({ name: 'ApiError', status: 503 })
  })

  it('reports an unreachable backend', async () => {
    mockFetch(async () => {
      throw new TypeError('Failed to fetch')
    })

    await expect(getHealth()).rejects.toBeInstanceOf(ApiError)
  })

  it('rejects an unexpected payload', async () => {
    mockFetch(async () => Response.json({ status: 'degraded' }))

    await expect(getHealth()).rejects.toThrow('Unexpected health response')
  })
})
