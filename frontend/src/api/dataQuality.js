import { z } from 'zod'
import { apiClient } from './client'

const id = z.number().int().positive()
const count = z.number().int().nonnegative()
const decimal = z.string().regex(/^\d+(?:\.\d+)?$/)
const fingerprint = z.string().min(1)
const event = z.object({ id, actor_user_id: id, action: z.string(), version: count, reason: z.string(), evidence: z.record(z.string(), z.unknown()), snapshot: z.record(z.string(), z.unknown()), content_hash: z.string(), created_at: z.string() }).passthrough()
const source = z.object({ id, source_system: z.string(), source_kind: z.enum(['POS_LIVE', 'IMPORTED_HISTORY']), label: z.string(), classification: z.enum(['TEST', 'UNVERIFIED', 'VERIFIED_REAL']), enabled: z.boolean(), required_daily: z.boolean(), scope: z.string(), invoice_namespace: z.enum(['UNMAPPED', 'SMARTSTOCK_RECEIPT']), verification_reference: z.string(), version: count, events: z.array(event) }).passthrough()
const day = z.object({ local_date: z.string(), status: z.string(), effective_status: z.string(), version: count, source_fingerprint: fingerprint, reviewed_fingerprint: z.string().nullable(), policy_fingerprint: fingerprint, evidence: z.record(z.string(), z.unknown()).nullable(), events: z.array(event), observed: z.object({ imported_units: decimal, pos_units: decimal, return_units: decimal }), unresolved_overlaps: count, warnings: z.array(z.string()) }).passthrough()
const overlap = z.object({ case_id: z.string(), persisted: z.boolean(), local_date: z.string(), product_id: id, sku: z.string(), category: z.enum(['POSSIBLE_MATCH', 'EXPLICIT_RECEIPT_MAPPING']), version: count, status: z.enum(['OPEN', 'RESOLVED']), imported: z.object({ id, source_system: z.string(), invoice_number: z.string(), line_number: z.union([z.string(), z.number()]), quantity: decimal, unit_price: decimal }).passthrough(), pos: z.object({ sale_id: id, item_id: id, receipt_number: z.string(), position: id, quantity: decimal, unit_price: decimal }).passthrough(), resolution: z.unknown(), events: z.array(event) }).passthrough()
const page = (item) => z.object({ items: z.array(item), page: id, page_size: id, total: count }).passthrough().transform((value) => ({ ...value, total_pages: Math.ceil(value.total / value.page_size) }))
const preview = z.object({ id, created_at: z.string(), status: z.enum(['INELIGIBLE', 'REQUIRES_REVIEW', 'ELIGIBLE_PREVIEW_ONLY']), training_connected: z.literal(false), source_fingerprint: fingerprint, policy_fingerprint: fingerprint, checksum: z.string(), source_ids: z.array(id), rows: z.array(z.object({ local_date: z.string(), store_id: id, product_id: id, sku: z.string(), quantity: decimal.nullable(), observed_kind: z.enum(['OBSERVED_SALES', 'VERIFIED_ZERO', 'UNKNOWN', 'CLOSED']), source_lineage: z.unknown(), coverage_status: z.string(), pos_return_quantity: decimal, stock_context: z.object({ status: z.enum(['UNKNOWN', 'PARTIAL']), warnings: z.array(z.string()) }).passthrough(), warnings: z.array(z.string()) }).passthrough()), warnings: z.array(z.string()), blockers: z.array(z.string()), stale: z.boolean().optional(), current_fingerprint: z.string().optional() }).passthrough()
const config = (signal) => ({ requiresAuth: true, signal, timeout: 60_000 })
const schemas = {
  sources: page(source).pipe(z.object({ items: z.array(source), page: id, page_size: id, total: count, total_pages: count, discovered: z.array(z.object({ source_system: z.string(), source_kind: z.enum(['POS_LIVE', 'IMPORTED_HISTORY']), classification: z.enum(['TEST', 'UNVERIFIED']), registered: z.boolean() })).default([]) }).passthrough()), days: page(day), overlaps: page(overlap),
  summary: z.object({ counts: z.object({ registered_sources: count, unverified_sources: count, open_overlaps: count, verified_days: count, stale_days: count }), warnings: z.array(z.string()), date_from: z.string(), date_to: z.string() }).passthrough(),
  reconciliation: z.object({ date_from: z.string(), date_to: z.string(), source_fingerprint: fingerprint, policy_fingerprint: fingerprint, imported: z.object({ gross_units: decimal, line_count: count }), pos: z.object({ gross_units: decimal, line_count: count, return_units: decimal, refund_amount: decimal }), overlaps: z.object({ total: count, unresolved: count }), days: z.array(day), warnings: z.array(z.string()) }).passthrough(),
}
export async function fetchDataQuality(resource, params, signal) {
  const { data } = await apiClient.get(`/api/data-quality/${resource}`, { ...config(signal), params })
  if (resource.endsWith('/events')) return page(event).parse(data)
  if (resource === 'sources') return schemas.sources.parse(data)
  if (resource.startsWith('days/')) return day.extend({ products: z.array(z.object({ id, sku: z.string(), name: z.string(), is_active: z.boolean() })).default([]) }).parse(data)
  if (resource.startsWith('overlaps/')) return overlap.extend({ source_fingerprint: fingerprint }).parse(data)
  if (resource.startsWith('training-preview/')) return preview.parse(data)
  return schemas[resource].parse(data)
}
export async function writeDataQuality(path, payload, signal) {
  const method = /^sources\/\d+$/.test(path) ? 'patch' : 'post'
  const { data } = await apiClient[method](`/api/data-quality/${path}`, payload, config(signal))
  if (path === 'sources' || path.startsWith('sources/')) return source.parse(data)
  if (/^days\/[^/]+\/(review|reopen)$/.test(path)) return day.parse(data)
  if (/^overlaps\/[^/]+\/resolve$/.test(path)) return overlap.parse(data)
  if (path === 'training-preview') return preview.parse(data)
  return z.object({}).passthrough().parse(data)
}
export function definitiveDataQualityRejection(error) { return [400, 403, 404, 409, 413, 422].includes(error.response?.status) }
export function dataQualityErrorMessage(error) {
  const status = error.response?.status
  if (status === 401 || error.message === 'SESSION_EXPIRED') return 'Your session expired. Sign in again before reviewing current-store evidence.'
  if (status === 403) return 'Access denied. Data quality review requires current-store ADMIN permission.'
  if (status === 404) return 'This record is unavailable in your current store.'
  const evidenceErrors = {
    ANALYSIS_LIMIT: 'This analysis exceeds its bounded scan, source or preview limit. Select a smaller date range or source scope.',
    TEST_SOURCE: 'A TEST, DEMO or benchmark source cannot be promoted to genuine retail history.',
    SOURCE_UNVERIFIED: 'Complete coverage requires enabled, verified source identities and matching reviewed register scope.',
    COVERAGE_INCOMPLETE: 'Complete coverage requires every expected source to have verified full-day close/export evidence, with no missing source or interruption.',
    CLOSURE_EVIDENCE_REQUIRED: 'A closed day requires a concrete closure evidence reference; closure is separate from an open zero-sales day.',
    SOURCE_UNREGISTERED: 'Register and explicitly review every observed source before attesting complete all-source coverage.',
    UNRESOLVED_OVERLAP: 'Resolve potential overlapping source facts before attesting complete daily coverage.',
    DAY_NOT_CLOSED: 'Current partial and future store-local days cannot be verified complete.',
    CLOSED_DAY_CONFLICT: 'This closed-day claim conflicts with recorded sales. Review the original source facts.',
  }
  if (evidenceErrors[error.response?.data?.code]) return evidenceErrors[error.response.data.code]
  if (status === 409) return 'The source fingerprint, review version or operation key conflicts with current evidence. Refresh and explicitly review again; the earlier audit remains unchanged.'
  if (status === 422 || status === 400) return 'The evidence or date range was rejected. Check required references, source selections and the 31-day limit. Complete days need verified source coverage.'
  if (status === 413) return 'This analysis exceeds the bounded scan or preview limit. Select a smaller date range or source scope.'
  if (error instanceof z.ZodError) return 'The service returned an unexpected response. Check the saved audit before retrying this identical request.'
  return 'The result could not be confirmed. Check connectivity and retry the identical saved request; do not create a second review intent.'
}
