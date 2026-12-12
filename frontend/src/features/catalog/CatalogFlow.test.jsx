import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { toast } from 'sonner'
import App from '../../App'
import { apiClient } from '../../api/client'
import { useAuthStore } from '../../store/useAuthStore'

const store = { id: 10, name: 'Test Grocery', code: 'TEST', address: null, phone: null, timezone: 'Asia/Karachi', is_active: true }
const user = { id: 20, full_name: 'Test Admin', email: 'admin@example.test', is_active: true }
const identity = (role = 'ADMIN') => ({ user, store, role })
const session = (role = 'ADMIN', token = 'catalog-test-token') => ({ ...identity(role), access_token: token, expires_at: new Date(Date.now() + 1_800_000).toISOString() })
const base = { store_id: 10, is_active: true, created_at: '2026-10-30T10:00:00Z', updated_at: '2026-10-30T10:00:00Z' }
const category = { ...base, id: 11, name: 'Dairy', description: 'Milk and cheese' }
const supplier = { ...base, id: 21, name: 'Fresh Supplies', phone: '+923001234567', email: 'orders@example.test', address: 'Lahore, Pakistan' }
const product = { ...base, id: 31, name: 'Milk 1 Liter', sku: 'MILK-001', barcode: '008964000001', category_id: 11, category_name: 'Dairy', description: null, purchase_price: '250.00', selling_price: '280.00', minimum_stock: '10.000', unit: 'pcs' }
let records, requests, adapter, custom, clients

function response(config, data, status = 200) {
  const result = { config, data, status, statusText: String(status), headers: {} }
  if (status >= 400) return Promise.reject({ config, response: result, isAxiosError: true })
  return Promise.resolve(result)
}
function page(items, params = {}) { return { items, page: params.page || 1, page_size: params.page_size || 20, total: items.length, total_pages: items.length ? 1 : 0 } }
function renderApp(path = '/app/products') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 60_000 }, mutations: { retry: false } } })
  clients.push(client)
  const view = render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></QueryClientProvider>)
  return { client, ...view }
}
async function openAddProduct() {
  await screen.findByText('Milk 1 Liter')
  fireEvent.click(screen.getByRole('button', { name: 'Add product' }))
  await screen.findByRole('dialog', { name: 'Add product' })
  await waitFor(() => expect(screen.getByLabelText('Category *')).toBeEnabled())
}
function fillProduct() {
  fireEvent.change(screen.getByLabelText('Product name *'), { target: { value: ' Yogurt ' } })
  fireEvent.change(screen.getByLabelText('SKU *'), { target: { value: ' yogurt-01 ' } })
  fireEvent.change(screen.getByLabelText('Barcode'), { target: { value: '00012345' } })
  fireEvent.change(screen.getByLabelText('Category *'), { target: { value: '11' } })
  fireEvent.change(screen.getByLabelText('Purchase price (PKR) *'), { target: { value: '125.50' } })
  fireEvent.change(screen.getByLabelText('Selling price (PKR) *'), { target: { value: '150' } })
}

