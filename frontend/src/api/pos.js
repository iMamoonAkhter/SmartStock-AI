import { z } from 'zod'
import { apiClient } from './client'
import { useAuthStore } from '../store/useAuthStore'
import { lineCost, scaled } from '../features/inventory/decimal'

const id = z.number().int().positive()
const count = z.number().int().nonnegative()
const decimal = z.string().regex(/^\d+(?:\.\d{1,3})?$/)
const money = z.string().regex(/^\d+(?:\.\d{1,2})?$/)
const signed = z.string().regex(/^-?\d+(?:\.\d{1,3})?$/)
const page = (item) => z.object({ items: z.array(item), page: id, page_size: id, total: count, total_pages: count })
const product = z.object({ id, name: z.string(), sku: z.string(), barcode: z.string().nullable(), unit: z.string(), selling_price: money, inventory_initialized: z.boolean(), sellable_stock: decimal, stock_status: z.string() })
const allocation = z.object({ id, batch_id: id, batch_number: z.string().nullable(), expiry_date: z.string().nullable(), quantity: decimal, movement_id: id })
const returnItem = z.object({ id, sale_item_id: id, product_id: id, quantity: decimal, refund_amount: money, restock: z.boolean(), condition: z.string(), allocations: z.array(z.object({ id, sale_allocation_id: id, batch_id: id, quantity: decimal, restocked: z.boolean(), movement_id: id.nullable() })) })
export const posReturnSchema = z.object({ id, sale_id: id, idempotency_key: z.string(), reason: z.string(), business_date: z.string(), created_at: z.string(), created_by_user_id: id, created_by_name: z.string(), refund_amount: money, payment_method: z.literal('CASH'), items: z.array(returnItem) })
export const posReceiptSchema = z.object({ id, store_id: id, receipt_number: z.string(), idempotency_key: z.string(), status: z.literal('COMPLETED'), source_kind: z.literal('POS_LIVE'), business_date: z.string(), created_at: z.string(), created_by_user_id: id, created_by_name: z.string(), store_name: z.string(), currency: z.literal('PKR'), payment_method: z.literal('CASH'), subtotal: money, tax: money, total: money, cash_tendered: money, change: money, items: z.array(z.object({ id, position: id, product_id: id, product_name: z.string(), sku: z.string(), barcode: z.string().nullable(), unit: z.string(), quantity: decimal, unit_price: money, line_total: money, returned_quantity: decimal, refunded_amount: money, returnable_quantity: decimal, allocations: z.array(allocation) })), returns: z.array(posReturnSchema), refunded_total: money, net_total: money })
const quoteSchema = z.object({ currency: z.literal('PKR'), payment_method: z.literal('CASH'), tax: money, subtotal: money, total: money, store_date: z.string(), quoted_at: z.string(), items: z.array(z.object({ product_id: id, product_name: z.string(), sku: z.string(), barcode: z.string().nullable(), unit: z.string(), quantity: decimal, unit_price: money, line_total: money, sellable_stock: decimal, inventory_initialized: z.boolean() })).min(1), warnings: z.array(z.string()) })
const signedMoney = z.string().regex(/^-?\d+(?:\.\d{1,2})?$/)
const aggregates = { sold_units: signed, returned_units: signed, net_units: signed, gross_sales: signedMoney, refund_amount: signedMoney, net_sales: signedMoney }
const summarySchema = z.object({ date_from: z.string(), date_to: z.string(), timezone: z.string(), source_kind: z.literal('POS_LIVE'), sale_count: count, ...aggregates, observed_days: z.array(z.object({ business_date: z.string(), sale_count: count, ...aggregates })), products: z.array(z.object({ product_id: id, product_name: z.string(), sku: z.string(), ...aggregates })), product_days: z.array(z.object({ business_date: z.string(), product_id: id, product_name: z.string(), sku: z.string(), ...aggregates })), warnings: z.array(z.string()) })
const config = (signal) => ({ requiresAuth: true, signal, timeout: 30_000 })

export async function searchPosCatalog(params, signal) { const { data } = await apiClient.get('/api/pos/catalog/search', { ...config(signal), params }); return page(product).parse(data) }
export async function fetchPosSales(params, signal) { const { data } = await apiClient.get('/api/pos/sales', { ...config(signal), params }); return page(posReceiptSchema).parse(data) }
export async function fetchPosReceipt(saleId, signal) { const { data } = await apiClient.get(`/api/pos/sales/${saleId}`, config(signal)); return posReceiptSchema.parse(data) }
export async function recoverPosSale(key, signal) { const { data } = await apiClient.get('/api/pos/sales/recover', { ...config(signal), params: { idempotency_key: key } }); return posReceiptSchema.parse(data) }
export async function fetchPosReturns(saleId, signal) { const { data } = await apiClient.get(`/api/pos/sales/${saleId}/returns`, config(signal)); return z.object({ items: z.array(posReturnSchema) }).parse(data) }
export async function fetchPosSummary(params, signal) { const { data } = await apiClient.get('/api/pos/summary', { ...config(signal), params }); return summarySchema.parse(data) }

