import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { toast } from 'sonner'
import App from '../../App'
import { apiClient } from '../../api/client'
import { useAuthStore } from '../../store/useAuthStore'
import { useInventoryIntents } from '../../store/useInventoryIntents'
import { fromScaled, lineCost, receiptCost, scaled } from './decimal'

const store = { id: 10, name: 'Test Grocery', code: 'TEST', address: null, phone: null, timezone: 'Asia/Karachi', is_active: true }
const user = { id: 20, full_name: 'Test Admin', email: 'admin@example.test', is_active: true }
const identity = (role = 'ADMIN') => ({ user, store, role })
const session = (role = 'ADMIN', token = 'inventory-test-token') => ({ ...identity(role), access_token: token, expires_at: new Date(Date.now() + 1_800_000).toISOString() })
const base = { store_id: 10, is_active: true, created_at: '2026-10-31T08:00:00+00:00', updated_at: '2026-10-31T08:00:00+00:00' }
const supplier = { ...base, id: 21, name: 'Fresh Supplies', phone: '+923001234567', email: 'orders@example.test', address: null }
const milk = { ...base, id: 31, name: 'Milk 1 Liter', sku: 'MILK-001', barcode: '008964000001', category_id: 11, category_name: 'Dairy', description: null, purchase_price: '250.00', selling_price: '280.00', minimum_stock: '10.000', unit: 'pcs' }
const bread = { ...milk, id: 32, name: 'Bread Large', sku: 'BREAD-001', barcode: '00000123', purchase_price: '50.00', minimum_stock: '5.000' }
const stockRow = (product, onHand = '150.000', expired = '50.000') => {
  const sellable = fromScaled(scaled(onHand, 3) - scaled(expired, 3), 3)
  const initialized = onHand !== '0.000'
  const low = scaled(sellable, 3) <= scaled(product.minimum_stock, 3)
  return { product_id: product.id, product_name: product.name, sku: product.sku, category_id: product.category_id, category_name: product.category_name, unit: product.unit, is_active: true, minimum_stock: product.minimum_stock, on_hand_stock: onHand, expired_stock: expired, sellable_stock: sellable, batch_count: initialized ? 2 : 0, inventory_initialized: initialized, status: !initialized ? 'NOT_INITIALIZED' : sellable === '0.000' ? 'OUT_OF_STOCK' : low ? 'LOW_STOCK' : 'IN_STOCK', is_low_stock: low, is_out_of_stock: sellable === '0.000' }
}
const batchA = { id: 41, store_id: 10, product_id: 31, product_name: milk.name, sku: milk.sku, supplier_id: 21, supplier_name: supplier.name, batch_number: 'MILK-A', received_quantity: '50.000', remaining_quantity: '50.000', expiry_date: '2026-10-30', days_remaining: -1, expiry_status: 'EXPIRED', created_at: base.created_at }
const batchB = { ...batchA, id: 42, batch_number: 'MILK-B', received_quantity: '100.000', remaining_quantity: '100.000', expiry_date: '2026-11-02', days_remaining: 2, expiry_status: 'EXPIRING_3_DAYS' }
const movement = { id: 51, store_id: 10, product_id: 31, product_name: milk.name, sku: milk.sku, batch_id: 41, batch_number: 'MILK-A', movement_type: 'RECEIPT', quantity_change: '50.000', reference_type: 'stock_receipt', reference_id: '61', created_by_user_id: 20, created_by_name: user.full_name, created_at: base.created_at, reason: null, reference_note: null }
let adapter, requests, clients, custom, stocks, batches, movements, receipts, committed, products

