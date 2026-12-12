import { z } from 'zod'
import { apiClient } from './client'
import { createTrainingRun } from './ml'
import { useAuthStore } from '../store/useAuthStore'

const id = z.number().int().positive()
const count = z.number().int().nonnegative()
const hash = z.string().regex(/^[a-f0-9]{64}$/)
const values = z.record(z.string(), z.unknown())
const decimal = z.string().regex(/^\d+(?:\.\d{1,3})?$/)
const blocker = z.object({ code: z.string(), message: z.string(), local_date: z.string().nullable().optional(), product_id: id.nullable().optional() }).passthrough()
const event = z.object({ id, actor_user_id: id, action: z.string(), version: count, reason: z.string(), evidence: values, snapshot: values, content_hash: hash, created_at: z.string() }).passthrough()
const source = z.object({ id, source_system: z.string(), source_kind: z.enum(['POS_LIVE', 'IMPORTED_HISTORY']), label: z.string(), classification: z.enum(['TEST', 'UNVERIFIED', 'VERIFIED_REAL']), enabled: z.boolean(), version: id }).passthrough()
const product = z.object({ product_id: id, sku: z.string(), name: z.string(), unit: z.string(), barcode: z.string().nullable(), is_active: z.boolean(), identity_evidence_reference: z.string() }).passthrough()
const dataset = z.object({
  id, store_id: id, dataset_type: z.literal('reviewed_sales'), provenance_label: z.string(),
  status: z.enum(['INELIGIBLE', 'AWAITING_APPROVAL', 'APPROVED']), effective_status: z.enum(['INELIGIBLE', 'AWAITING_APPROVAL', 'APPROVED', 'STALE']), version: id,
  manifest_hash: hash, data_fingerprint: hash, source_fingerprint: hash, catalog_fingerprint: hash,
  date_from: z.string(), date_to: z.string(), timezone: z.string(), created_at: z.string(), approved_at: z.string().nullable(), created_by_user_id: id,
  products: z.array(product), sources: z.array(source),
  counts: z.object({ days: count, products: count, cells: count, observed_cells: count, verified_zero_cells: count, included_facts: count, excluded_facts: count, raw_facts: count, blocks: count }).passthrough(),
  eligibility: z.object({ status: z.enum(['UNAVAILABLE', 'INSUFFICIENT_DATA', 'BASELINE_ONLY', 'XGBOOST_ELIGIBLE']), can_train: z.boolean(), reason: z.string(), minimum_history_days: count, thresholds: z.object({ baseline_days: count, xgboost_days: count }) }).passthrough(),
  evaluation_windows: z.object({ horizon: z.literal(7), validation_origins: z.array(z.string()), test_origin: z.string().nullable(), origins: z.array(z.object({ split: z.string(), origin: z.string(), train_from: z.string(), train_through: z.string(), forecast_from: z.string(), forecast_through: z.string() }).passthrough()), feature_names: z.array(z.string()).length(20), preferred_history_days: count }).passthrough(),
  blockers: z.array(blocker), blockers_total: count, blockers_truncated: z.boolean(), warnings: z.array(z.string()),
  stale: z.boolean(), stale_reasons: z.array(z.string()), can_approve: z.boolean(), can_train: z.boolean(),
  approval: z.object({ id, version: id, actor_user_id: id, reason: z.string(), evidence_reference: z.string(), created_at: z.string() }).passthrough().nullable(),
  release_support: z.object({ supported: z.literal(false), code: z.literal('REVIEWED_RELEASE_UNSUPPORTED'), reason: z.string() }),
  events: z.array(event), events_total: count, events_path: z.string(),
  blocks: z.array(z.object({ position: id, date_from: z.string(), date_to: z.string(), block_hash: hash, raw_fact_count: count, cells: count }).passthrough()),
}).passthrough()
const cell = z.object({ local_date: z.string(), product_id: id, sku: z.string(), unit: z.string(), quantity: decimal.nullable(), observed_kind: z.enum(['OBSERVED_SALES', 'VERIFIED_ZERO', 'UNKNOWN', 'CLOSED']), coverage_status: z.string(), coverage_id: id.nullable(), coverage_version: count, source_fingerprint: hash, source_lineage: z.array(z.object({ kind: z.enum(['IMPORT', 'POS']), id, source_system: z.string(), included: z.boolean(), exclusion_reasons: z.array(z.unknown()) }).passthrough()), pos_return_quantity: decimal, blockers: z.array(blocker), warnings: z.array(z.string()) }).passthrough()
const page = (item) => z.object({ items: z.array(item), page: id, page_size: id, total: count }).passthrough().transform((data) => ({ ...data, total_pages: Math.ceil(data.total / data.page_size) }))
const config = (signal) => ({ requiresAuth: true, signal, timeout: 120_000 })
const base = '/api/ml/reviewed-datasets'