async function guardedPost(path, payload, signal, admin = false) {
  const { token, sessionVersion, store, role } = useAuthStore.getState()
  const guard = (body) => {
    const current = useAuthStore.getState()
    if (!token || current.token !== token || current.sessionVersion !== sessionVersion || current.store?.id !== store?.id || current.role !== role || (admin && current.role !== 'ADMIN')) throw new Error('SESSION_CHANGED')
    return body
  }
  const { data } = await apiClient.post(path, payload, { ...config(signal), transformRequest: [guard, ...apiClient.defaults.transformRequest] })
  return data
}
export async function quotePosSale(items, signal) {
  const quote = quoteSchema.parse(await guardedPost('/api/pos/sales/quote', { items }, signal))
  const requested = new Map()
  for (const item of items) requested.set(item.product_id, (requested.get(item.product_id) || 0n) + scaled(item.quantity, 3))
  let cents = 0n
  for (const item of quote.items) {
    if (requested.get(item.product_id) !== scaled(item.quantity, 3) || scaled(item.line_total, 2) !== scaled(lineCost(item.quantity, item.unit_price), 2)) throw new Error('UNEXPECTED_QUOTE')
    requested.delete(item.product_id)
    cents += scaled(item.line_total, 2)
  }
  if (requested.size || cents !== scaled(quote.total, 2) || cents !== scaled(quote.subtotal, 2) || scaled(quote.tax, 2) !== 0n) throw new Error('UNEXPECTED_QUOTE')
  return quote
}
export async function submitPosOperation(kind, saleId, payload, signal) {
  const returned = kind === 'return'
  if (!returned && kind !== 'sale') throw new Error('INVALID_OPERATION')
  const data = await guardedPost(returned ? `/api/pos/sales/${saleId}/returns` : '/api/pos/sales', payload, signal, returned)
  return (returned ? posReturnSchema : posReceiptSchema).parse(data)
}

const errors = {
  PRICE_CHANGED: 'A price changed after review. No sale was posted. Edit the cart, request fresh prices and explicitly confirm the new total.',
  INSUFFICIENT_STOCK: 'Insufficient sellable stock. No sale was posted. Refresh the cart and review available units.',
  STOCK_NOT_INITIALIZED: 'Physical inventory is not initialized for a selected product. An administrator must receive stock before checkout.',
  INACTIVE_PRODUCT: 'A selected product is inactive and cannot be sold.',
  AMBIGUOUS_SCAN: 'This scan matches more than one product. Choose the correct product using manual search.',
  INSUFFICIENT_TENDER: 'Cash received must cover the reviewed total.',
  RETURN_OVER_LIMIT: 'The remaining returnable quantity or refundable value changed. Refresh the receipt before reviewing another return.',
  RETURN_BATCH_INELIGIBLE: 'The original stock batch is no longer eligible for sellable restock. Review a financial return without restocking.',
  RETURN_EXCEEDS_SALE: 'The remaining returnable quantity changed. Refresh the originating receipt before another review.',
  RETURN_NOT_SELLABLE: 'This condition or original batch is not eligible for sellable restock. Review a financial return without restocking.',
  RETURN_BATCH_CAPACITY: 'The original batch cannot safely accept this restock. Refresh the receipt and review the physical return condition.',
}
export function posErrorCode(error) { return error.response?.data?.code }
export function posErrorMessage(error) {
  const status = error.response?.status
  if (Object.hasOwn(errors, posErrorCode(error))) return errors[posErrorCode(error)]
  if (status === 401 || error.message === 'SESSION_EXPIRED') return 'Your session has expired. Please sign in again.'
  if (status === 403) return 'Access denied. Returns and store-wide sales summaries require an administrator.'
  if (status === 404) return 'This transaction or product is unavailable in your current store.'
  if (status === 409) return 'This operation conflicts with a saved transaction. Keep its original key and review receipt history before retrying.'
  if (status === 400 || status === 422) return 'The request was rejected. Check active products, decimal quantities, cash received and return conditions.'
  if (error instanceof z.ZodError) return 'The service returned an unexpected response. Check receipt history and retry the identical saved request.'
  return 'The operation could not be confirmed. Keep the saved request and check receipt history before an identical retry.'
}
export function definitivePosRejection(error) {
  return [400, 401, 403, 404, 405, 413, 415, 422].includes(error.response?.status) || (error.response?.status === 409 && ['PRICE_CHANGED', 'INSUFFICIENT_STOCK', 'RETURN_OVER_LIMIT', 'RETURN_EXCEEDS_SALE', 'RETURN_BATCH_INELIGIBLE', 'RETURN_BATCH_CAPACITY'].includes(posErrorCode(error)))
}
