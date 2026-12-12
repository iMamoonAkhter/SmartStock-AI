import { z } from 'zod'

const date = z.string().regex(/^\d{4}-\d{2}-\d{2}$/)
export function validReviewedRange(from, through) {
  if (!date.safeParse(from).success || !date.safeParse(through).success) return false
  const start = Date.parse(`${from}T00:00:00Z`), end = Date.parse(`${through}T00:00:00Z`)
  return Number.isFinite(start) && Number.isFinite(end) && new Date(start).toISOString().slice(0, 10) === from && new Date(end).toISOString().slice(0, 10) === through && end >= start && (end - start) / 86_400_000 < 366
}
export const assessmentSchema = z.object({
  date_from: date, date_to: date, reason: z.string().trim().min(3).max(1000),
  source_ids: z.array(z.number().int().positive()).min(1).max(20),
  products: z.array(z.object({ product_id: z.number().int().positive(), sku: z.string().min(1).max(100), unit: z.string().min(1).max(32), identity_evidence_reference: z.string().trim().min(3, 'Reference historical SKU and unit identity evidence.').max(500) })).min(1).max(20),
}).superRefine((value, context) => {
  if (!validReviewedRange(value.date_from, value.date_to)) context.addIssue({ code: 'custom', path: ['date_to'], message: 'Select an ordered range of at most 366 literal local days.' })
  if (new Set(value.source_ids).size !== value.source_ids.length || new Set(value.products.map((item) => item.product_id)).size !== value.products.length) context.addIssue({ code: 'custom', path: ['products'], message: 'Select each source and product once.' })
})
