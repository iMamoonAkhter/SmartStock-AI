import { z } from 'zod'
import { apiClient } from './client'
import { useAuthStore } from '../store/useAuthStore'

const id = z.number().int().positive()
const count = z.number().int().nonnegative()
const finite = z.number().finite()
const metadata = z.record(z.string(), z.unknown())
const datasetType = z.enum(['favorita', 'store_history', 'reviewed_sales'])
export const runStatuses = ['QUEUED', 'VALIDATING', 'PREPROCESSING', 'TRAINING', 'EVALUATING', 'SAVING', 'COMPLETED', 'FAILED']
const quality = z.object({ row_count: count.nullable(), series_count: count.nullable(), start_date: z.string().nullable(), end_date: z.string().nullable() }).passthrough()
const dataset = z.object({ dataset_type: datasetType, fingerprint: z.string().nullable(), available: z.boolean(), eligibility: z.object({ status: z.string(), can_train: z.boolean(), reason: z.string(), warnings: z.array(z.string()) }).passthrough(), quality, provenance: z.object({ label: z.string() }).passthrough(), selection: metadata, error: z.string().nullable() }).passthrough()
const nullableTime = z.string().nullable()
const run = z.object({ id, store_id: id, dataset_type: datasetType, provenance_label: z.string(), created_by_user_id: id, status: z.enum(runStatuses), stage: z.string(), task_id: z.string().nullable(), configuration: metadata, dataset_fingerprint: z.string(), created_at: z.string(), started_at: nullableTime, heartbeat_at: nullableTime, completed_at: nullableTime, runtime_seconds: finite.nonnegative().nullable(), error_summary: z.string().nullable(), selected_candidate: z.string().nullable(), selection_reason: z.string().nullable(), counts: metadata, splits: metadata, model_version_id: id.nullable() }).passthrough()
const paginated = (item) => z.object({ items: z.array(item), page: id, page_size: id, total: count, total_pages: count })
const metric = z.object({ mae: finite, rmse: finite, wape: finite.nullable(), bias: finite, observations: count }).passthrough()
const model = z.object({ id, run_id: id, dataset_type: datasetType, provenance_label: z.string(), format: z.string(), artifact_reference: z.string(), artifact_checksum: z.string(), activation_state: z.string(), features: z.array(z.string()), hyperparameters: metadata, metrics: metadata, created_at: z.string() }).passthrough()
const config = (signal) => ({ signal, requiresAuth: true, timeout: 120_000 })
export const sourceLabels = { favorita: 'PUBLIC FAVORITA BENCHMARK', store_history: 'CURRENT STORE HISTORICAL SALES', reviewed_sales: 'QUALITY-REVIEWED OBSERVED SALES' }
export const candidateLabels = { last_observed: 'Last observed day', moving_average_7: 'Past seven days average', seasonal_naive_7: 'Seasonal naive', xgboost: 'XGBoost CPU' }
export function activeRun(status) { return !['COMPLETED', 'FAILED'].includes(status) }
export async function fetchMlDatasets(signal) { const { data } = await apiClient.get('/api/ml/datasets', config(signal)); return z.object({ items: z.array(dataset), horizon: id, presets: z.array(z.string()) }).parse(data) }
export async function fetchMlEligibility(dataset_type, signal) { const { data } = await apiClient.get('/api/ml/datasets/eligibility', { ...config(signal), params: { dataset_type } }); return dataset.parse(data) }
export async function createTrainingRun(payload, signal) {
  const { token, sessionVersion, store } = useAuthStore.getState()
  // Axios request interceptors may await before dispatch. Do not let a queued
  // intent acquire a later login's credentials after such an asynchronous gap.
  const guard = (body) => {
    const current = useAuthStore.getState()
    if (current.token !== token || current.sessionVersion !== sessionVersion || current.store?.id !== store?.id || current.role !== 'ADMIN') throw new Error('SESSION_CHANGED')
    return body
  }
  const { data } = await apiClient.post('/api/ml/training-runs', payload, { ...config(signal), transformRequest: [guard, ...apiClient.defaults.transformRequest] })
  return run.parse(data)
}
export async function fetchTrainingRuns(params, signal) { const { data } = await apiClient.get('/api/ml/training-runs', { ...config(signal), params }); return paginated(run).parse(data) }
export async function fetchTrainingRun(runId, signal) { const { data } = await apiClient.get(`/api/ml/training-runs/${runId}`, config(signal)); return run.parse(data) }
export async function fetchRunMetrics(runId, signal) {
  const { data } = await apiClient.get(`/api/ml/training-runs/${runId}/metrics`, config(signal))
  const perSeries = z.record(z.string(), z.record(z.string(), metric))
  return z.object({ run_id: id, dataset_type: datasetType, horizon: id, metrics: z.object({ validation: z.record(z.string(), metric), test: z.record(z.string(), metric), per_series: z.object({ validation: perSeries, test: perSeries }).optional() }), selection: z.object({ candidate: z.string(), reason: z.string(), validation_metric: z.string() }), splits: metadata, candidates: z.array(z.object({ name: z.string(), hyperparameters: metadata.optional(), params: metadata.optional() })), quality: metadata }).passthrough().parse(data)
}
export async function fetchRunEvaluation(runId, params, signal) {
  const { data } = await apiClient.get(`/api/ml/training-runs/${runId}/evaluation`, { ...config(signal), params })
  return paginated(z.object({ split: z.string(), origin: z.string(), date: z.string(), series_id: z.string(), actual: finite, predictions: z.record(z.string(), finite) })).parse(data)
}
export async function fetchMlModels(params, signal) { const { data } = await apiClient.get('/api/ml/models', { ...config(signal), params }); return paginated(model).parse(data) }
export async function fetchMlModel(modelId, signal) { const { data } = await apiClient.get(`/api/ml/models/${modelId}`, config(signal)); return model.parse(data) }
export function mlErrorMessage(error) {
  const status = error.response?.status
  if (status === 401 || error.message === 'SESSION_EXPIRED') return 'Your session has expired. Please sign in again.'
  if (status === 403) return 'Access denied. ML experiments require an administrator in the current store.'
  if (status === 404) return 'This ML record is unavailable in your current store.'
  if (status === 409) return 'The dataset changed or another training experiment is active. Refresh eligibility and run history before starting again.'
  if (status === 400 || status === 422) return 'The experiment was rejected. Review dataset eligibility and the supported seven-day development preset.'
  if (status === 503) return 'The training service is unavailable. Review run history before retrying the same experiment.'
  if (error instanceof z.ZodError) return 'The ML service returned an unexpected response. Review saved run history before retrying.'
  return 'The request could not be confirmed. Check your connection and review saved run history before retrying the same experiment.'
}