beforeEach(() => {
  adapter = apiClient.defaults.adapter
  records = { categories: [{ ...category }], products: [{ ...product }], suppliers: [{ ...supplier }] }
  requests = []; clients = []; custom = () => undefined
  useAuthStore.setState({ token: null, user: null, store: null, role: null, expiresAt: null, sessionVersion: 0, notice: null })
  useAuthStore.getState().setSession(session())
  apiClient.defaults.adapter = async (config) => {
    requests.push(config)
    const result = custom(config)
    if (result !== undefined) return result
    if (config.url === '/api/auth/me') return response(config, identity(useAuthStore.getState().role))
    const stock = (record) => ({ product_id: record.id, product_name: record.name, sku: record.sku, category_id: record.category_id, category_name: record.category_name, unit: record.unit, is_active: record.is_active, minimum_stock: record.minimum_stock, on_hand_stock: '0.000', expired_stock: '0.000', sellable_stock: '0.000', batch_count: 0, inventory_initialized: false, status: 'NOT_INITIALIZED', is_low_stock: true, is_out_of_stock: true })
    if (config.url === '/api/inventory/summary') return response(config, { on_hand_units: '0.000', sellable_units: '0.000', expired_units: '0.000', low_stock_products: records.products.filter((r) => r.is_active).length, out_of_stock_products: records.products.filter((r) => r.is_active).length, expiring_batches: 0, expired_batches: 0, recently_received_units: '0.000', store_date: '2026-10-31', timezone: 'Asia/Karachi' })
    if (config.url === '/api/inventory/stock') return response(config, page(records.products.map(stock), config.params))
    if (/^\/api\/inventory\/products\/\d+\/stock$/.test(config.url)) return response(config, stock(records.products.find((r) => r.id === Number(config.url.split('/')[4]))))

    if (config.url === '/api/imports/summary') return response(config, { total_completed_imports: 0, last_import_at: null, historical_sales_records: 0, failed_imports: 0 })
    if (config.url === '/api/historical-sales/summary') return response(config, { records: 0, units_sold: '0.000', total_sales: '0.00', daily: [] })
    if (config.url === '/api/dashboard/summary') return response(config, { active_products: records.products.filter((r) => r.is_active).length, active_categories: records.categories.filter((r) => r.is_active).length, active_suppliers: records.suppliers.filter((r) => r.is_active).length })
    const match = config.url.match(/^\/api\/(categories|products|suppliers)(?:\/(\d+))?$/)
    if (!match) throw new Error(`Unexpected test request: ${config.url}`)
    const [, kind, rawId] = match
    const id = rawId && Number(rawId)
    if (config.method === 'get') {
      if (id) return response(config, records[kind].find((record) => record.id === id))
      let values = records[kind]
      if (config.params?.search) values = values.filter((record) => record.name.toLowerCase().includes(config.params.search.toLowerCase()))
      if (typeof config.params?.is_active === 'boolean') values = values.filter((record) => record.is_active === config.params.is_active)
      return response(config, page(values, config.params))
    }
    if (config.method === 'post') {
      const values = JSON.parse(config.data)
      const created = { ...base, ...values, id: 100, ...(kind === 'products' && { category_name: 'Dairy' }) }
      records[kind].push(created)
      return response(config, created, 201)
    }
    const index = records[kind].findIndex((record) => record.id === id)
    records[kind][index] = { ...records[kind][index], ...(config.method === 'delete' ? { is_active: false } : JSON.parse(config.data)) }
    return response(config, records[kind][index])
  }
})
afterEach(() => { apiClient.defaults.adapter = adapter; clients.forEach((client) => client.clear()); toast.dismiss(); vi.restoreAllMocks() })