function response(config, data, status = 200) {
  const result = { config, data, status, statusText: String(status), headers: {} }
  return status >= 400 ? Promise.reject({ config, response: result, isAxiosError: true }) : Promise.resolve(result)
}
function page(items, params = {}) { return { items, page: params.page || 1, page_size: params.page_size || 20, total: items.length, total_pages: items.length ? 1 : 0 } }
function summary() {
  return { on_hand_units: fromScaled(stocks.reduce((sum, item) => sum + scaled(item.on_hand_stock, 3), 0n), 3), sellable_units: fromScaled(stocks.reduce((sum, item) => sum + scaled(item.sellable_stock, 3), 0n), 3), expired_units: '50.000', low_stock_products: stocks.filter((item) => item.is_low_stock).length, out_of_stock_products: stocks.filter((item) => item.is_out_of_stock).length, expiring_batches: 1, expired_batches: 1, recently_received_units: '150.000', store_date: '2026-10-31', timezone: 'Asia/Karachi' }
}
function receive(config) {
  const payload = JSON.parse(config.data)
  if (committed.has(payload.idempotency_key)) return committed.get(payload.idempotency_key)
  const id = 100 + receipts.length
  const result = { id, store_id: 10, supplier_id: payload.supplier_id, supplier_name: supplier.name, supplier_invoice_number: payload.supplier_invoice_number, idempotency_key: payload.idempotency_key, received_at: base.created_at, created_at: base.created_at, created_by_user_id: 20, created_by_name: user.full_name, total_cost: receiptCost(payload.items), items: payload.items.map((item, index) => {
    const product = products.find((p) => p.id === item.product_id)
    const stock = stocks.find((p) => p.product_id === item.product_id)
    stock.on_hand_stock = fromScaled(scaled(stock.on_hand_stock, 3) + scaled(item.quantity_received, 3), 3)
    stock.sellable_stock = fromScaled(scaled(stock.sellable_stock, 3) + scaled(item.quantity_received, 3), 3)
    stock.inventory_initialized = true; stock.status = 'IN_STOCK'; stock.batch_count += 1; stock.is_out_of_stock = false; stock.is_low_stock = scaled(stock.sellable_stock, 3) <= scaled(stock.minimum_stock, 3)
    return { ...item, id: id * 10 + index, product_name: product.name, sku: product.sku, batch_id: 200 + index, batch_number: item.batch_number || `RCV-${id}-${index}`, line_total: lineCost(item.quantity_received, item.purchase_cost), movement_id: 300 + index }
  }) }
  receipts.push(result); committed.set(payload.idempotency_key, result)
  return result
}
function adjust(config) {
  const payload = JSON.parse(config.data)
  if (committed.has(payload.idempotency_key)) return committed.get(payload.idempotency_key)
  const row = stocks.find((item) => item.product_id === payload.product_id)
  const change = payload.quantity_change.startsWith('-') ? -scaled(payload.quantity_change.slice(1), 3) : scaled(payload.quantity_change, 3)
  row.on_hand_stock = fromScaled(scaled(row.on_hand_stock, 3) + change, 3)
  const entry = { ...movement, id: 350, movement_type: payload.movement_type, quantity_change: payload.quantity_change, reference_type: 'stock_adjustment', reference_id: '110', reason: payload.reason, reference_note: payload.reference_note }
  movements.unshift(entry)
  const result = { id: 110, ...payload, created_at: base.created_at, movements: [entry] }
  committed.set(payload.idempotency_key, result)
  return result
}
async function defaultApi(config) {
  if (config.url === '/api/auth/me') return response(config, identity(useAuthStore.getState().role))
  if (config.url === '/api/imports/summary') return response(config, { total_completed_imports: 0, last_import_at: null, historical_sales_records: 0, failed_imports: 0 })
  if (config.url === '/api/historical-sales/summary') return response(config, { records: 0, units_sold: '0.000', total_sales: '0.00', daily: [] })
  if (config.url === '/api/dashboard/summary') return response(config, { active_products: 2, active_categories: 1, active_suppliers: 1 })
  if (config.url === '/api/products') {
    const items = config.params?.search ? products.filter((item) => `${item.name} ${item.sku} ${item.barcode}`.toLowerCase().includes(config.params.search.toLowerCase())) : products
    return response(config, page(items, config.params))
  }
  if (config.url === '/api/suppliers') return response(config, page([supplier], config.params))
  if (config.url === '/api/inventory/summary') return response(config, summary())
  if (config.url === '/api/inventory/stock') {
    let items = stocks
    if (config.params.product_id) items = items.filter((item) => item.product_id === config.params.product_id)
    if (config.params.product_ids) items = items.filter((item) => config.params.product_ids.split(',').includes(String(item.product_id)))
    return response(config, page(items, config.params))
  }
  const productStock = config.url.match(/^\/api\/inventory\/products\/(\d+)\/stock$/)
  if (productStock) return response(config, stocks.find((item) => item.product_id === Number(productStock[1])))
  if (config.url === '/api/inventory/batches' || /^\/api\/inventory\/products\/\d+\/batches$/.test(config.url)) return response(config, page(config.params.expiry_status === 'EXPIRED' ? [batches[0]] : batches, config.params))
  if (config.url === '/api/inventory/movements') return response(config, page(movements, config.params))
  if (config.url === '/api/inventory/receipts') return config.method === 'post' ? response(config, receive(config), 201) : response(config, page(receipts, config.params))
  if (config.url === '/api/inventory/adjustments') return response(config, adjust(config), 201)
  if (config.url === '/api/inventory/alerts') return response(config, page(['low_stock', 'out_of_stock'].includes(config.params.kind) ? [stocks[1]] : config.params.kind === 'expired' ? [batches[0]] : [batches[1]], config.params))
  if (config.url === '/api/inventory/reconciliation') return response(config, { consistent: true, checked_batches: 2, discrepancy_count: 0, unbatched_movement_count: 0, items: [], ...page([]) })
  throw new Error(`Unexpected inventory test request: ${config.url}`)
}
function renderApp(path = '/app/inventory') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 60_000 }, mutations: { retry: false } } })
  clients.push(client)
  return { client, ...render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></QueryClientProvider>) }
}
async function fillReceipt() {
  await screen.findByRole('option', { name: 'Fresh Supplies' }, { timeout: 5000 })
  await screen.findByRole('option', { name: /Milk 1 Liter \| MILK-001/ }, { timeout: 5000 })
  fireEvent.change(screen.getByLabelText('Supplier *'), { target: { value: '21' } })
  fireEvent.change(screen.getByLabelText('Supplier invoice number'), { target: { value: ' INV-TEST ' } })
  fireEvent.change(screen.getByLabelText('Product 1 *'), { target: { value: '31' } })
  fireEvent.change(screen.getByLabelText('Quantity 1 *'), { target: { value: '2' } })
  fireEvent.change(screen.getByLabelText('Unit purchase cost 1 (PKR) *'), { target: { value: '10.01' } })
  fireEvent.change(screen.getByLabelText('Batch number 1'), { target: { value: 'MILK-C' } })
  fireEvent.change(screen.getByLabelText('Expiry date 1'), { target: { value: '2026-12-01' } })
}
async function previewReceipt() {
  fireEvent.click(screen.getByRole('button', { name: 'Preview receipt' }))
  return screen.findByRole('dialog', { name: 'Confirm stock receipt' })
}
async function fillAdjustment() {
  await screen.findByRole('option', { name: /Milk 1 Liter \| MILK-001/ }, { timeout: 5000 })
  fireEvent.change(screen.getByLabelText('Product *'), { target: { value: '31' } })
  fireEvent.change(screen.getByLabelText('Adjustment type *'), { target: { value: 'DAMAGE' } })
  fireEvent.change(screen.getByLabelText('Adjustment quantity *'), { target: { value: '5' } })
  fireEvent.change(screen.getByLabelText('Reason *'), { target: { value: 'Broken bottles during count' } })
  await screen.findByRole('option', { name: /MILK-A \| 50 remaining/ }, { timeout: 5000 })
  fireEvent.change(screen.getByLabelText('Batch selection'), { target: { value: '41' } })
}
async function previewAdjustment() {
  fireEvent.click(screen.getByRole('button', { name: 'Preview adjustment' }))
  return screen.findByRole('dialog', { name: 'Confirm stock adjustment' })
}
beforeEach(() => {
  adapter = apiClient.defaults.adapter
  requests = []; clients = []; custom = () => undefined; committed = new Map(); receipts = []
  products = [{ ...milk }, { ...bread }]; stocks = [stockRow(milk), stockRow(bread, '0.000', '0.000')]; batches = [{ ...batchA }, { ...batchB }]; movements = [{ ...movement }, { ...movement, id: 52, batch_id: 42, batch_number: 'MILK-B', quantity_change: '100.000' }]
  useAuthStore.setState({ token: null, user: null, store: null, role: null, expiresAt: null, sessionVersion: 0, notice: null })
  useAuthStore.getState().setSession(session())
  apiClient.defaults.adapter = async (config) => { requests.push(config); const result = custom(config); return result !== undefined ? result : defaultApi(config) }
})
afterEach(() => { apiClient.defaults.adapter = adapter; clients.forEach((client) => client.clear()); useInventoryIntents.getState().clear(); toast.dismiss(); vi.restoreAllMocks() })

