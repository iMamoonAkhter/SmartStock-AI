import { z } from 'zod'

const name = (max) => z.string().trim().min(1, 'Name is required.').max(max, `Use at most ${max} characters.`)
const optional = (max) => z.string().trim().max(max, `Use at most ${max} characters.`).transform((value) => value || null)
// Decimal values stay strings through validation, transport, and rendering.
const fixedDecimal = (integerDigits, places, label) => z.string().trim().min(1, `${label} is required.`)
  .regex(new RegExp(`^\\d{1,${integerDigits}}(?:\\.\\d{1,${places}})?$`), `Enter a nonnegative decimal with up to ${places} decimal places and ${integerDigits} integer digits.`)
  .transform((value) => { const [whole, fraction = ''] = value.split('.'); return `${whole.replace(/^0+(?=\d)/, '')}.${fraction.padEnd(places, '0')}` })

export const categorySchema = z.object({ name: name(150), description: optional(2000), is_active: z.boolean() })
export const supplierSchema = z.object({
  name: name(150),
  phone: z.string().trim().max(32, 'Use at most 32 characters.').refine((value) => !value || (/^\+?[\d()\s-]+$/.test(value) && value.replace(/\D/g, '').length >= 7 && value.replace(/\D/g, '').length <= 20), 'Enter a phone number with 7–20 digits; +, spaces, parentheses, and hyphens are allowed.').transform((value) => value || null),
  email: z.string().trim().max(254, 'Use at most 254 characters.').refine((value) => !value || z.email().safeParse(value).success, 'Enter a valid email address.').transform((value) => value.toLowerCase() || null),
  address: optional(2000), is_active: z.boolean(),
})
export const productSchema = z.object({
  name: name(200), sku: z.string().trim().min(1, 'SKU is required.').max(100, 'Use at most 100 characters.').transform((value) => value.toUpperCase()),
  barcode: optional(100), category_id: z.string().regex(/^[1-9]\d*$/, 'Select a category.').transform(Number),
  description: optional(2000), purchase_price: fixedDecimal(10, 2, 'Purchase price'), selling_price: fixedDecimal(10, 2, 'Selling price'),
  minimum_stock: fixedDecimal(11, 3, 'Minimum stock'), unit: z.string().trim().min(1, 'Unit is required.').max(32, 'Use at most 32 characters.'), is_active: z.boolean(),
})
export const catalogSchemas = { categories: categorySchema, products: productSchema, suppliers: supplierSchema }

export function formDefaults(kind, record) {
  const base = { name: '', is_active: true }
  const fields = kind === 'products' ? { sku: '', barcode: '', category_id: '', description: '', purchase_price: '', selling_price: '', minimum_stock: '0', unit: 'pcs' }
    : kind === 'categories' ? { description: '' } : { phone: '', email: '', address: '' }
  return Object.fromEntries(Object.entries({ ...base, ...fields }).map(([key, fallback]) => [key, record?.[key] == null ? fallback : key === 'category_id' ? String(record[key]) : record[key]]))
}
