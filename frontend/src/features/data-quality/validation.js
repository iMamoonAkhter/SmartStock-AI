import { z } from 'zod'

export const reviewReason = z.string().trim().min(3, 'Explain the evidence or decision in at least 3 characters.').max(1000)
export const sourceFormSchema = z.object({
  source_system: z.string().trim().min(1).max(64).regex(/^[A-Za-z0-9][A-Za-z0-9_.:-]*$/, 'Use the exact stable source identifier: letters, digits, underscore, dot, colon or hyphen.'), source_kind: z.enum(['POS_LIVE', 'IMPORTED_HISTORY']),
  label: z.string().trim().min(1, 'Name this source.').max(150), classification: z.enum(['TEST', 'UNVERIFIED', 'VERIFIED_REAL']),
  enabled: z.boolean(), required_daily: z.boolean(), scope: z.string().trim().min(3, 'Describe the register or export scope.').max(200),
  invoice_namespace: z.enum(['UNMAPPED', 'SMARTSTOCK_RECEIPT']), verification_reference: z.string().trim().max(500), reason: reviewReason,
}).superRefine((value, context) => {
  if ((value.classification === 'VERIFIED_REAL' || value.invoice_namespace === 'SMARTSTOCK_RECEIPT') && value.verification_reference.length < 3) context.addIssue({ code: 'custom', path: ['verification_reference'], message: 'A reviewed reference is required for this policy.' })
  if (value.invoice_namespace === 'SMARTSTOCK_RECEIPT' && value.source_kind !== 'IMPORTED_HISTORY') context.addIssue({ code: 'custom', path: ['invoice_namespace'], message: 'Receipt mappings apply only to imported history.' })
})
export function localStoreDate(timezone, now = new Date()) {
  const parts = new Intl.DateTimeFormat('en-CA', { timeZone: timezone || 'Asia/Karachi', year: 'numeric', month: '2-digit', day: '2-digit' }).formatToParts(now)
  const part = (type) => parts.find((value) => value.type === type).value
  return `${part('year')}-${part('month')}-${part('day')}`
}
export function shiftDate(date, days) { const [year, month, day] = date.split('-').map(Number); return new Date(Date.UTC(year, month - 1, day + days)).toISOString().slice(0, 10) }
export function validDateRange(from, through) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(from) || !/^\d{4}-\d{2}-\d{2}$/.test(through)) return false
  const start = Date.parse(`${from}T00:00:00Z`), end = Date.parse(`${through}T00:00:00Z`)
  return Number.isFinite(start) && Number.isFinite(end) && new Date(start).toISOString().slice(0, 10) === from && new Date(end).toISOString().slice(0, 10) === through && end >= start && (end - start) / 86_400_000 < 31
}
export function completeEvidenceError({ date, today, store_open, all_required_sources_accounted, scope_attestation, closure_reference, known_interruptions, expected_sources, sources }) {
  if (date >= today) return 'Current and future business days cannot be verified complete.'
  if (known_interruptions) return 'Known interruptions require incomplete evidence review.'
  if (!all_required_sources_accounted || scope_attestation.trim().length < 3) return 'Explicit scope attestation and all-required-sources confirmation are required.'
  if (!store_open && closure_reference.trim().length < 3) return 'A closed day needs closure evidence and remains distinct from an open zero-sales day.'
  if (!expected_sources.length || expected_sources.some((item) => !item.verified || item.missing || item.close_reference.trim().length < 3 || item.covered_from > date || item.covered_to < date)) return 'Every expected source needs verified close/export evidence covering this day.'
  if (sources.some((source) => source.enabled && source.required_daily && !expected_sources.some((item) => item.source_id === source.id))) return 'Account for every enabled required source in the declared scope.'
  return null
}
export function previewBlockerLabel(code) {
  const labels = { SELECTED_SOURCE_UNVERIFIED_OR_TEST: 'Selected sources include TEST, UNVERIFIED or disabled policies; genuine retail training eligibility is not established.', UNRESOLVED_OVERLAPS: 'Unresolved overlap candidates block a trustworthy combined observation.', CONTRADICTORY_OVERLAP_DECISIONS: 'Overlap decisions conflict. Review the explicit line-pair audit before using these observations.', NO_PRODUCTS: 'No product identities are available in the selected store scope.' }
  if (labels[code]) return `${labels[code]} (${code})`
  if (code.startsWith('COVERAGE_')) return `Daily source coverage requires review: ${code.slice(9).replace(':', ' on ')}.`
  if (code.startsWith('CLOSED_DAY:')) return `Closed day ${code.slice(11)} is not an open zero-demand observation.`
  if (code.startsWith('HISTORICAL_PRODUCT_SCOPE_UNKNOWN')) return `Historical product offering is not explicitly evidenced (${code}). Current catalog membership cannot create a zero-sales observation.`
  if (code.startsWith('EXCLUDED_OBSERVATIONS_NOT_ZERO:')) return `All source facts were excluded for ${code.slice(31)}. Exclusion cannot prove a true zero.`
  return code
}