export async function fetchReviewedDatasets(params, signal) { const { data } = await apiClient.get(base, { ...config(signal), params }); return page(dataset).parse(data) }
export async function fetchReviewedDataset(datasetId, signal) { const { data } = await apiClient.get(`${base}/${datasetId}`, config(signal)); return dataset.parse(data) }
export async function fetchReviewedLineage(datasetId, params, signal) { const { data } = await apiClient.get(`${base}/${datasetId}/lineage`, { ...config(signal), params }); return page(cell).parse(data) }
export async function fetchReviewedAudit(datasetId, params, signal) { const { data } = await apiClient.get(`${base}/${datasetId}/events`, { ...config(signal), params }); return page(event).parse(data) }
export async function writeReviewedOperation(operation, datasetId, payload, signal) {
  if (operation === 'train') {
    const result = await createTrainingRun(payload, signal)
    if (result.dataset_type !== 'reviewed_sales' || result.dataset_fingerprint !== payload.data_fingerprint) throw new Error('UNEXPECTED_REVIEWED_TRAINING_RESPONSE')
    return result
  }
  if (!['assess', 'approve'].includes(operation)) throw new Error('INVALID_REVIEWED_OPERATION')
  const auth = useAuthStore.getState()
  const guard = (body) => {
    const current = useAuthStore.getState()
    if (!auth.token || current.token !== auth.token || current.sessionVersion !== auth.sessionVersion || current.store?.id !== auth.store?.id || current.role !== 'ADMIN') throw new Error('SESSION_CHANGED')
    return body
  }
  const { data } = await apiClient.post(operation === 'assess' ? `${base}/assess` : `${base}/${datasetId}/approve`, payload, { ...config(signal), transformRequest: [guard, ...apiClient.defaults.transformRequest] })
  return dataset.parse(data)
}
export function definitiveReviewedRejection(error) { return [400, 403, 404, 409, 413, 422].includes(error.response?.status) }
export function reviewedDatasetError(error) {
  const status = error.response?.status
  if (status === 401 || error.message === 'SESSION_EXPIRED') return 'Your session expired. Sign in again before reviewing current-store training evidence.'
  if (status === 403) return 'Access denied. Reviewed datasets require current-store ADMIN permission.'
  if (status === 404) return 'This reviewed dataset or source is unavailable in your current store.'
  const codes = {
    ANALYSIS_LIMIT: 'The selected history exceeds a bounded window, catalog, fact or manifest limit. Narrow the explicit scope; no source rows were silently truncated.',
    DATASET_STALE: 'Source facts, coverage or policies changed. Assess and explicitly approve a new immutable dataset; the previous snapshot remains preserved.',
    DATASET_NOT_APPROVED: 'This exact dataset needs current ADMIN approval before an evaluation can be requested.',
    DATASET_INELIGIBLE: 'This dataset has unresolved source, coverage or history blockers. TEST/UNVERIFIED observations cannot enter real training.',
    PRODUCT_IDENTITY_CHANGED: 'A product SKU or unit identity changed. Review current identities and historical evidence in a fresh assessment.',
    HISTORICAL_IDENTITY_MISMATCH: 'Native SKU/unit evidence conflicts with the declared historical identity. Units cannot be combined or guessed.',
    MANIFEST_CORRUPT: 'The stored manifest or lineage failed integrity verification. Training is refused; preserve the audit and inspect the recorded evidence.',
    MANIFEST_CONFLICT: 'This request does not match the approved immutable dataset identity and hash.',
    APPROVAL_ACKNOWLEDGEMENT_REQUIRED: 'Approval requires explicit source-quality and historical SKU/unit identity acknowledgements.',
  }
  if (codes[error.response?.data?.code]) return codes[error.response.data.code]
  if (status === 409) return 'The dataset evidence, approval version or operation key conflicts with current state. Refresh the saved manifest and audit before explicitly reviewing again.'
  if (status === 400 || status === 422) return 'The selection or evidence was rejected. Check date bounds, exact SKU/unit identity references, source policies and the seven-day evaluation preset.'
  if (status === 413) return 'This assessment exceeds a bounded window or fact limit. Narrow the selected range or product scope; observations cannot be silently truncated.'
  if (error instanceof z.ZodError) return 'The service returned an unexpected result. Inspect the saved dataset or run history before retrying this identical operation.'
  return 'The result could not be confirmed. Keep this exact saved key and payload; inspect saved history or retry only this identical operation.'
}
