import { describe, expect, it } from 'vitest'
import { assessmentSchema, validReviewedRange } from './validation'

const selection = { date_from: '2026-01-01', date_to: '2026-05-20', source_ids: [1], products: [{ product_id: 5, sku: '000123', unit: 'kg', identity_evidence_reference: 'Actual historical unit/identity export reference' }], reason: 'Explicit source assessment' }
describe('finite reviewed-history selection', () => {
  it.each([['2026-01-01', '2026-01-01'], ['2026-01-01', '2026-05-20'], ['2026-01-01', '2027-01-01']])('supports complete multiwindow range %s through %s without a 31-day truncation', (from, to) => { expect(validReviewedRange(from, to)).toBe(true) })
  it.each([['2026-01-01', '2027-01-02'], ['2026-02-30', '2026-03-01'], ['2026-01-02', '2026-01-01'], ['', '2026-01-01'], ['2028-01-01', '2029-01-01']])('refuses invalid or oversized literal date range %s through %s', (from, to) => { expect(validReviewedRange(from, to)).toBe(false) })
  it('preserves a leading-zero SKU and exact unit string in explicit product evidence', () => { expect(assessmentSchema.parse(selection).products[0]).toEqual(selection.products[0]) })
  it('requires a historical unit/identity reference instead of current catalog inference', () => { expect(assessmentSchema.safeParse({ ...selection, products: [{ ...selection.products[0], identity_evidence_reference: '' }] }).success).toBe(false) })
  it.each([{ source_ids: [] }, { products: [] }, { source_ids: [1, 1] }, { products: [selection.products[0], selection.products[0]] }])('requires an explicit unique source/product scope %j', (change) => { expect(assessmentSchema.safeParse({ ...selection, ...change }).success).toBe(false) })
  it('refuses more than twenty product identities or source policies', () => { expect(assessmentSchema.safeParse({ ...selection, source_ids: Array.from({ length: 21 }, (_, index) => index + 1) }).success).toBe(false); expect(assessmentSchema.safeParse({ ...selection, products: Array.from({ length: 21 }, (_, index) => ({ ...selection.products[0], product_id: index + 1 })) }).success).toBe(false) })
})
