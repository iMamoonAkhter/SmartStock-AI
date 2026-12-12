import { z } from 'zod'
import { apiClient } from './client'

const base = z.object({ id: z.number().int(), store_id: z.number().int(), name: z.string(), is_active: z.boolean(), created_at: z.string(), updated_at: z.string() })
const nullableText = z.string().nullable()
const decimal = z.string().regex(/^\d+\.\d+$/)
const schemas = {
  categories: base.extend({ description: nullableText }),
  suppliers: base.extend({ phone: nullableText, email: nullableText, address: nullableText }),
  products: base.extend({ category_id: z.number().int(), category_name: z.string(), sku: z.string(), barcode: nullableText, description: nullableText, purchase_price: decimal, selling_price: decimal, minimum_stock: decimal, unit: z.string() }),
}
const pageSchema = (kind) => z.object({ items: z.array(schemas[kind]), page: z.number().int().positive(), page_size: z.number().int().positive(), total: z.number().int().nonnegative(), total_pages: z.number().int().nonnegative() })

export async function fetchCatalog(kind, params, signal) {
  const { data } = await apiClient.get(`/api/${kind}`, { params, signal, requiresAuth: true })
  return pageSchema(kind).parse(data)
}
export async function fetchCatalogDetail(kind, id, signal) {
  const { data } = await apiClient.get(`/api/${kind}/${id}`, { signal, requiresAuth: true })
  return schemas[kind].parse(data)
}
export async function saveCatalog(kind, values, id, signal) {
  const config = { signal, requiresAuth: true }
  const { data } = id ? await apiClient.patch(`/api/${kind}/${id}`, values, config) : await apiClient.post(`/api/${kind}`, values, config)
  return schemas[kind].parse(data)
}
export async function deactivateCatalog(kind, id, signal) {
  const { data } = await apiClient.delete(`/api/${kind}/${id}`, { signal, requiresAuth: true })
  return schemas[kind].parse(data)
}
export async function fetchCategoryOptions(signal) {
  const items = []
  let page = 1
  let totalPages
  do {
    // Admin filters include inactive categories; forms select active ones only.
    const result = await fetchCatalog('categories', { page, page_size: 100, sort_by: 'name', sort_order: 'asc' }, signal)
    items.push(...result.items)
    totalPages = result.total_pages
    page += 1
  } while (page <= totalPages)
  return items
}
export async function fetchDashboardSummary(signal) {
  const { data } = await apiClient.get('/api/dashboard/summary', { signal, requiresAuth: true })
  return z.object({ active_products: z.number().int().nonnegative(), active_categories: z.number().int().nonnegative(), active_suppliers: z.number().int().nonnegative() }).parse(data)
}

// Only known public conflict messages may be reflected in the interface.
const conflicts = [
  [/sku/i, 'This SKU is already used in your store. Choose a different SKU.'],
  [/barcode/i, 'This barcode is already used in your store. Check the barcode.'],
  [/category/i, 'A category with this name already exists in your store.'],
  [/supplier/i, 'A supplier with this name, email, and phone already exists in your store.'],
]
export function catalogErrorMessage(error) {
  const status = error.response?.status
  if (status === 401 || error.message === 'SESSION_EXPIRED') return 'Your session has expired. Please sign in again.'
  if (status === 403) return 'Access denied. Your current store role cannot perform this action.'
  if (status === 404) return 'This record is no longer available in your store. Refresh the list and try again.'
  if (status === 409) {
    const detail = error.response?.data?.detail
    const match = typeof detail === 'string' && conflicts.find(([pattern]) => pattern.test(detail))
    return match ? match[1] : 'This record conflicts with an existing record in your store. Check its unique fields.'
  }
  if (status === 422) return 'Some values are invalid or the selected category is unavailable. Check the form and try again.'
  if (status >= 500) return 'The service is temporarily unavailable. Please try again shortly.'
  if (error instanceof z.ZodError) return 'The service returned an unexpected response. Please try again.'
  if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') return 'The request timed out. Please try again.'
  return 'Unable to reach the service. Check your connection and try again.'
}
