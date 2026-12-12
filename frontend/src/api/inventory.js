import { z } from 'zod'
import { apiClient } from './client'

const decimal = z.string().regex(/^-?\d+(?:\.\d+)?$/)
const id = z.number().int().positive()
export const stockSchema = z.object({ product_id: id, product_name: z.string(), sku: z.string(), category_id: id, category_name: z.string(), unit: z.string(), is_active: z.boolean(), minimum_stock: decimal, on_hand_stock: decimal, expired_stock: decimal, sellable_stock: decimal, batch_count: z.number().int().nonnegative(), inventory_initialized: z.boolean(), status: z.enum(['NOT_INITIALIZED', 'OUT_OF_STOCK', 'LOW_STOCK', 'IN_STOCK']), is_low_stock: z.boolean(), is_out_of_stock: z.boolean() })
export const batchSchema = z.object({ id, store_id: id, product_id: id, product_name: z.string(), sku: z.string(), supplier_id: id.nullable(), supplier_name: z.string().nullable(), batch_number: z.string().nullable(), received_quantity: decimal, remaining_quantity: decimal, expiry_date: z.string().nullable(), days_remaining: z.number().int().nullable(), expiry_status: z.enum(['EXPIRED', 'EXPIRING_3_DAYS', 'EXPIRING_7_DAYS', 'EXPIRING_30_DAYS', 'FRESH', 'NO_EXPIRY']), created_at: z.string() })
export const movementSchema = z.object({ id, store_id: id, product_id: id, product_name: z.string(), sku: z.string(), batch_id: id.nullable(), batch_number: z.string().nullable(), movement_type: z.string(), quantity_change: decimal, reference_type: z.string().nullable(), reference_id: z.string().nullable(), created_by_user_id: id.nullable(), created_by_name: z.string().nullable(), created_at: z.string(), reason: z.string().nullable(), reference_note: z.string().nullable() })
export const receiptSchema = z.object({ id, store_id: id, supplier_id: id, supplier_name: z.string(), supplier_invoice_number: z.string().nullable(), idempotency_key: z.string(), received_at: z.string(), created_at: z.string(), created_by_user_id: id, created_by_name: z.string(), total_cost: decimal, items: z.array(z.object({ id, product_id: id, product_name: z.string(), sku: z.string(), batch_id: id, batch_number: z.string().nullable(), expiry_date: z.string().nullable(), quantity_received: decimal, purchase_cost: decimal, line_total: decimal, movement_id: id })) })
const summarySchema = z.object({ on_hand_units: decimal, sellable_units: decimal, expired_units: decimal, low_stock_products: z.number().int().nonnegative(), out_of_stock_products: z.number().int().nonnegative(), expiring_batches: z.number().int().nonnegative(), expired_batches: z.number().int().nonnegative(), recently_received_units: decimal, store_date: z.string(), timezone: z.string() })
const pageSchema = (item) => z.object({ items: z.array(item), page: z.number().int().positive(), page_size: z.number().int().positive(), total: z.number().int().nonnegative(), total_pages: z.number().int().nonnegative() })

export async function fetchInventory(kind, params = {}, signal) {
  const { data } = await apiClient.get(`/api/inventory/${kind}`, { params, signal, requiresAuth: true })
  const item = kind === 'stock' ? stockSchema : kind === 'movements' ? movementSchema : kind === 'receipts' ? receiptSchema : kind === 'alerts' && ['low_stock', 'out_of_stock'].includes(params.kind || 'low_stock') ? stockSchema : batchSchema
  return pageSchema(item).parse(data)
}
export async function fetchInventorySummary(signal) {
  const { data } = await apiClient.get('/api/inventory/summary', { signal, requiresAuth: true })
  return summarySchema.parse(data)
}
export async function fetchProductStock(productId, signal) {
  const { data } = await apiClient.get(`/api/inventory/products/${productId}/stock`, { signal, requiresAuth: true })
  return stockSchema.parse(data)
}
export async function fetchProductBatches(productId, params, signal) {
  const { data } = await apiClient.get(`/api/inventory/products/${productId}/batches`, { params, signal, requiresAuth: true })
  return pageSchema(batchSchema).parse(data)
}
export async function submitInventory(kind, payload, signal) {
  const { data } = await apiClient.post(`/api/inventory/${kind}`, payload, { signal, requiresAuth: true })
  return kind === 'receipts' ? receiptSchema.parse(data) : z.object({ id, created_at: z.string(), movements: z.array(movementSchema) }).passthrough().parse(data)
}
export function inventoryErrorMessage(error) {
  const status = error.response?.status
  if (status === 401 || error.message === 'SESSION_EXPIRED') return 'Your session has expired. Please sign in again.'
  if (status === 403) return 'Access denied. Your current store role cannot perform this inventory operation.'
  if (status === 404) return 'The selected record is unavailable in your store. Refresh the data and try again.'
  if (status === 409 && error.response?.data?.detail === 'Insufficient eligible physical stock for this operation.') return 'Insufficient eligible physical stock. No stock was changed. Edit the quantity or batch selection and preview again.'
  if (status === 409) return 'This request conflicts with an earlier operation. Review receiving and movement history before starting another request.'
  if (status === 422) return 'Check quantities, available stock, active supplier and product, batch eligibility, and expiry dates. The request was rejected.'
  if (status >= 500) return 'The service could not confirm this operation. Retry the same request to safely check its result.'
  if (error instanceof z.ZodError) return 'The service returned an unexpected response. Retry the same request to safely check its result.'
  return 'The request could not be confirmed. Check your connection and retry the same request.'
}
export function isDefinitiveInventoryRejection(error) {
  const status = error.response?.status
  return [400, 401, 403, 404, 405, 413, 415, 422].includes(status) || (status === 409 && error.response?.data?.detail === 'Insufficient eligible physical stock for this operation.')
}
