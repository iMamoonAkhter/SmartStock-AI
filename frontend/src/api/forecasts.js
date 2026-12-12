import { z } from 'zod'
import { apiClient } from './client'
import { useAuthStore } from '../store/useAuthStore'

const id = z.number().int().positive()
const count = z.number().int().nonnegative()
const decimal = z.string().regex(/^\d+(?:\.\d{1,3})?$/)
const metadata = z.record(z.string(), z.unknown())
const warnings = z.array(z.string())
const page = (item) => z.object({ items: z.array(item), page: id, page_size: id, total: count, total_pages: count })
const release = z.object({ id, source_version_id: id, source_run_id: id, selected_candidate: z.string(), status: z.enum(['QUEUED', 'REFITTING', 'READY', 'FAILED', 'ACTIVE', 'INACTIVE']), horizon: z.literal(7), training_cutoff: z.string(), as_of: z.string(), dataset_fingerprint: z.string(), catalog_fingerprint: z.string(), qa: metadata, warnings, error_summary: z.string().nullable(), created_at: z.string(), completed_at: z.string().nullable(), activated_at: z.string().nullable(), can_activate: z.boolean(), is_stale: z.boolean() }).passthrough()
const product = z.object({ product_id: id, product_name: z.string(), sku: z.string(), unit: z.string(), predicted_quantity: decimal }).passthrough()
const forecast = z.object({ id, release_id: id, status: z.literal('COMPLETED'), horizon: z.literal(7), as_of: z.string(), fully_observed_through: z.string(), forecast_from: z.string(), forecast_through: z.string(), dataset_fingerprint: z.string(), created_at: z.string(), warnings, qa: metadata, products: z.array(product) }).passthrough()
const assessment = z.object({ id, forecast_id: id, product_id: id, product_name: z.string(), sku: z.string(), as_of: z.string(), status: z.string(), reasons: warnings, assumptions: metadata, stock: metadata, coverage_days: count.nullable(), forecast_quantity: decimal.nullable(), projected_expiry_loss: decimal.nullable(), coverage_gap: decimal.nullable(), suggested_quantity: decimal.nullable(), daily: z.array(metadata), warnings }).passthrough()
const config = (signal) => ({ signal, requiresAuth: true, timeout: 120_000 })

export function releaseIsRunning(status) { return ['QUEUED', 'REFITTING'].includes(status) }
export async function fetchForecastEligibility(signal) {
  const { data } = await apiClient.get('/api/forecasts/eligibility', config(signal))
  return z.object({ status: z.string(), can_generate: z.boolean(), reason: z.string(), horizon: z.literal(7), supported_horizons: z.array(z.number().int()), store_local_date: z.string(), fully_observed_through: z.string().nullable(), last_observed_date: z.string().nullable(), history_fingerprint: z.string().nullable(), catalog_fingerprint: z.string(), products: z.array(z.object({ product_id: id, product_name: z.string(), sku: z.string(), eligible: z.boolean(), reason: z.string(), observations: count, last_date: z.string().nullable(), missing_days: count.nullable() }).passthrough()), warnings, active_release: release.nullable(), policy: metadata }).passthrough().parse(data)
}
export async function fetchActiveRelease(signal) { const { data } = await apiClient.get('/api/ml/models/active', config(signal)); return z.object({ active_release: release.nullable() }).parse(data) }
export async function fetchReleases(params, signal) { const { data } = await apiClient.get('/api/ml/releases', { ...config(signal), params }); return page(release).parse(data) }
export async function fetchRelease(releaseId, signal) { const { data } = await apiClient.get(`/api/ml/releases/${releaseId}`, config(signal)); return release.parse(data) }
export async function fetchForecasts(params, signal) { const { data } = await apiClient.get('/api/forecasts', { ...config(signal), params }); return page(forecast).parse(data) }
export async function fetchForecast(forecastId, signal) { const { data } = await apiClient.get(`/api/forecasts/${forecastId}`, config(signal)); return forecast.parse(data) }
export async function fetchForecastPoints(forecastId, params, signal) {
  const { data } = await apiClient.get(`/api/forecasts/${forecastId}/points`, { ...config(signal), params })
  return page(z.object({ product_id: id, product_name: z.string(), sku: z.string(), forecast_date: z.string(), predicted_quantity: decimal, qa_flags: warnings }).passthrough()).parse(data)
}
export async function fetchAssessments(params, signal) { const { data } = await apiClient.get('/api/reorder/assessments', { ...config(signal), params }); return page(assessment).parse(data) }
export async function fetchAssessment(assessmentId, signal) { const { data } = await apiClient.get(`/api/reorder/assessments/${assessmentId}`, config(signal)); return assessment.parse(data) }

export async function submitForecastOperation(operation, targetId, payload, signal) {
  const endpoints = { release: `/api/ml/models/${targetId}/release`, activate: `/api/ml/releases/${targetId}/activate`, deactivate: `/api/ml/releases/${targetId}/deactivate`, generate: '/api/forecasts/generate', assess: '/api/reorder/assessments' }
  if (!Object.hasOwn(endpoints, operation)) throw new Error('INVALID_OPERATION')
  const { token, sessionVersion, store } = useAuthStore.getState()
  // Check after asynchronous Axios interceptors too: an old reviewed intent
  // must never acquire a subsequent store/session's Authorization header.
  const guard = (body) => {
    const current = useAuthStore.getState()
    if (current.token !== token || current.sessionVersion !== sessionVersion || current.store?.id !== store?.id || current.role !== 'ADMIN') throw new Error('SESSION_CHANGED')
    return body
  }
  const { data } = await apiClient.post(endpoints[operation], payload, { ...config(signal), transformRequest: [guard, ...apiClient.defaults.transformRequest] })
  return (operation === 'generate' ? forecast : operation === 'assess' ? assessment : release).parse(data)
}

export function forecastErrorMessage(error) {
  const status = error.response?.status
  if (status === 401 || error.message === 'SESSION_EXPIRED') return 'Your session has expired. Please sign in again.'
  if (status === 403) return 'Access denied. Store forecasting and release review require an administrator.'
  if (status === 404) return 'This record is unavailable in your current store.'
  if (status === 409) return 'The model, source snapshot or saved request conflicts with current state. Refresh readiness and review saved history before starting a new request.'
  if (status === 400 || status === 422) return 'The request was rejected. Review the seven-day horizon, fully observed sales date, model eligibility and explicit assumptions.'
  if (status === 503) return 'The forecasting worker or artifact is unavailable. Review saved releases before retrying the same request.'
  if (error instanceof z.ZodError) return 'The forecasting service returned an unexpected response. Review saved history before retrying the same request.'
  return 'The request could not be confirmed. Check your connection and retry the identical saved request.'
}
