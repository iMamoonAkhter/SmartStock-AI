import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { toast } from 'sonner'
import App from '../../App'
import { apiClient } from '../../api/client'
import { useAuthStore } from '../../store/useAuthStore'

vi.mock('recharts', () => ({ ResponsiveContainer: ({ children }) => <div>{children}</div>, LineChart: ({ children }) => <div>{children}</div>, CartesianGrid: () => null, XAxis: () => null, YAxis: () => null, Tooltip: () => null, Line: () => null }))
const store = { id: 10, name: 'Import Grocery', code: 'IMPORT', address: null, phone: null, timezone: 'Asia/Karachi', is_active: true }
const user = { id: 20, full_name: 'Import Admin', email: 'admin@example.test', is_active: true }
const identity = (role = 'ADMIN') => ({ user, store, role })
const session = (role = 'ADMIN', token = 'import-test-token') => ({ ...identity(role), access_token: token, expires_at: new Date(Date.now() + 1_800_000).toISOString() })
const fields = { products: { required: ['sku', 'name', 'category', 'selling_price'], optional: ['barcode', 'purchase_price', 'minimum_stock', 'unit', 'supplier', 'description'] }, suppliers: { required: ['name'], optional: ['phone', 'email', 'address'] }, sales: { required: ['date', 'invoice_number', 'line_number', 'quantity', 'unit_price'], optional: ['sku', 'barcode', 'discount', 'on_promotion'] } }
const limits = { max_bytes: 50 * 1024 * 1024, max_rows: 10000, max_columns: 100, max_cell_characters: 4000, formats: ['csv', 'xlsx'], date_formats: ['ISO', 'DMY'], fields }
const initial = { id: 71, store_id: 10, import_type: 'products', original_filename: 'products.csv', file_checksum: 'abc123', status: 'READY', source_system: 'store_export', total_rows: 1, valid_rows: 1, invalid_rows: 0, duplicate_rows: 0, unresolved_rows: 0, create_rows: 1, update_rows: 0, skipped_rows: 0, imported_rows: 0, created_at: '2026-11-01T08:00:00Z', confirmed_at: null, completed_at: null, error_summary: null, revision: 1, columns: ['sku', 'name', 'category', 'selling_price', 'barcode'], mapping: { sku: 'sku', name: 'name', category: 'category', selling_price: 'selling_price', barcode: 'barcode' }, existing_policy: 'skip', allow_partial: false, approved_categories: [], product_mappings: {}, rejected_rows: [], date_format: 'ISO', duplicate_of: null, partial: false, warnings: [] }
const validRow = { row_number: 2, original: { sku: 'MILK-001', name: 'Milk 1 Liter', barcode: '0000123', selling_price: '280' }, normalized: { sku: 'MILK-001', name: 'Milk 1 Liter', barcode: '0000123', selling_price: '280.00' }, status: 'valid', action: 'create', errors: [], unresolved_category: null, unresolved_product: null }
const milk = { id: 31, store_id: 10, name: 'Milk 1 Liter', sku: 'MILK-001', barcode: '0000123', category_id: 11, category_name: 'Dairy', description: null, purchase_price: '250.00', selling_price: '280.00', minimum_stock: '10.000', unit: 'pcs', is_active: true, created_at: initial.created_at, updated_at: initial.created_at }
let adapter, requests, clients, custom, record, rows, summary, historical, mappings
function response(config, data, status = 200) {
  const result = { config, data, status, statusText: String(status), headers: {} }
  return status >= 400 ? Promise.reject({ config, response: result, isAxiosError: true }) : Promise.resolve(result)
}
function page(items, params = {}) { return { items, page: params.page || 1, page_size: params.page_size || 20, total: items.length, total_pages: items.length ? 1 : 0 } }
function renderApp(path = '/app/imports') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 60_000 }, mutations: { retry: false } } })
  clients.push(client)
  return { client, ...render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></QueryClientProvider>) }
}
function saleRecord() {
  record = { ...record, import_type: 'sales', original_filename: 'sales.csv', columns: ['date', 'invoice_number', 'line_number', 'sku', 'quantity', 'unit_price'], mapping: { date: 'date', invoice_number: 'invoice_number', line_number: 'line_number', sku: 'sku', quantity: 'quantity', unit_price: 'unit_price' } }
}
async function detailReady() { await screen.findByRole('heading', { name: 'Review column mapping' }, { timeout: 10000 }); await screen.findByRole('table', { name: 'Import row preview' }) }
async function openConfirmation() {
  await detailReady()
  fireEvent.click(screen.getByLabelText('I reviewed this revision, the column mapping, row errors, and all skipped rows.'))
  fireEvent.click(screen.getByRole('button', { name: 'Confirm Import' }))
  return screen.findByRole('dialog', { name: 'Confirm this import?' })
}
function payload(action) { return JSON.parse(requests.findLast((request) => request.url === `/api/imports/71/${action}` && request.method === 'post').data) }
beforeEach(() => {
  adapter = apiClient.defaults.adapter; requests = []; clients = []; custom = () => undefined
  record = structuredClone(initial); rows = [structuredClone(validRow)]; mappings = []
  summary = { total_completed_imports: 0, last_import_at: null, historical_sales_records: 0, failed_imports: 0 }
  historical = { records: 0, units_sold: '0.000', total_sales: '0.00', daily: [] }
  useAuthStore.setState({ token: null, user: null, store: null, role: null, expiresAt: null, sessionVersion: 0, notice: null })
  useAuthStore.getState().setSession(session())
  apiClient.defaults.adapter = async (config) => {
    requests.push(config)
    const result = custom(config)
    if (result !== undefined) return result
    if (config.url === '/api/auth/me') return response(config, identity(useAuthStore.getState().role))
    if (config.url === '/api/imports/limits') return response(config, limits)
    if (config.url === '/api/imports/summary') return response(config, summary)
    if (config.url === '/api/historical-sales/summary') return response(config, historical)
    if (config.url === '/api/imports/mapping-templates') return response(config, page(mappings, config.params))
    if (config.url.startsWith('/api/imports/templates/')) return response(config, new Blob(['sku,name\nDEMO,Demonstration'], { type: 'text/csv' }))
    if (config.url === '/api/imports/upload') return response(config, record, 201)
    if (config.url === '/api/imports') return response(config, page([record], config.params))
    if (config.url === '/api/imports/71') return response(config, { ...record })
    if (config.url === '/api/imports/71/preview') return response(config, { ...page(rows.filter((row) => config.params.filter === 'all' || (config.params.filter === 'duplicates' ? row.status === 'duplicate' : row.status === config.params.filter)), config.params), import: record })
    if (config.url === '/api/imports/71/errors') return response(config, page(rows.flatMap((row) => row.errors.map((error) => ({ ...error, row_number: row.row_number }))), config.params))
    if (config.url === '/api/imports/71/mapping') {
      const values = JSON.parse(config.data)
      record = { ...record, ...values, mapping: values.columns, columns: record.columns, revision: record.revision + 1 }
      return response(config, record)
    }
    if (config.url === '/api/imports/71/confirm') { record = { ...record, status: 'COMPLETED', imported_rows: record.create_rows + record.update_rows, confirmed_at: '2026-11-01T09:00:00Z', completed_at: '2026-11-01T09:00:00Z', partial: record.allow_partial && record.invalid_rows > 0 }; return response(config, record) }
    if (config.url === '/api/imports/71/cancel') { record = { ...record, status: 'CANCELLED' }; return response(config, record) }
    if (config.url === '/api/products') return response(config, page([milk], config.params))
    if (config.url === '/api/dashboard/summary') return response(config, { active_products: 3, active_categories: 2, active_suppliers: 2 })
    if (config.url === '/api/inventory/summary') return response(config, { on_hand_units: '150.000', sellable_units: '145.000', expired_units: '5.000', low_stock_products: 1, out_of_stock_products: 0, expiring_batches: 2, expired_batches: 1, recently_received_units: '150.000', store_date: '2026-11-01', timezone: 'Asia/Karachi' })
    throw new Error(`Unexpected import test request: ${config.url}`)
  }
})
afterEach(() => { apiClient.defaults.adapter = adapter; clients.forEach((client) => client.clear()); toast.dismiss(); vi.restoreAllMocks(); vi.unstubAllGlobals() })