describe('real catalog HTTP flows', () => {
  it('renders product data, string barcodes, PKR prices and real uninitialized inventory', async () => {
    renderApp()
    const row = (await screen.findByText('Milk 1 Liter')).closest('tr')
    expect(within(row).getByText('008964000001')).toBeInTheDocument()
    expect(within(row).getByText(/250\.00/)).toHaveTextContent(/Rs|PKR/)
    expect(within(row).getByText('Dairy')).toBeInTheDocument()
    expect(await within(row).findByText('Not initialized')).toBeInTheDocument()
    expect(within(row).getByRole('link', { name: 'View stock' })).toHaveAttribute('href', '/app/inventory?product_id=31')
    expect(requests.find((r) => r.url === '/api/products').headers.get('Authorization')).toBe('Bearer catalog-test-token')
    expect(requests.find((r) => r.url === '/api/products').params).not.toHaveProperty('store_id')
  })
  it('validates the Add Product form before making a write request', async () => {
    renderApp(); await openAddProduct()
    fireEvent.click(screen.getByRole('button', { name: 'Create product' }))
    expect(await screen.findByText('Name is required.')).toBeInTheDocument()
    expect(screen.getByText('SKU is required.')).toBeInTheDocument()
    expect(screen.getByText('Select a category.')).toBeInTheDocument()
    expect(requests.some((r) => r.method === 'post')).toBe(false)
  })
  it('creates a product with the real selected category, exact decimal strings and leading zeros', async () => {
    renderApp(); await openAddProduct(); fillProduct()
    fireEvent.click(screen.getByRole('button', { name: 'Create product' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(await screen.findByText('Yogurt')).toBeInTheDocument()
    const created = JSON.parse(requests.find((r) => r.method === 'post').data)
    expect(created).toEqual({ name: 'Yogurt', sku: 'YOGURT-01', barcode: '00012345', category_id: 11, purchase_price: '125.50', selling_price: '150.00', minimum_stock: '0.000', unit: 'pcs', description: null, is_active: true })
    expect(created).not.toHaveProperty('current_stock')
    expect(created).not.toHaveProperty('store_id')
    expect(await screen.findByText('Product created.')).toBeInTheDocument()
  })
  it('rejects a negative price and excess fractional digits without writing', async () => {
    renderApp(); await openAddProduct(); fillProduct()
    fireEvent.change(screen.getByLabelText('Purchase price (PKR) *'), { target: { value: '-1' } })
    fireEvent.change(screen.getByLabelText('Selling price (PKR) *'), { target: { value: '1.001' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create product' }))
    await waitFor(() => expect(screen.getAllByText(/Enter a nonnegative decimal with up to 2/)).toHaveLength(2))
    expect(requests.some((r) => r.method === 'post')).toBe(false)
  })
  it('edits a product selling price and refreshes its list from HTTP', async () => {
    renderApp(); await screen.findByText('Milk 1 Liter')
    fireEvent.click(screen.getByRole('button', { name: 'Edit Milk 1 Liter' }))
    await screen.findByLabelText('Selling price (PKR) *')
    fireEvent.change(screen.getByLabelText('Selling price (PKR) *'), { target: { value: '295.25' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(await screen.findByText(/295\.25/)).toBeInTheDocument()
    expect(JSON.parse(requests.find((r) => r.method === 'patch').data).selling_price).toBe('295.25')
  })
  it('waits for fresh record details before mounting an edit form after a cached view', async () => {
    renderApp(); await screen.findByText('Milk 1 Liter')
    fireEvent.click(screen.getByRole('button', { name: 'View Milk 1 Liter' }))
    await within(screen.getByRole('dialog')).findByText('10.000')
    fireEvent.click(screen.getByRole('button', { name: 'Close dialog' }))
    records.products[0] = { ...records.products[0], selling_price: '325.00', description: 'Changed by another administrator' }
    let finishEdit
    custom = (config) => config.url === '/api/products/31' && config.method === 'get' ? new Promise((resolve) => { finishEdit = () => resolve(response(config, records.products[0])) }) : undefined
    fireEvent.click(screen.getByRole('button', { name: 'Edit Milk 1 Liter' }))
    expect(await screen.findByText('Loading product…')).toBeInTheDocument()
    expect(screen.queryByLabelText('Selling price (PKR) *')).not.toBeInTheDocument()
    await waitFor(() => expect(finishEdit).toBeDefined())
    await act(async () => finishEdit())
    expect(await screen.findByLabelText('Selling price (PKR) *')).toHaveValue('325.00')
    expect(screen.getByLabelText('Description')).toHaveValue('Changed by another administrator')
    fireEvent.change(screen.getByLabelText('Product name *'), { target: { value: 'Milk 1 Liter Updated' } })
    custom = () => undefined
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    await screen.findByText('Milk 1 Liter Updated')
    expect(JSON.parse(requests.find((r) => r.method === 'patch').data)).toMatchObject({ selling_price: '325.00', description: 'Changed by another administrator' })
  })
  it('shows product details including minimum stock and timestamps without an editable current stock', async () => {
    renderApp(); await screen.findByText('Milk 1 Liter')
    screen.getByRole('button', { name: 'View Milk 1 Liter' }).focus()
    fireEvent.click(screen.getByRole('button', { name: 'View Milk 1 Liter' }))
    const dialog = await screen.findByRole('dialog', { name: 'Product details' })
    expect(await within(dialog).findByText('10.000')).toBeInTheDocument()
    expect(await within(dialog).findByText('Not initialized')).toBeInTheDocument()
    expect(within(dialog).getByRole('link', { name: 'View batches' })).toHaveAttribute('href', '/app/inventory/batches?product_id=31')
    expect(within(dialog).getByText('Created')).toBeInTheDocument()
    fireEvent.keyDown(document, { key: 'Escape' })
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'View Milk 1 Liter' })).toHaveFocus()
  })
  it('requires confirmation before soft deactivation and keeps the inactive record visible', async () => {
    renderApp(); await screen.findByText('Milk 1 Liter')
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Milk 1 Liter' }))
    await screen.findByRole('button', { name: 'Confirm deactivation' })
    expect(requests.some((r) => r.method === 'delete')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(requests.some((r) => r.method === 'delete')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Milk 1 Liter' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm deactivation' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(await screen.findByText('Inactive', { selector: 'span' })).toBeInTheDocument()
    expect(screen.getByText('Milk 1 Liter')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Deactivate Milk 1 Liter' })).toBeDisabled()
    expect(records.products).toHaveLength(1)
  })
  it('debounces search and sends only the final search to the server', async () => {
    renderApp(); await screen.findByText('Milk 1 Liter')
    const input = screen.getByLabelText('Search products')
    fireEvent.change(input, { target: { value: 'Mi' } }); fireEvent.change(input, { target: { value: 'Milk' } })
    await waitFor(() => expect(requests.some((r) => r.params?.search === 'Milk')).toBe(true))
    expect(requests.some((r) => r.params?.search === 'Mi')).toBe(false)
  })
  it('uses server pagination and resets the page when filters or sorting change', async () => {
    custom = (config) => config.url === '/api/products' ? response(config, { ...page([product], config.params), total: 22, total_pages: 2 }) : undefined
    renderApp(); await screen.findByText('Milk 1 Liter')
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(requests.some((r) => r.url === '/api/products' && r.params.page === 2)).toBe(true))
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'true' } })
    await waitFor(() => expect(requests.some((r) => r.params?.page === 1 && r.params?.is_active === true)).toBe(true))
    fireEvent.change(screen.getByLabelText('Category'), { target: { value: '11' } })
    await waitFor(() => expect(requests.some((r) => r.params?.category_id === 11)).toBe(true))
    fireEvent.change(screen.getByLabelText(/Sort by/), { target: { value: 'selling_price' } })
    fireEvent.change(screen.getByLabelText('Order'), { target: { value: 'desc' } })
    await waitFor(() => expect(requests.some((r) => r.params?.sort_by === 'selling_price' && r.params?.sort_order === 'desc')).toBe(true))
  })
  it('keeps a quickly selected second page when the initial empty search has not changed', async () => {
    custom = (config) => config.url === '/api/products' ? response(config, { ...page([product], config.params), total: 22, total_pages: 2 }) : undefined
    renderApp(); await screen.findByText('Milk 1 Liter')
    fireEvent.click(screen.getByRole('button', { name: 'Next page' }))
    await waitFor(() => expect(requests.some((r) => r.url === '/api/products' && r.params.page === 2)).toBe(true))
    await act(async () => new Promise((resolve) => window.setTimeout(resolve, 350)))
    expect(screen.getByText('Page 2 of 2 · 22 total')).toBeInTheDocument()
  })
  it('loads all active category option pages without silently dropping categories after 100', async () => {
    custom = (config) => config.url === '/api/categories' ? response(config, { items: config.params.page === 1 ? Array.from({ length: 100 }, (_, index) => ({ ...category, id: index + 100, name: `Category ${index}` })) : [{ ...category, id: 999, name: 'Last category' }], total: 101, total_pages: 2, page: config.params.page, page_size: 100 }) : undefined
    renderApp(); await screen.findByText('Milk 1 Liter')
    expect(await screen.findByRole('option', { name: 'Last category' })).toBeInTheDocument()
    expect(requests.some((r) => r.url === '/api/categories' && r.params.page === 2)).toBe(true)
  })
  it('keeps an existing inactive category understandable while editing unrelated fields', async () => {
    custom = (config) => config.url === '/api/categories' ? response(config, page([], config.params)) : undefined
    renderApp(); await screen.findByText('Milk 1 Liter')
    fireEvent.click(screen.getByRole('button', { name: 'Edit Milk 1 Liter' }))
    await screen.findByLabelText('Category *')
    expect(screen.getByLabelText('Category *')).toHaveValue('11')
    expect(screen.getByRole('option', { name: /Dairy \(inactive/ })).toBeInTheDocument()
  })
  it('offers inactive categories as filters while excluding them from new product selection', async () => {
    records.categories.push({ ...category, id: 12, name: 'Retired category', is_active: false })
    renderApp(); await openAddProduct()
    expect(within(screen.getByLabelText('Category')).getByRole('option', { name: 'Retired category (inactive)' })).toBeInTheDocument()
    expect(within(screen.getByLabelText('Category *')).queryByRole('option', { name: /Retired category/ })).not.toBeInTheDocument()
  })
  it('renders explicit loading and empty states from the API', async () => {
    let finish
    custom = (config) => config.url === '/api/products' ? new Promise((resolve) => { finish = () => resolve(response(config, page([], config.params))) }) : undefined
    renderApp()
    expect(await screen.findByText('Loading products…')).toBeInTheDocument()
    await act(async () => finish())
    expect(await screen.findByText('No products found')).toBeInTheDocument()
  })
  it('sanitizes API failures and supports retrying the list', async () => {
    custom = (config) => config.url === '/api/products' ? response(config, { detail: 'mysql password internal trace' }, 500) : undefined
    renderApp()
    expect(await screen.findByText('The service is temporarily unavailable. Please try again shortly.')).toBeInTheDocument()
    expect(screen.queryByText(/mysql password/)).not.toBeInTheDocument()
    custom = () => undefined
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('Milk 1 Liter')).toBeInTheDocument()
  })
  it('reports duplicate SKU conflicts safely and keeps entered values available', async () => {
    custom = (config) => config.method === 'post' ? response(config, { detail: 'Duplicate SKU' }, 409) : undefined
    renderApp(); await openAddProduct(); fillProduct()
    fireEvent.click(screen.getByRole('button', { name: 'Create product' }))
    const dialog = screen.getByRole('dialog')
    expect(await within(dialog).findByText('This SKU is already used in your store. Choose a different SKU.')).toBeInTheDocument()
    expect(screen.getByLabelText('Product name *')).toHaveValue(' Yogurt ')
  })
  it('does not publish a delayed create result or repopulate private caches after logout', async () => {
    let complete, signal
    custom = (config) => {
      if (config.method !== 'post') return undefined
      signal = config.signal; config.signal = undefined
      return new Promise((resolve) => { complete = () => resolve(response(config, { ...product, id: 99, name: 'Outdated create' }, 201)) })
    }
    const success = vi.spyOn(toast, 'success')
    const { client } = renderApp(); await openAddProduct(); fillProduct()
    fireEvent.click(screen.getByRole('button', { name: 'Create product' }))
    await waitFor(() => expect(complete).toBeDefined())
    fireEvent.click(screen.getAllByRole('button', { name: 'Log out' })[0])
    await screen.findByRole('heading', { name: 'Welcome back.' })
    expect(signal.aborted).toBe(true)
    await act(async () => complete())
    expect(success).not.toHaveBeenCalled()
    expect(client.getQueryCache().getAll()).toHaveLength(0)
    expect(screen.queryByText('Outdated create')).not.toBeInTheDocument()
  })
})

describe('categories, suppliers and dashboard', () => {
  it('lists and creates a category with trimmed values', async () => {
    renderApp('/app/categories'); await screen.findByText('Dairy')
    fireEvent.click(screen.getByRole('button', { name: 'Add category' }))
    fireEvent.change(screen.getByLabelText('Category name *'), { target: { value: ' Bakery ' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create category' }))
    expect(await screen.findByText('Bakery')).toBeInTheDocument()
    expect(JSON.parse(requests.find((r) => r.method === 'post').data)).toEqual({ name: 'Bakery', description: null, is_active: true })
  })
  it('edits a category description and status', async () => {
    renderApp('/app/categories'); await screen.findByText('Dairy')
    fireEvent.click(screen.getByRole('button', { name: 'Edit Dairy' }))
    await screen.findByLabelText('Description')
    fireEvent.change(screen.getByLabelText('Description'), { target: { value: 'Fresh dairy' } })
    fireEvent.change(screen.getByLabelText('Status', { selector: '#catalog-is_active' }), { target: { value: 'false' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save changes' }))
    expect(await screen.findByText('Fresh dairy')).toBeInTheDocument()
    expect(records.categories[0].is_active).toBe(false)
  })
  it('lists supplier contacts and shows supplier details', async () => {
    renderApp('/app/suppliers')
    expect(await screen.findByText('orders@example.test')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'View Fresh Supplies' }))
    const dialog = await screen.findByRole('dialog', { name: 'Supplier details' })
    expect(await within(dialog).findByText('Lahore, Pakistan')).toBeInTheDocument()
    expect(within(dialog).getByText('+923001234567')).toBeInTheDocument()
  })
  it('validates optional supplier email and international phone before creation', async () => {
    renderApp('/app/suppliers'); await screen.findByText('Fresh Supplies')
    fireEvent.click(screen.getByRole('button', { name: 'Add supplier' }))
    fireEvent.change(screen.getByLabelText('Supplier name *'), { target: { value: 'Reliable Supplies' } })
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: 'bad-email' } })
    fireEvent.change(screen.getByLabelText('Phone'), { target: { value: '123' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create supplier' }))
    expect(await screen.findByText('Enter a valid email address.')).toBeInTheDocument()
    expect(screen.getByText(/Enter a phone number with 7–20 digits/)).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Email'), { target: { value: '' } })
    fireEvent.change(screen.getByLabelText('Phone'), { target: { value: '+44 (20) 1234-5678' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create supplier' }))
    expect(await screen.findByText('Reliable Supplies')).toBeInTheDocument()
    expect(JSON.parse(requests.find((r) => r.method === 'post').data).email).toBeNull()
  })
  it('soft deactivates suppliers only after confirmation', async () => {
    renderApp('/app/suppliers'); await screen.findByText('Fresh Supplies')
    fireEvent.click(screen.getByRole('button', { name: 'Deactivate Fresh Supplies' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Confirm deactivation' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).not.toBeInTheDocument())
    expect(await screen.findByText('Inactive', { selector: 'span' })).toBeInTheDocument()
    expect(records.suppliers).toHaveLength(1)
  })
  it('loads actual dashboard summary counts and refreshes them after a catalog write', async () => {
    const { client } = renderApp('/app')
    const summary = await screen.findByRole('heading', { name: 'Your catalog at a glance' })
    await waitFor(() => expect(within(summary.parentElement.parentElement).getAllByText('1')).toHaveLength(3))
    fireEvent.click(screen.getByRole('link', { name: 'Products', exact: true }))
    await openAddProduct(); fillProduct()
    fireEvent.click(screen.getByRole('button', { name: 'Create product' }))
    await screen.findByText('Yogurt')
    expect(client.getQueryState(['dashboard', 1, 10, 'summary']).isInvalidated).toBe(true)
    fireEvent.click(screen.getByRole('link', { name: 'Dashboard', exact: true }))
    expect(await screen.findByText('2')).toBeInTheDocument()
    expect(requests.filter((r) => r.url === '/api/dashboard/summary')).toHaveLength(2)
  })
  it.each(['/app/products', '/app/categories', '/app/suppliers'])('blocks CASHIER management navigation and direct route %s', async (path) => {
    useAuthStore.getState().setSession(session('CASHIER'))
    renderApp(path)
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument()
    const nav = screen.getByRole('navigation', { name: 'Main navigation' })
    for (const name of ['Products', 'Categories', 'Suppliers', 'Users']) expect(within(nav).queryByRole('link', { name })).not.toBeInTheDocument()
    expect(requests.some((r) => /\/api\/(products|categories|suppliers)/.test(r.url))).toBe(false)
  })
  it('does not fetch admin summary metrics for CASHIER dashboard', async () => {
    useAuthStore.getState().setSession(session('CASHIER'))
    renderApp('/app')
    expect(await screen.findByRole('heading', { name: 'Welcome, Test.' })).toBeInTheDocument()
    expect(screen.queryByText('Your catalog at a glance')).not.toBeInTheDocument()
    expect(screen.getByText(/point of sale are planned for future phases/)).toBeInTheDocument()
    expect(requests.some((r) => r.url === '/api/dashboard/summary')).toBe(false)
  })
})
