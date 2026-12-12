import axios from 'axios'
import { apiClient } from './client'

export async function fetchHealth(service, signal) {
  const startedAt = performance.now()
  try {
    const { data } = await apiClient.get(service.endpoint, { signal })
    if (!data || data.status !== 'ok' || data.service !== service.expectedService) {
      throw new Error('INVALID_HEALTH_RESPONSE')
    }
    return { status: 'ok', checkedAt: Date.now(), responseTime: Math.round(performance.now() - startedAt) }
  } catch (error) {
    if (axios.isCancel(error)) throw error
    // Never render raw backend errors, credentials, or stack traces.
    if (error.message === 'INVALID_HEALTH_RESPONSE') throw new Error('The service returned an unexpected health response.')
    if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') throw new Error('The health check timed out. Try refreshing.')
    if (error.response?.status === 503) throw new Error('The dependency is unavailable. Check that its local service is running.')
    if (error.response) throw new Error(`Health check failed (HTTP ${error.response.status}).`)
    throw new Error('Unable to reach the service. Check your local development environment.')
  }
}