describe('administrator import upload and history', () => {
  it('renders real history and chooses an import type', async () => {
    renderApp()
    expect(await screen.findByRole('heading', { name: 'Data imports' }, { timeout: 10000 })).toBeInTheDocument()
    expect(await screen.findByRole('link', { name: 'Review import 71' })).toHaveAttribute('href', '/app/imports/71')
    fireEvent.change(screen.getByLabelText('Import type'), { target: { value: 'sales' } })
    expect(await screen.findByRole('heading', { name: 'Upload historical sales' })).toBeInTheDocument()
    expect(screen.getByText(/Historical sales are analytical records/)).toBeInTheDocument()
  })
  it('shows configured upload limits and rejects unsupported files without a request', async () => {
    renderApp('/app/imports/products')
    const input = await screen.findByLabelText('CSV or XLSX file *', {}, { timeout: 10000 })
    fireEvent.change(input, { target: { files: [new File(['exec'], 'malicious.exe')] } })
    expect(await screen.findByText(/Choose a CSV or XLSX file/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Upload for preview' }))
    expect(screen.getByText(/50 MiB, 10,000 rows/)).toBeInTheDocument()
    expect(requests.some((request) => request.url.endsWith('/upload'))).toBe(false)
  })
  it('validates missing selection and unsafe source identifiers', async () => {
    renderApp('/app/imports/suppliers')
    fireEvent.click(await screen.findByRole('button', { name: 'Upload for preview' }, { timeout: 10000 }))
    expect(await screen.findByText('Choose a nonempty CSV or XLSX file.')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Source system *'), { target: { value: '../other-store' } })
    fireEvent.click(screen.getByRole('button', { name: 'Upload for preview' }))
    expect(await screen.findByText('Use letters, numbers, dots, underscores or hyphens.')).toBeInTheDocument()
  })
  it.each(['csv', 'xlsx'])('uploads a selected %s through the authenticated shared API without a business commit', async (extension) => {
    renderApp('/app/imports/products')
    fireEvent.change(await screen.findByLabelText('CSV or XLSX file *', {}, { timeout: 10000 }), { target: { files: [new File(['sku,name\nMILK,Milk'], `products.${extension}`)] } })
    fireEvent.click(screen.getByRole('button', { name: 'Upload for preview' }))
    await detailReady()
    const upload = requests.find((request) => request.url.endsWith('/upload'))
    expect(upload.data.get('file').name).toBe(`products.${extension}`)
    expect(upload.data.get('import_type')).toBe('products')
    expect(upload.data.get('source_system')).toBe('store_export')
    expect(upload.headers.get('Authorization')).toBe('Bearer import-test-token')
    expect(requests.some((request) => /\/confirm$|\/inventory\//.test(request.url))).toBe(false)
  })
  it('downloads the actual API template with a demonstration filename', async () => {
    const create = vi.fn(() => 'blob:test'); const revoke = vi.fn()
    vi.stubGlobal('URL', class extends URL { static createObjectURL = create; static revokeObjectURL = revoke })
    const click = vi.spyOn(HTMLAnchorElement.prototype, 'click').mockImplementation(() => {})
    renderApp('/app/imports/suppliers')
    fireEvent.click(await screen.findByRole('button', { name: 'Download CSV template' }, { timeout: 10000 }))
    await waitFor(() => expect(create).toHaveBeenCalled())
    expect(requests.some((request) => request.url === '/api/imports/templates/suppliers' && request.responseType === 'blob')).toBe(true)
    expect(click.mock.instances[0].download).toBe('smartstock-suppliers-demonstration.csv')
    await waitFor(() => expect(revoke).toHaveBeenCalledWith('blob:test'))
  })
  it('shows safe upload failures and permits retry', async () => {
    custom = (config) => config.url.endsWith('/upload') ? response(config, { detail: 'private database path password' }, 422) : undefined
    renderApp('/app/imports/products')
    fireEvent.change(await screen.findByLabelText('CSV or XLSX file *', {}, { timeout: 10000 }), { target: { files: [new File(['name\nMilk'], 'products.csv')] } })
    fireEvent.click(screen.getByRole('button', { name: 'Upload for preview' }))
    expect(await screen.findByText(/The file or mapping was rejected/)).toBeInTheDocument()
    expect(screen.queryByText(/private database/)).not.toBeInTheDocument()
    custom = () => undefined
    fireEvent.click(screen.getByRole('button', { name: 'Upload for preview' }))
    await detailReady()
  })
  it('renders a repeat-upload warning with the saved prior import', async () => {
    record.duplicate_of = 71
    renderApp('/app/imports/71')
    expect(await screen.findByRole('link', { name: 'Review previous import #71' }, { timeout: 10000 })).toHaveAttribute('href', '/app/imports/71')
    expect(screen.getByText(/This identical file was uploaded before/)).toBeInTheDocument()
  })
  it('filters and paginates persisted import history', async () => {
    custom = (config) => config.url === '/api/imports' ? response(config, { ...page([record], config.params), total: 40, total_pages: 2 }) : undefined
    renderApp('/app/imports/history')
    await screen.findByText('Page 1 of 2 | 40 total', {}, { timeout: 10000 })
    fireEvent.click(screen.getByRole('button', { name: 'Next history page' }))
    await screen.findByText('Page 2 of 2 | 40 total')
    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'FAILED' } })
    await waitFor(() => expect(requests.filter((request) => request.url === '/api/imports').at(-1).params).toMatchObject({ page: 1, status: 'FAILED' }))
  })
})

describe('mapping, row validation and explicit confirmation', () => {
  it('renders original and normalized string barcodes, counts and server preview filters', async () => {
    renderApp('/app/imports/71'); await detailReady()
    const table = screen.getByRole('table', { name: 'Import row preview' })
    expect(within(table).getAllByText('0000123')).toHaveLength(2)
    expect(within(table).getByText('280.00')).toBeInTheDocument()
    expect(screen.getByText('Rows to create')).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Preview filter'), { target: { value: 'duplicates' } })
    expect(await screen.findByText('No rows match this preview filter.')).toBeInTheDocument()
    expect(requests.filter((request) => request.url.endsWith('/preview')).at(-1).params).toMatchObject({ page: 1, filter: 'duplicates' })
  })
  it('validates required mappings before sending them', async () => {
    record.mapping = {}; renderApp('/app/imports/71'); await detailReady()
    fireEvent.click(screen.getByRole('button', { name: 'Save mapping and validate preview' }))
    expect(await screen.findAllByText('Map this required field.')).toHaveLength(4)
    expect(requests.some((request) => request.method === 'post')).toBe(false)
  })
  it('blocks confirmation while the mapping has unsaved changes', async () => {
    renderApp('/app/imports/71'); await detailReady()
    fireEvent.click(screen.getByLabelText('I reviewed this revision, the column mapping, row errors, and all skipped rows.'))
    expect(screen.getByRole('button', { name: 'Confirm Import' })).toBeEnabled()
    fireEvent.change(screen.getByLabelText('Existing record policy'), { target: { value: 'update' } })
    expect(await screen.findByText(/Mapping changes are not saved/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Confirm Import' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Save mapping and validate preview' }))
    await screen.findByText(/Preview revision 2/)
    expect(screen.getByLabelText('I reviewed this revision, the column mapping, row errors, and all skipped rows.')).not.toBeChecked()
  })
  it('retains explicit unsaved category approvals across preview pagination', async () => {
    rows = [{ ...validRow, status: 'unresolved', unresolved_category: 'Dairy' }]
    custom = (config) => config.url.endsWith('/preview') ? response(config, { ...page(config.params.page === 2 ? [{ ...validRow, row_number: 22, unresolved_category: 'Bakery' }] : rows, config.params), import: record, total: 21, total_pages: 2 }) : undefined
    renderApp('/app/imports/71'); await detailReady()
    fireEvent.click(screen.getByLabelText('Create category: Dairy'))
    fireEvent.click(screen.getByRole('button', { name: 'Next preview page' }))
    await screen.findByLabelText('Create category: Bakery')
    expect(screen.getByLabelText('Create category: Dairy')).toBeChecked()
    fireEvent.click(screen.getByLabelText('Create category: Bakery'))
    fireEvent.click(screen.getByRole('button', { name: 'Save mapping and validate preview' }))
    await waitFor(() => expect(payload('mapping').approved_categories).toEqual(['Dairy', 'Bakery']))
  })
  it('saves explicitly reviewed mappings, update policy, partial policy and a store template', async () => {
    record.columns = ['Product Code', 'Product Name', 'Department', 'Sale Price']; record.mapping = {}
    renderApp('/app/imports/71'); await detailReady()
    for (const [label, value] of [['SKU *', 'Product Code'], ['Name *', 'Product Name'], ['Category *', 'Department'], ['Selling price *', 'Sale Price']]) fireEvent.change(screen.getByLabelText(label), { target: { value } })
    fireEvent.change(screen.getByLabelText('Existing record policy'), { target: { value: 'update' } })
    fireEvent.click(screen.getByLabelText('Allow partial import of valid rows only'))
    fireEvent.change(screen.getByLabelText('Save mapping as (optional)'), { target: { value: 'Counter export' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save mapping and validate preview' }))
    await waitFor(() => expect(payload('mapping')).toMatchObject({ columns: { sku: 'Product Code', name: 'Product Name', category: 'Department', selling_price: 'Sale Price' }, existing_policy: 'update', allow_partial: true, template_name: 'Counter export' }))
    expect(payload('mapping')).not.toHaveProperty('store_id')
    expect(await screen.findByText(/Partial policy enabled/)).toBeInTheDocument()
  })
  it('applies a saved current-store mapping without silently accepting unavailable columns', async () => {
    record.mapping = {}; mappings = [{ id: 4, name: 'Saved export', import_type: 'products', columns: { sku: 'sku', name: 'name', category: 'missing_header', selling_price: 'selling_price' }, date_format: 'ISO' }]
    renderApp('/app/imports/71'); await detailReady()
    await screen.findByRole('option', { name: 'Saved export' })
    fireEvent.change(screen.getByLabelText('Use a saved mapping'), { target: { value: '4' } })
    expect(screen.getByLabelText('SKU *')).toHaveValue('sku')
    expect(screen.getByLabelText('Category *')).toHaveValue('')
  })
  it('displays persisted row errors and requires explicit missing category approval', async () => {
    record.invalid_rows = 1; record.valid_rows = 0; record.unresolved_rows = 1
    rows = [{ ...validRow, status: 'unresolved', action: 'reject', unresolved_category: 'Dairy', errors: [{ field: 'category', code: 'missing_category', message: 'Category Dairy requires explicit approval.' }] }]
    renderApp('/app/imports/71'); await detailReady()
    expect(await screen.findByRole('table', { name: 'Import validation errors' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Confirm Import' })).toBeDisabled()
    expect(screen.getAllByText(/Category Dairy requires explicit approval/).length).toBeGreaterThan(0)
    fireEvent.click(screen.getByLabelText('Create category: Dairy'))
    fireEvent.click(screen.getByRole('button', { name: 'Save mapping and validate preview' }))
    await waitFor(() => expect(payload('mapping').approved_categories).toEqual(['Dairy']))
  })
  it('maps unknown sales products to a selected existing store product', async () => {
    saleRecord(); record.invalid_rows = 1; record.valid_rows = 0; record.unresolved_rows = 1
    rows = [{ ...validRow, status: 'unresolved', action: 'reject', unresolved_product: 'UNKNOWN-001', errors: [{ field: 'sku', code: 'unknown_product', message: 'Unknown SKU in this store.' }] }]
    renderApp('/app/imports/71'); await detailReady()
    await screen.findByRole('option', { name: 'Milk 1 Liter | MILK-001' })
    fireEvent.change(screen.getByLabelText('Map product for row 2'), { target: { value: '31' } })
    fireEvent.change(screen.getByLabelText('Accepted sale date format'), { target: { value: 'DMY' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save mapping and validate preview' }))
    await waitFor(() => expect(payload('mapping')).toMatchObject({ product_mappings: { 2: 31 }, date_format: 'DMY', allow_partial: false }))
    expect(screen.queryByLabelText('Allow partial import of valid rows only')).not.toBeInTheDocument()
  })
  it('supports explicitly rejected sales rows while retaining the policy in the request', async () => {
    saleRecord(); renderApp('/app/imports/71'); await detailReady()
    fireEvent.click(screen.getByLabelText('Exclude row 2'))
    fireEvent.click(screen.getByRole('button', { name: 'Save mapping and validate preview' }))
    await waitFor(() => expect(payload('mapping').rejected_rows).toEqual([2]))
  })
  it('requires review and a separate confirmation dialog before committing the saved revision', async () => {
    renderApp('/app/imports/71'); await detailReady()
    expect(screen.getByRole('button', { name: 'Confirm Import' })).toBeDisabled()
    await openConfirmation()
    expect(requests.some((request) => request.url.endsWith('/confirm'))).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Commit approved records' }))
    expect(await screen.findByRole('heading', { name: 'Import completed' })).toBeInTheDocument()
    expect(payload('confirm')).toEqual({ revision: 1 })
    expect(screen.getByText(/1 of 1 source rows imported/)).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Confirm Import' })).not.toBeInTheDocument()
    expect(requests.some((request) => request.url.startsWith('/api/inventory/'))).toBe(false)
  })
  it('marks a partial result visibly rather than reporting all rows successful', async () => {
    record.allow_partial = true; record.total_rows = 2; record.invalid_rows = 1
    renderApp('/app/imports/71'); await openConfirmation()
    fireEvent.click(screen.getByRole('button', { name: 'Commit approved records' }))
    expect(await screen.findByRole('heading', { name: 'Partial import completed' })).toBeInTheDocument()
    expect(screen.getByText(/1 of 2 source rows imported; 0 skipped; 1 invalid/)).toBeInTheDocument()
  })
  it('cancels only after explicit confirmation without a business commit', async () => {
    renderApp('/app/imports/71'); await detailReady()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel import' }))
    expect(requests.some((request) => request.url.endsWith('/cancel'))).toBe(false)
    fireEvent.click(await screen.findByRole('button', { name: 'Cancel saved import' }))
    expect(await screen.findByText('Import cancelled. Business records were not changed.')).toBeInTheDocument()
    expect(requests.some((request) => request.url.endsWith('/confirm'))).toBe(false)
  })
  it('replays the identical confirmation revision after an uncertain failure', async () => {
    let first = true
    custom = (config) => config.url.endsWith('/confirm') && first ? (first = false, response(config, { detail: 'private' }, 503)) : undefined
    renderApp('/app/imports/71'); await openConfirmation()
    fireEvent.click(screen.getByRole('button', { name: 'Commit approved records' }))
    expect(await screen.findByRole('button', { name: 'Retry same confirmation' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save mapping and validate preview' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Cancel import' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Retry same confirmation' }))
    await screen.findByRole('heading', { name: 'Import completed' })
    expect(requests.filter((request) => request.url.endsWith('/confirm')).map((request) => JSON.parse(request.data))).toEqual([{ revision: 1 }, { revision: 1 }])
  })
  it('never commits a newer unreviewed revision when the saved preview changes with the dialog open', async () => {
    const { client } = renderApp('/app/imports/71'); await openConfirmation()
    record = { ...record, revision: 2, create_rows: 2, total_rows: 2 }
    await act(async () => client.invalidateQueries({ queryKey: ['imports', useAuthStore.getState().sessionVersion, 10, 71, 'detail'] }))
    expect(await screen.findByText(/The saved preview changed while this dialog was open/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Commit approved records' })).toBeDisabled()
    fireEvent.click(screen.getByRole('button', { name: 'Commit approved records' }))
    expect(requests.some((request) => request.url.endsWith('/confirm'))).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Keep reviewing' }))
    expect(screen.getByRole('button', { name: 'Confirm Import' })).toBeDisabled()
  })
  it('refreshes after a changed-preview conflict and requires another review', async () => {
    custom = (config) => config.url.endsWith('/confirm') ? (record = { ...record, revision: 2 }, response(config, { detail: 'stale preview' }, 409)) : undefined
    renderApp('/app/imports/71'); await openConfirmation()
    fireEvent.click(screen.getByRole('button', { name: 'Commit approved records' }))
    expect(await screen.findByText(/Preview revision 2/)).toBeInTheDocument()
    expect(screen.getByLabelText('I reviewed this revision, the column mapping, row errors, and all skipped rows.')).not.toBeChecked()
    expect(screen.getByRole('button', { name: 'Confirm Import' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: 'Retry same confirmation' })).not.toBeInTheDocument()
  })
  it('shows safe read failures and retries a foreign or unavailable import without exposing contents', async () => {
    custom = (config) => config.url === '/api/imports/71' ? response(config, { original_filename: 'other-store-private.csv' }, 404) : undefined
    renderApp('/app/imports/71')
    expect(await screen.findByText('This import is unavailable in your store.', {}, { timeout: 10000 })).toBeInTheDocument()
    expect(screen.queryByText('other-store-private.csv')).not.toBeInTheDocument()
    custom = () => undefined; fireEvent.click(screen.getByRole('button', { name: 'Retry import' })); await detailReady()
  })
  it('does not repeat mutations on opening a persisted completed import', async () => {
    record.status = 'COMPLETED'; record.imported_rows = 1; record.completed_at = record.created_at
    renderApp('/app/imports/71')
    expect(await screen.findByRole('heading', { name: 'Import completed' }, { timeout: 10000 })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Review column mapping' })).not.toBeInTheDocument()
    expect(requests.every((request) => request.method === 'get')).toBe(true)
  })
})

describe('roles, sessions and real dashboard aggregates', () => {
  it.each(['/app/imports', '/app/imports/products', '/app/imports/suppliers', '/app/imports/sales', '/app/imports/history', '/app/imports/71'])('rejects cashier route %s before fetching import contents', async (path) => {
    useAuthStore.getState().setSession(session('CASHIER'))
    renderApp(path)
    expect(await screen.findByRole('heading', { name: 'Access denied' }, { timeout: 10000 })).toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Data Imports' })).not.toBeInTheDocument()
    expect(requests.some((request) => request.url.startsWith('/api/imports'))).toBe(false)
  })
  it('does not announce or cache an old upload result after logout', async () => {
    let finish
    custom = (config) => config.url.endsWith('/upload') ? new Promise((resolve) => { finish = () => resolve(response(config, record)) }) : undefined
    const { client } = renderApp('/app/imports/products')
    fireEvent.change(await screen.findByLabelText('CSV or XLSX file *', {}, { timeout: 10000 }), { target: { files: [new File(['name\nMilk'], 'products.csv')] } })
    const success = vi.spyOn(toast, 'success')
    fireEvent.click(screen.getByRole('button', { name: 'Upload for preview' }))
    await waitFor(() => expect(finish).toBeDefined())
    act(() => useAuthStore.getState().clearSession())
    await screen.findByRole('heading', { name: 'Welcome back.' })
    await act(async () => finish())
    expect(success).not.toHaveBeenCalled()
    expect(client.getQueryCache().getAll()).toHaveLength(0)
  })
  it('preserves catalog/inventory metrics and renders actual import aggregate values with a clear empty state', async () => {
    summary = { total_completed_imports: 7, last_import_at: '2026-11-01T08:00:00Z', historical_sales_records: 34, failed_imports: 2 }
    renderApp('/app')
    await screen.findByRole('heading', { name: 'Imported data at a glance' }, { timeout: 10000 })
    for (const [label, value] of [['Completed imports', '7'], ['Historical sales records', '34'], ['Import failures requiring attention', '2']]) expect((await screen.findByText(label)).parentElement).toHaveTextContent(value)
    expect(await screen.findByText('No imported historical sales yet')).toBeInTheDocument()
    expect(screen.getByText('Active products')).toBeInTheDocument()
    expect(screen.getByText('Units received (7 days)')).toBeInTheDocument()
    expect(screen.queryByRole('img', { name: /Line chart/ })).not.toBeInTheDocument()
  })
  it('charts only observed real daily aggregates without fabricated dates or forecasts', async () => {
    historical = { records: 3, units_sold: '6.500', total_sales: '1800.00', daily: [{ date: '2026-01-01', units_sold: '2.500', total_sales: '700.00', records: 1 }, { date: '2026-01-03', units_sold: '4.000', total_sales: '1100.00', records: 2 }] }
    renderApp('/app')
    expect(await screen.findByRole('img', { name: 'Line chart of units sold on observed historical dates' }, { timeout: 10000 })).toBeInTheDocument()
    const table = screen.getByRole('table', { name: 'Observed historical daily sales' })
    expect(within(table).getByText('2026-01-01')).toBeInTheDocument()
    expect(within(table).getByText('2.5')).toBeInTheDocument()
    expect(within(table).queryByText('2026-01-02')).not.toBeInTheDocument()
  })
  it('never requests administrator import metrics for cashiers', async () => {
    useAuthStore.getState().setSession(session('CASHIER'))
    renderApp('/app')
    await screen.findByRole('heading', { name: 'Welcome, Import.' }, { timeout: 10000 })
    expect(requests.some((request) => request.url.startsWith('/api/imports') || request.url.startsWith('/api/historical-sales'))).toBe(false)
  })
})
