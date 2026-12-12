import { afterEach, describe, expect, it, vi } from 'vitest'
import { apiClient } from './client'
import { fetchHealth } from './health'

const service = { endpoint: '/api/health', expectedService: 'smartstock-fastapi' }
afterEach(() => vi.restoreAllMocks())

describe('health API validation', () => {
  it('only accepts a successful health payload from the intended service', async () => {
    vi.spyOn(apiClient, 'get').mockResolvedValue({ data: { service: 'smartstock-fastapi', status: 'ok' } })
    await expect(fetchHealth(service)).resolves.toMatchObject({ status: 'ok', checkedAt: expect.any(Number), responseTime: expect.any(Number) })
  })
  it.each([{ status: 'unavailable' }, { status: 'ok', service: 'wrong-service' }, '<html>fallback</html>'])('rejects invalid HTTP 200 health bodies: %j', async (data) => {
    vi.spyOn(apiClient, 'get').mockResolvedValue({ data })
    await expect(fetchHealth(service)).rejects.toThrow('unexpected health response')
  })
  it('replaces unavailable dependency details with a safe message', async () => {
    vi.spyOn(apiClient, 'get').mockRejectedValue({ response: { status: 503, data: { detail: 'mysql://secret-password' } } })
    await expect(fetchHealth(service)).rejects.toThrow('dependency is unavailable')
  })
  it('reports a timed-out request clearly', async () => {
    vi.spyOn(apiClient, 'get').mockRejectedValue({ code: 'ECONNABORTED' })
    await expect(fetchHealth(service)).rejects.toThrow('timed out')
  })
})
