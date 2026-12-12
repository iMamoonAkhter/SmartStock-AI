import { describe, expect, it } from 'vitest'
import { completeEvidenceError, localStoreDate, shiftDate, sourceFormSchema, validDateRange } from './validation'

const source = { id: 1, enabled: true, required_daily: true }
const evidence = { source_id: 1, verified: true, missing: false, close_reference: 'Synthetic close evidence C1', covered_from: '2026-11-01', covered_to: '2026-11-01' }
const complete = { date: '2026-11-01', today: '2026-11-08', store_open: true, all_required_sources_accounted: true, scope_attestation: 'All declared fixture registers', closure_reference: '', known_interruptions: false, expected_sources: [evidence], sources: [source] }
const policy = { source_system: 'TEST_EXPORT', source_kind: 'IMPORTED_HISTORY', label: 'Synthetic test', classification: 'TEST', enabled: true, required_daily: true, scope: 'Synthetic register A', invoice_namespace: 'UNMAPPED', verification_reference: '', reason: 'Explicit synthetic provenance' }

describe('store-local calendar boundaries and bounded ranges', () => {
  it('uses the store timezone across UTC midnight rather than a UTC-derived business date', () => { expect(localStoreDate('Asia/Karachi', new Date('2026-11-07T20:01:00Z'))).toBe('2026-11-08'); expect(localStoreDate('America/New_York', new Date('2026-11-08T01:00:00Z'))).toBe('2026-11-07') })
  it('shifts literal local calendar dates across month boundaries', () => { expect(shiftDate('2026-11-01', -1)).toBe('2026-10-31'); expect(shiftDate('2028-03-01', -1)).toBe('2028-02-29') })
  it.each([['2026-11-01', '2026-11-01'], ['2026-11-01', '2026-12-01']])('accepts bounded range %s to %s', (from, through) => { expect(validDateRange(from, through)).toBe(true) })
  it.each([['2026-11-01', '2026-12-02'], ['2026-11-02', '2026-11-01'], ['2026-02-30', '2026-03-01'], ['', '2026-11-01'], ['2026-1-01', '2026-11-01']])('rejects invalid or oversized range %s to %s', (from, through) => { expect(validDateRange(from, through)).toBe(false) })
})
describe('complete daily evidence refuses inferred zeros', () => {
  it('accepts explicitly complete prior open-day source evidence', () => { expect(completeEvidenceError(complete)).toBeNull() })
  it.each(['2026-11-08', '2026-11-09'])('refuses current or future complete day %s', (date) => { expect(completeEvidenceError({ ...complete, date })).toMatch(/Current and future/) })
  it.each([{ expected_sources: [] }, { expected_sources: [{ ...evidence, verified: false }] }, { expected_sources: [{ ...evidence, missing: true }] }, { expected_sources: [{ ...evidence, close_reference: '' }] }, { expected_sources: [{ ...evidence, covered_to: '2026-10-31' }] }])('requires verified source-close evidence %j', (change) => { expect(completeEvidenceError({ ...complete, ...change })).toMatch(/Every expected source/) })
  it('requires every configured required source in the declared scope', () => { expect(completeEvidenceError({ ...complete, sources: [source, { ...source, id: 2 }] })).toMatch(/every enabled required source/) })
  it('does not accept missing all-source attestation', () => { expect(completeEvidenceError({ ...complete, all_required_sources_accounted: false })).toMatch(/attestation/) })
  it('keeps closure distinct and requires a closure reference', () => { expect(completeEvidenceError({ ...complete, store_open: false })).toMatch(/closed day needs closure evidence/); expect(completeEvidenceError({ ...complete, store_open: false, closure_reference: 'Fixture shop closed notice' })).toBeNull() })
  it('does not erase confidence interruptions', () => { expect(completeEvidenceError({ ...complete, known_interruptions: true })).toMatch(/interruptions/) })
})
describe('explicit source policy validation', () => {
  it('keeps a named test source explicitly TEST', () => { expect(sourceFormSchema.parse(policy).classification).toBe('TEST') })
  it('requires an evidence reference before genuine source classification', () => { expect(sourceFormSchema.safeParse({ ...policy, classification: 'VERIFIED_REAL' }).success).toBe(false) })
  it('requires explicit provenance for cross-system receipt mapping', () => { expect(sourceFormSchema.safeParse({ ...policy, invoice_namespace: 'SMARTSTOCK_RECEIPT' }).success).toBe(false); expect(sourceFormSchema.safeParse({ ...policy, invoice_namespace: 'SMARTSTOCK_RECEIPT', verification_reference: 'Reviewed fixture receipt mapping' }).success).toBe(true) })
  it('does not map a POS source through an external-import receipt namespace', () => { expect(sourceFormSchema.safeParse({ ...policy, source_kind: 'POS_LIVE', invoice_namespace: 'SMARTSTOCK_RECEIPT', verification_reference: 'Mapping evidence' }).success).toBe(false) })
})