describe('inventory reading and navigation', () => {
  it('renders real summary definitions, product quantities, and recent audit movements', async () => {
    renderApp()
    const row = (await within(await screen.findByRole('region', { name: 'Inventory overview records' }, { timeout: 5000 })).findByText('Milk 1 Liter', { selector: 'p' }, { timeout: 5000 })).closest('tr')
    expect(within(row).getByText('150')).toBeInTheDocument()
    expect(within(row).getByText('100')).toBeInTheDocument()
    expect(within(row).getByText('50')).toBeInTheDocument()
    expect(within(row).getByText('In stock')).toBeInTheDocument()
    expect(await screen.findByText('Not initialized', { selector: 'span' })).toBeInTheDocument()
    expect(await screen.findByRole('heading', { name: 'Recent inventory movements' })).toBeInTheDocument()
    expect(screen.getByText(/Expiry today is sellable/)).toBeInTheDocument()
    expect(requests.find((request) => request.url === '/api/inventory/stock').headers.get('Authorization')).toBe('Bearer inventory-test-token')
    expect(requests.every((request) => !request.params?.store_id)).toBe(true)
  })
  it('shows API loading and sanitized read errors with working retry', async () => {
    let complete
    custom = (config) => config.url === '/api/inventory/stock' ? new Promise((resolve) => { complete = () => resolve(response(config, { detail: 'mysql password=private' }, 503)) }) : undefined
    renderApp()
    expect(await screen.findByText('Loading inventory...', {}, { timeout: 5000 })).toBeInTheDocument()
    await waitFor(() => expect(complete).toBeDefined())
    await act(async () => complete())
    expect(await screen.findByText(/The service could not confirm this operation/)).toBeInTheDocument()
    expect(screen.queryByText(/password=private/)).not.toBeInTheDocument()
    custom = () => undefined
    fireEvent.click(screen.getByRole('button', { name: 'Retry inventory' }))
    expect(await screen.findByText('Not initialized', { selector: 'span' })).toBeInTheDocument()
  })
  it('keeps server page 2 after the initial unchanged search debounce and resets page on a real filter change', async () => {
    custom = (config) => config.url === '/api/inventory/stock' ? response(config, { ...page([stocks[0]], config.params), total: 40, total_pages: 2 }) : undefined
    renderApp(); await screen.findByText('Page 1 of 2 | 40 total', {}, { timeout: 5000 })
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    await screen.findByText('Page 2 of 2 | 40 total')
    await act(async () => new Promise((resolve) => setTimeout(resolve, 400)))
    expect(screen.getByText('Page 2 of 2 | 40 total')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Stock status'), { target: { value: 'LOW_STOCK' } })
    await waitFor(() => expect(requests.filter((request) => request.url === '/api/inventory/stock').at(-1).params).toMatchObject({ page: 1, status: 'LOW_STOCK' }))
  })
  it('shows original batch quantities and server expiry dates without removing expired goods', async () => {
    renderApp('/app/inventory/batches')
    const row = (await screen.findByText('MILK-A', {}, { timeout: 5000 })).closest('tr')
    expect(within(row).getByText('Fresh Supplies')).toBeInTheDocument()
    expect(within(row).getAllByText('50')).toHaveLength(2)
    expect(within(row).getByText('Expired')).toBeInTheDocument()
    expect(within(row).getByText('1 days overdue')).toBeInTheDocument()
    expect(within(row).getByRole('link', { name: 'Dispose / adjust' })).toHaveAttribute('href', '/app/inventory/adjustments?product_id=31&batch_id=41&type=EXPIRY_DISPOSAL')
    fireEvent.change(screen.getByLabelText('Expiry status'), { target: { value: 'EXPIRED' } })
    await waitFor(() => expect(requests.filter((request) => request.url === '/api/inventory/batches').at(-1).params.expiry_status).toBe('EXPIRED'))
    expect(requests.every((request) => request.method === 'get')).toBe(true)
  })
  it('resets deep-linked product filters when the same batch route is opened without its query string', async () => {
    renderApp('/app/inventory/batches?product_id=31')
    await screen.findByText('MILK-A', {}, { timeout: 5000 })
    expect(screen.getByLabelText('Product filter')).toHaveValue('31')
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Inventory navigation' })).getByRole('link', { name: 'Batches' }))
    await waitFor(() => expect(screen.getByLabelText('Product filter')).toHaveValue(''))
    expect(requests.filter((request) => request.url === '/api/inventory/batches').at(-1).params).not.toHaveProperty('product_id')
  })
  it('filters immutable movement history by type, dates, batch, and responsible user', async () => {
    renderApp('/app/inventory/movements')
    await screen.findByText('Movement #51', {}, { timeout: 5000 })
    expect(screen.getAllByText('Test Admin').length).toBeGreaterThan(0)
    expect(screen.queryByRole('button', { name: /Edit movement|Delete movement/ })).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Movement type'), { target: { value: 'DAMAGE' } })
    fireEvent.change(screen.getByLabelText('Batch ID'), { target: { value: '41' } })
    fireEvent.change(screen.getByLabelText('Performed by user ID'), { target: { value: '20' } })
    fireEvent.change(screen.getByLabelText('From store date'), { target: { value: '2026-10-01' } })
    fireEvent.change(screen.getByLabelText('Through store date'), { target: { value: '2026-10-31' } })
    await waitFor(() => expect(requests.filter((request) => request.url === '/api/inventory/movements').at(-1).params).toMatchObject({ movement_type: 'DAMAGE', batch_id: 41, created_by_user_id: 20, date_from: '2026-10-01', date_to: '2026-10-31' }))
  })
  it('loads low-stock and expiry alerts with consistent definitions and no unsupported product filter', async () => {
    renderApp('/app/inventory/alerts')
    expect(await screen.findByText('Bread Large', {}, { timeout: 5000 })).toBeInTheDocument()
    expect(screen.getByText(/Low stock: sellable quantity is at or below minimum/)).toBeInTheDocument()
    expect(screen.queryByLabelText('Product filter')).not.toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Alert type'), { target: { value: 'expired' } })
    expect(await screen.findByText('MILK-A')).toBeInTheDocument()
    expect(screen.getByText('Expired', { selector: 'span' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Alert type'), { target: { value: 'expiring_7' } })
    expect(await screen.findByText('MILK-B')).toBeInTheDocument()
    expect(requests.filter((request) => request.url === '/api/inventory/alerts').at(-1).params.kind).toBe('expiring_7')
  })
  it('runs a read-only reconciliation check and displays discrepancies without editing balances', async () => {
    renderApp(); await screen.findByRole('button', { name: 'Check reconciliation' }, { timeout: 5000 })
    expect(requests.some((request) => request.url.endsWith('/reconciliation'))).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Check reconciliation' }))
    expect(await screen.findByText('Batch balances match their movement history.')).toBeInTheDocument()
    custom = (config) => config.url.endsWith('/reconciliation') ? response(config, { consistent: false, checked_batches: 2, discrepancy_count: 1, unbatched_movement_count: 0, items: [{ batch_id: 41, product_name: milk.name, remaining_quantity: '50.000', movement_balance: '49.000', difference: '1.000' }] }) : undefined
    fireEvent.click(screen.getByRole('button', { name: 'Check reconciliation' }))
    expect(await screen.findByText(/Inventory discrepancies detected/)).toBeInTheDocument()
    expect(screen.getByText(/movement balance 49.000/)).toBeInTheDocument()
    expect(requests.every((request) => request.method === 'get')).toBe(true)
  })
})

describe('receiving through the authenticated API client', () => {
  it('validates supplier, product, positive quantity, cost, and duplicate lines before a POST', async () => {
    renderApp('/app/inventory/receive')
    await screen.findByRole('option', { name: 'Fresh Supplies' }, { timeout: 5000 })
    fireEvent.click(screen.getByRole('button', { name: 'Preview receipt' }))
    expect(await screen.findByText('Select a supplier.')).toBeInTheDocument()
    expect(screen.getByText('Select a product.')).toBeInTheDocument()
    await fillReceipt()
    fireEvent.change(screen.getByLabelText('Quantity 1 *'), { target: { value: '0' } })
    fireEvent.click(screen.getByRole('button', { name: 'Preview receipt' }))
    expect(await screen.findByText('Quantity must be greater than zero.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Quantity 1 *'), { target: { value: '2' } })
    fireEvent.click(screen.getByRole('button', { name: 'Add delivery item' }))
    fireEvent.change(screen.getByLabelText('Product 2 *'), { target: { value: '31' } })
    fireEvent.change(screen.getByLabelText('Quantity 2 *'), { target: { value: '1' } })
    fireEvent.change(screen.getByLabelText('Unit purchase cost 2 (PKR) *'), { target: { value: '1' } })
    fireEvent.change(screen.getByLabelText('Batch number 2'), { target: { value: 'MILK-C' } })
    fireEvent.change(screen.getByLabelText('Expiry date 2'), { target: { value: '2026-12-01' } })
    fireEvent.click(screen.getByRole('button', { name: 'Preview receipt' }))
    expect(await screen.findByText(/This product and batch is already included/)).toBeInTheDocument()
    expect(requests.some((request) => request.method === 'post')).toBe(false)
  })
  it('previews multiple products and an exact receipt total, then submits one receipt with a stable key', async () => {
    renderApp('/app/inventory/receive'); await fillReceipt()
    fireEvent.click(screen.getByRole('button', { name: 'Add delivery item' }))
    fireEvent.change(screen.getByLabelText('Product 2 *'), { target: { value: '32' } })
    fireEvent.change(screen.getByLabelText('Quantity 2 *'), { target: { value: '3' } })
    fireEvent.change(screen.getByLabelText('Unit purchase cost 2 (PKR) *'), { target: { value: '2.50' } })
    const dialog = await previewReceipt()
    expect(within(dialog).getByText('Bread Large')).toBeInTheDocument()
    expect(within(dialog).getByText(/Total:.*27.52/)).toBeInTheDocument()
    expect(requests.some((request) => request.method === 'post')).toBe(false)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm receipt' }))
    expect(await screen.findByRole('heading', { name: 'Stock received successfully' })).toBeInTheDocument()
    const payload = JSON.parse(requests.find((request) => request.method === 'post').data)
    expect(payload).toMatchObject({ supplier_id: 21, supplier_invoice_number: 'INV-TEST', items: [{ product_id: 31, quantity_received: '2.000', purchase_cost: '10.01', batch_number: 'MILK-C', expiry_date: '2026-12-01' }, { product_id: 32, quantity_received: '3.000', purchase_cost: '2.50', batch_number: null, expiry_date: null }] })
    expect(payload.idempotency_key.length).toBeGreaterThanOrEqual(8)
    expect(payload).not.toHaveProperty('store_id')
    expect(receipts).toHaveLength(1)
  })
  it('searches real products and keeps selected products available when the search changes', async () => {
    renderApp('/app/inventory/receive'); await fillReceipt()
    fireEvent.change(screen.getByLabelText('Search available products'), { target: { value: 'BREAD' } })
    await waitFor(() => expect(requests.filter((request) => request.url === '/api/products').at(-1).params.search).toBe('BREAD'))
    expect(screen.getByLabelText('Product 1 *')).toHaveValue('31')
    expect(screen.getByRole('option', { name: /Milk 1 Liter \| MILK-001/ })).toBeInTheDocument()
    expect(await screen.findByRole('option', { name: /Bread Large \| BREAD-001/ })).toBeInTheDocument()
  })
  it('prevents double confirmation while the first POST is pending', async () => {
    let complete
    custom = (config) => config.method === 'post' ? new Promise((resolve) => { complete = () => resolve(response(config, receive(config), 201)) }) : undefined
    renderApp('/app/inventory/receive'); await fillReceipt(); const dialog = await previewReceipt()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm receipt' }))
    expect(await within(dialog).findByRole('button', { name: 'Confirming receipt...' })).toBeDisabled()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirming receipt...' }))
    expect(requests.filter((request) => request.method === 'post')).toHaveLength(1)
    await act(async () => complete())
    expect(await screen.findByRole('heading', { name: 'Stock received successfully' })).toBeInTheDocument()
  })
  it('retains the original receipt payload/key through an ambiguous failure and navigation, then replays safely', async () => {
    let attempts = 0
    custom = (config) => {
      if (config.method !== 'post') return undefined
      attempts += 1
      if (attempts !== 1) return undefined
      receive(config) // Server committed, but the response was lost.
      return Promise.reject({ config, code: 'ECONNABORTED' })
    }
    renderApp('/app/inventory/receive'); await fillReceipt(); await previewReceipt()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm receipt' }))
    await screen.findByRole('button', { name: 'Retry same receipt' })
    expect(screen.queryByRole('button', { name: 'Back to edit' })).not.toBeInTheDocument()
    const original = requests.find((request) => request.method === 'post').data
    fireEvent.click(screen.getByRole('button', { name: 'Close dialog' }))
    expect(screen.getByLabelText('Quantity 1 *')).toBeDisabled()
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Main navigation' })).getByRole('link', { name: 'Profile' }))
    await screen.findByText('admin@example.test')
    fireEvent.click(within(screen.getByRole('navigation', { name: 'Main navigation' })).getByRole('link', { name: 'Inventory' }))
    await screen.findByRole('heading', { name: 'Inventory overview' })
    fireEvent.click(screen.getByRole('link', { name: 'Receive stock' }))
    const dialog = await screen.findByRole('dialog', { name: 'Confirm stock receipt' })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Retry same receipt' }))
    await screen.findByRole('heading', { name: 'Stock received successfully' })
    const posts = requests.filter((request) => request.method === 'post')
    expect(posts).toHaveLength(2)
    expect(posts[1].data).toBe(original)
    expect(receipts).toHaveLength(1)
    expect(stocks[0].on_hand_stock).toBe('152.000')
  })
  it('shows a definitive validation rejection without exposing internals and allows corrected preview', async () => {
    custom = (config) => config.method === 'post' ? response(config, { detail: 'private SQL validation traceback' }, 422) : undefined
    renderApp('/app/inventory/receive'); await fillReceipt(); await previewReceipt()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm receipt' }))
    expect(await screen.findByRole('button', { name: 'Back to edit' })).toBeInTheDocument()
    expect(screen.queryByText(/SQL validation traceback/)).not.toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Back to edit' }))
    expect(screen.getByLabelText('Quantity 1 *')).toBeEnabled()
    expect(receipts).toHaveLength(0)
  })
  it('invalidates real stock, summary, catalog and dashboard queries and displays refreshed inventory after receiving', async () => {
    const { client } = renderApp()
    await screen.findByText('Physical on-hand units', {}, { timeout: 5000 })
    client.setQueryData(['catalog', 1, 10, 'products', 'sentinel'], { preserved: true })
    client.setQueryData(['dashboard', 1, 10, 'summary'], { active_products: 2, active_categories: 1, active_suppliers: 1 })
    fireEvent.click(screen.getByRole('link', { name: 'Receive stock' }))
    await fillReceipt(); await previewReceipt()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm receipt' }))
    await screen.findByRole('heading', { name: 'Stock received successfully' })
    expect(client.getQueryState(['catalog', 1, 10, 'products', 'sentinel']).isInvalidated).toBe(true)
    expect(client.getQueryState(['dashboard', 1, 10, 'summary']).isInvalidated).toBe(true)
    fireEvent.click(screen.getByRole('link', { name: 'View updated inventory' }))
    await waitFor(() => expect(screen.getAllByText('152').length).toBeGreaterThanOrEqual(1))
    expect(requests.filter((request) => request.url === '/api/inventory/summary')).toHaveLength(2)
  })
  it('shows receipt history and the preserved receipt-to-movement references', async () => {
    const fakeConfig = { data: JSON.stringify({ supplier_id: 21, supplier_invoice_number: 'INV-HISTORY', idempotency_key: 'history-key-1', items: [{ product_id: 31, quantity_received: '2.000', purchase_cost: '10.01', batch_number: 'MILK-C', expiry_date: null }] }) }
    receive(fakeConfig)
    renderApp('/app/inventory/receipts')
    fireEvent.click(await screen.findByRole('button', { name: 'View receipt #100' }, { timeout: 5000 }))
    const dialog = screen.getByRole('dialog', { name: 'Receipt #100' })
    expect(within(dialog).getByText('INV-HISTORY')).toBeInTheDocument()
    expect(within(dialog).getByText('#300')).toBeInTheDocument()
    expect(within(dialog).getByText(/Each line has its own preserved batch/)).toBeInTheDocument()
  })
  it('aborts an unmounted write and ignores its delayed response after logout', async () => {
    let complete, signal
    custom = (config) => {
      if (config.method !== 'post') return undefined
      signal = config.signal; config.signal = undefined
      return new Promise((resolve) => { complete = () => resolve(response(config, receive(config), 201)) })
    }
    const success = vi.spyOn(toast, 'success')
    const { client } = renderApp('/app/inventory/receive'); await fillReceipt(); await previewReceipt()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm receipt' }))
    await waitFor(() => expect(complete).toBeDefined())
    fireEvent.click(screen.getAllByRole('button', { name: 'Log out' })[0])
    await screen.findByRole('heading', { name: 'Welcome back.' })
    expect(signal.aborted).toBe(true)
    expect(useInventoryIntents.getState().intents).toEqual({})
    await act(async () => complete())
    expect(success).not.toHaveBeenCalled()
    expect(client.getQueryCache().getAll()).toHaveLength(0)
    expect(screen.queryByText('Stock received successfully')).not.toBeInTheDocument()
  })
})

describe('stock adjustments, permissions, and private boundaries', () => {
  it('requires a reason and positive entered quantity before an explicit adjustment confirmation', async () => {
    renderApp('/app/inventory/adjustments')
    await screen.findByRole('button', { name: 'Preview adjustment' }, { timeout: 5000 })
    fireEvent.click(screen.getByRole('button', { name: 'Preview adjustment' }))
    expect(await screen.findByText('Select a product.')).toBeInTheDocument()
    expect(screen.getByText('Explain the reason using at least 3 characters.')).toBeInTheDocument()
    expect(requests.some((request) => request.method === 'post')).toBe(false)
  })
  it('submits a confirmed negative damage movement scoped to the selected product and batch', async () => {
    renderApp('/app/inventory/adjustments'); await fillAdjustment(); const dialog = await previewAdjustment()
    expect(within(dialog).getByText('Damage: -5 units')).toBeInTheDocument()
    expect(requests.some((request) => request.method === 'post')).toBe(false)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm adjustment' }))
    await screen.findByRole('heading', { name: 'Stock adjustment recorded' })
    const payload = JSON.parse(requests.find((request) => request.method === 'post').data)
    expect(payload).toMatchObject({ product_id: 31, movement_type: 'DAMAGE', quantity_change: '-5.000', batch_id: 41, reason: 'Broken bottles during count' })
    expect(payload).not.toHaveProperty('store_id')
    expect(stocks[0].on_hand_stock).toBe('145.000')
    expect(movements[0].quantity_change).toBe('-5.000')
  })
  it('permits a corrected quantity and new intent after a known insufficient-stock rejection', async () => {
    let attempts = 0
    custom = (config) => config.method === 'post' && ++attempts === 1 ? response(config, { detail: 'Insufficient eligible physical stock for this operation.' }, 409) : undefined
    renderApp('/app/inventory/adjustments'); await fillAdjustment()
    fireEvent.change(screen.getByLabelText('Adjustment quantity *'), { target: { value: '60' } })
    await previewAdjustment(); fireEvent.click(screen.getByRole('button', { name: 'Confirm adjustment' }))
    expect(await screen.findByText(/Insufficient eligible physical stock. No stock was changed/, { selector: '[role="alert"]' })).toBeInTheDocument()
    const first = JSON.parse(requests.find((request) => request.method === 'post').data)
    fireEvent.click(screen.getByRole('button', { name: 'Back to edit' }))
    fireEvent.change(screen.getByLabelText('Adjustment quantity *'), { target: { value: '5' } })
    await previewAdjustment(); fireEvent.click(screen.getByRole('button', { name: 'Confirm adjustment' }))
    await screen.findByRole('heading', { name: 'Stock adjustment recorded' })
    const second = JSON.parse(requests.filter((request) => request.method === 'post')[1].data)
    expect(second.quantity_change).toBe('-5.000')
    expect(second.idempotency_key).not.toBe(first.idempotency_key)
    expect(stocks[0].on_hand_stock).toBe('145.000')
  })
  it('retains an ambiguous adjustment request key and exact signed payload on retry', async () => {
    let attempts = 0
    custom = (config) => {
      if (config.method !== 'post' || ++attempts !== 1) return undefined
      adjust(config)
      return Promise.reject({ config, code: 'ECONNABORTED' })
    }
    renderApp('/app/inventory/adjustments'); await fillAdjustment(); await previewAdjustment()
    fireEvent.click(screen.getByRole('button', { name: 'Confirm adjustment' }))
    const retry = await screen.findByRole('button', { name: 'Retry same adjustment' })
    expect(screen.queryByRole('button', { name: 'Back to edit' })).not.toBeInTheDocument()
    fireEvent.click(retry)
    await screen.findByRole('heading', { name: 'Stock adjustment recorded' })
    const posts = requests.filter((request) => request.method === 'post')
    expect(posts[1].data).toBe(posts[0].data)
    expect(stocks[0].on_hand_stock).toBe('145.000')
  })
  it('prepares positive adjustment batches and explicit compensating references without purchase data', async () => {
    renderApp('/app/inventory/adjustments'); await fillAdjustment()
    fireEvent.change(screen.getByLabelText('Adjustment type *'), { target: { value: 'ADJUSTMENT_IN' } })
    fireEvent.change(screen.getByLabelText('New adjustment batch number'), { target: { value: 'FOUND-1' } })
    fireEvent.change(screen.getByLabelText('Original movement ID (correction only)'), { target: { value: '51' } })
    expect(screen.queryByLabelText('Batch selection')).not.toBeInTheDocument()
    const dialog = await previewAdjustment()
    expect(within(dialog).getByText('#51')).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm adjustment' }))
    await screen.findByRole('heading', { name: 'Stock adjustment recorded' })
    const payload = JSON.parse(requests.find((request) => request.method === 'post').data)
    expect(payload).toMatchObject({ movement_type: 'ADJUSTMENT_IN', quantity_change: '5.000', batch_id: null, batch_number: 'FOUND-1', correction_of_movement_id: 51 })
    expect(payload).not.toHaveProperty('purchase_cost')
    expect(payload).not.toHaveProperty('supplier_id')
  })
  it('filters eligible disposal batches by actual expired status', async () => {
    renderApp('/app/inventory/adjustments?product_id=31&batch_id=41&type=EXPIRY_DISPOSAL')
    expect(await screen.findByRole('option', { name: /MILK-A \| 50 remaining/ }, { timeout: 5000 })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: /MILK-B \|/ })).not.toBeInTheDocument()
    expect(requests.find((request) => request.url.endsWith('/31/batches')).params).toMatchObject({ expiry_status: 'EXPIRED', has_remaining: true })
    expect(screen.getByLabelText('Batch selection')).toHaveValue('41')
  })
  it('lets CASHIER read active stock and product-scoped batches without admin cost, summary, or audit requests', async () => {
    useAuthStore.getState().setSession(session('CASHIER'))
    renderApp()
    const row = (await screen.findByText('Milk 1 Liter', {}, { timeout: 5000 })).closest('tr')
    expect(screen.queryByRole('link', { name: 'Receive stock' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Adjustments' })).not.toBeInTheDocument()
    expect(requests.some((request) => ['/api/inventory/summary', '/api/inventory/movements', '/api/suppliers'].includes(request.url))).toBe(false)
    fireEvent.click(within(row).getByRole('link', { name: 'View batches' }))
    expect(await screen.findByText('MILK-A')).toBeInTheDocument()
    expect(requests.some((request) => request.url === '/api/inventory/products/31/batches')).toBe(true)
    expect(requests.some((request) => request.url === '/api/inventory/batches')).toBe(false)
    expect(screen.queryByRole('columnheader', { name: 'Supplier' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Dispose / adjust' })).not.toBeInTheDocument()
  })
  it('asks CASHIER to choose a product before reading batches', async () => {
    useAuthStore.getState().setSession(session('CASHIER'))
    renderApp('/app/inventory/batches')
    expect(await screen.findByText('Choose an active product to view its batches.', {}, { timeout: 5000 })).toBeInTheDocument()
    expect(requests.some((request) => request.url.includes('/batches'))).toBe(false)
    await screen.findByRole('option', { name: /Milk 1 Liter \| MILK-001/ })
    fireEvent.change(screen.getByLabelText('Product filter'), { target: { value: '31' } })
    await screen.findByText('MILK-A')
  })
  it('rechecks batches with the restricted reader after a verified ADMIN-to-CASHIER role change', async () => {
    let verifiedRole = 'ADMIN'
    custom = (config) => {
      if (config.url === '/api/auth/me') return response(config, identity(verifiedRole))
      if (config.url === '/api/inventory/products/31/batches') return response(config, { detail: 'Product not found.' }, 404)
      return undefined
    }
    const { client } = renderApp('/app/inventory/batches?product_id=31')
    await screen.findByText('MILK-A', {}, { timeout: 5000 })
    expect(screen.getByRole('columnheader', { name: 'Supplier' })).toBeInTheDocument()
    verifiedRole = 'CASHIER'
    await act(async () => client.invalidateQueries({ queryKey: ['identity', 1] }))
    expect(await screen.findByText(/The selected record is unavailable in your store/)).toBeInTheDocument()
    expect(screen.queryByText('MILK-A')).not.toBeInTheDocument()
    expect(screen.queryByRole('columnheader', { name: 'Supplier' })).not.toBeInTheDocument()
    expect(requests.some((request) => request.url === '/api/inventory/products/31/batches')).toBe(true)
    expect(useAuthStore.getState().role).toBe('CASHIER')
  })
  it.each(['receive', 'adjustments', 'movements', 'alerts', 'receipts'])('blocks CASHIER direct admin route %s', async (path) => {
    useAuthStore.getState().setSession(session('CASHIER'))
    renderApp(`/app/inventory/${path}`)
    expect(await screen.findByRole('heading', { name: 'Access denied' }, { timeout: 5000 })).toBeInTheDocument()
    expect(requests.some((request) => request.url.startsWith('/api/inventory/'))).toBe(false)
    expect(requests.some((request) => request.url === '/api/suppliers')).toBe(false)
  })
  it('redirects an unauthenticated inventory route without making private requests', async () => {
    useAuthStore.getState().clearSession()
    renderApp('/app/inventory/receive')
    expect(await screen.findByRole('heading', { name: 'Welcome back.' }, { timeout: 5000 })).toBeInTheDocument()
    expect(requests).toHaveLength(0)
  })
})
