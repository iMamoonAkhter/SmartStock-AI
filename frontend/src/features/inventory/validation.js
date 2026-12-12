import { z } from 'zod'
import { scaled } from './decimal'

const optional = (max) => z.string().trim().max(max, `Use at most ${max} characters.`).transform((value) => value || null)
const selection = (label) => z.string().regex(/^[1-9]\d*$/, `Select ${label}.`).transform(Number)
const fixed = (digits, places, positive = false) => z.string().trim().regex(new RegExp(`^\\d{1,${digits}}(?:\\.\\d{1,${places}})?$`), `Enter ${positive ? 'a positive' : 'a nonnegative'} decimal with up to ${places} decimal places.`).refine((value) => !positive || (scaled(value, places) ?? 0n) > 0n, 'Quantity must be greater than zero.').transform((value) => { const [whole, fraction = ''] = value.split('.'); return `${whole.replace(/^0+(?=\d)/, '')}.${fraction.padEnd(places, '0')}` })
const date = z.string().refine((value) => {
  if (!value) return true
  if (!/^\d{4}-\d{2}-\d{2}$/.test(value) || value.startsWith('0000')) return false
  const parsed = new Date(`${value}T00:00:00Z`)
  return !Number.isNaN(parsed.getTime()) && parsed.toISOString().slice(0, 10) === value
}, 'Enter a valid expiry date.').transform((value) => value || null)
export const receiptLineSchema = z.object({ product_id: selection('a product'), quantity_received: fixed(11, 3, true), purchase_cost: fixed(10, 2), batch_number: optional(100), expiry_date: date })
export const receivingSchema = z.object({ supplier_id: selection('a supplier'), supplier_invoice_number: optional(128), items: z.array(receiptLineSchema).min(1, 'Add at least one product.').max(100, 'Use at most 100 receipt lines.') }).superRefine((data, context) => {
  const seen = new Set()
  data.items.forEach((item, index) => {
    const key = JSON.stringify([item.product_id, item.batch_number, item.expiry_date])
    if (seen.has(key)) context.addIssue({ code: 'custom', path: ['items', index, 'product_id'], message: 'This product and batch is already included. Combine its quantities or use a different batch.' })
    seen.add(key)
  })
})
export const adjustmentSchema = z.object({ product_id: selection('a product'), movement_type: z.enum(['ADJUSTMENT_IN', 'ADJUSTMENT_OUT', 'DAMAGE', 'EXPIRY_DISPOSAL']), quantity: fixed(11, 3, true), batch_id: z.string().refine((value) => !value || /^[1-9]\d*$/.test(value), 'Select a valid batch.'), batch_number: optional(100), expiry_date: date, reason: z.string().trim().refine((value) => [...value].every((char) => char.charCodeAt(0) >= 32 && char.charCodeAt(0) !== 127), 'Use one line for the reason; put additional lines in the reference note.').min(3, 'Explain the reason using at least 3 characters.').max(1000, 'Use at most 1000 characters.'), reference_note: optional(500), correction_of_movement_id: z.string().refine((value) => !value || /^[1-9]\d*$/.test(value), 'Enter a valid original movement ID.') }).transform(({ quantity, batch_id, correction_of_movement_id, ...data }) => ({ ...data, quantity_change: `${data.movement_type === 'ADJUSTMENT_IN' ? '' : '-'}${quantity}`, batch_id: data.movement_type === 'ADJUSTMENT_IN' ? null : batch_id ? Number(batch_id) : null, batch_number: data.movement_type === 'ADJUSTMENT_IN' ? data.batch_number : null, expiry_date: data.movement_type === 'ADJUSTMENT_IN' ? data.expiry_date : null, correction_of_movement_id: correction_of_movement_id ? Number(correction_of_movement_id) : null }))
export const blankReceiptLine = () => ({ product_id: '', quantity_received: '', purchase_cost: '', batch_number: '', expiry_date: '' })
