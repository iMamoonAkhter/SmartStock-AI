import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../../App'
import { apiClient } from '../../api/client'
import { submitForecastOperation } from '../../api/forecasts'
import { useAuthStore } from '../../store/useAuthStore'
import { useForecastIntents } from '../../store/useForecastIntents'

vi.mock('recharts', () => ({ ResponsiveContainer: ({ children }) => <div>{children}</div>, LineChart: ({ children, data }) => <div data-testid="forecast-chart" data-values={JSON.stringify(data)}>{children}</div>, CartesianGrid: () => null, XAxis: () => null, YAxis: () => null, Tooltip: () => null, Line: () => null }))
const store = { id: 10, name: 'Isolated Forecast Test Store', code: 'FORECAST-TEST', address: null, phone: null, timezone: 'Asia/Karachi', is_active: true }
const user = { id: 20, full_name: 'Forecast Test Admin', email: 'forecast@example.test', is_active: true }
const session = (role = 'ADMIN', token = 'forecast-token') => ({ user, store, role, access_token: token, expires_at: new Date(Date.now() + 1_800_000).toISOString() })
const releaseFixture = { id: 51, source_version_id: 31, source_run_id: 71, selected_candidate: 'seasonal_naive_7', status: 'READY', horizon: 7, training_cutoff: '2026-11-01', as_of: '2026-11-02T10:00:00Z', dataset_fingerprint: 'history-sha256', catalog_fingerprint: 'catalog-sha256', qa: { passed: true, selected_validation_mae: 0.25, selected_test_bias: 0.125, selection: 'validation only' }, warnings: ['Observed sales may understate demand during stockouts.'], error_summary: null, stage_history: [], created_at: '2026-11-02T10:00:00Z', completed_at: '2026-11-02T10:01:00Z', activated_at: null, can_activate: true, is_stale: false }
const product = { product_id: 5, product_name: 'Verification Rice', sku: 'VERIFY-RICE', unit: 'kg', predicted_quantity: '7.875' }
const forecastFixture = { id: 81, release_id: 51, status: 'COMPLETED', horizon: 7, as_of: '2026-11-02T10:02:00Z', fully_observed_through: '2026-11-01', forecast_from: '2026-11-02', forecast_through: '2026-11-08', dataset_fingerprint: 'history-sha256', created_at: '2026-11-02T10:02:00Z', warnings: ['Synthetic verification estimates are not client accuracy evidence.'], qa: { signed_bias: 0.125 }, products: [product], release: { training_cutoff: '2026-11-01', selected_candidate: 'seasonal_naive_7' } }
const eligibilityFixture = { status: 'READY', can_generate: true, reason: 'Complete current-store history and a verified active release are available.', horizon: 7, supported_horizons: [7], store_local_date: '2026-11-02', fully_observed_through: '2026-11-01', last_observed_date: '2026-11-01', history_fingerprint: 'history-sha256', catalog_fingerprint: 'catalog-sha256', attestation_required: true, products: [{ ...product, eligible: true, reason: 'Contiguous observed history.', observations: 120, last_date: '2026-11-01', missing_days: 0 }], warnings: ['Unknown days are not zero sales.'], active_release: { ...releaseFixture, status: 'ACTIVE', can_activate: false, activated_at: '2026-11-02T10:01:30Z' }, policy: { freshness_max_days: 1, complete_cutoff_rule: 'store-local yesterday' } }
const modelFixture = { id: 31, run_id: 71, dataset_type: 'store_history', provenance_label: 'CURRENT STORE HISTORICAL SALES', format: 'xgboost-json', artifact_reference: 'stores/10/71/model.json', artifact_checksum: 'b'.repeat(64), activation_state: 'EXPERIMENTAL_NOT_ACTIVATED', features: ['day_of_week', 'lag_1'], selected_candidate: 'seasonal_naive_7', hyperparameters: {}, metrics: { validation: { seasonal_naive_7: { mae: 0.25, bias: 0.125 } } }, created_at: releaseFixture.created_at }
const assessmentFixture = { id: 91, forecast_id: 81, product_id: 5, product_name: product.product_name, sku: product.sku, as_of: '2026-11-02T10:05:00Z', status: 'INSUFFICIENT_INPUTS', reasons: ['Missing lead time, review period, safety stock and unit step.'], assumptions: { lead_time_days: null, review_period_days: null, safety_stock: null, unit_step: null }, stock: { inventory_initialized: false }, coverage_days: null, forecast_quantity: null, projected_expiry_loss: null, coverage_gap: null, suggested_quantity: null, daily: [], warnings: ['Needs manual review.'] }
const stock = { product_id: 5, product_name: product.product_name, sku: product.sku, category_id: 2, category_name: 'Verification grocery', unit: 'kg', is_active: true, minimum_stock: '0.000', on_hand_stock: '0.000', expired_stock: '0.000', sellable_stock: '0.000', batch_count: 0, inventory_initialized: false, status: 'NOT_INITIALIZED', is_low_stock: false, is_out_of_stock: false }
let requests, adapter, clients, custom, eligibility, release, forecasts, assessments, model
function response(config, data, status = 200) { const result = { config, data, status, statusText: String(status), headers: {} }; return status >= 400 ? Promise.reject({ config, response: result, isAxiosError: true }) : Promise.resolve(result) }
function page(items, params = {}) { return { items, page: params.page || 1, page_size: params.page_size || 20, total: items.length, total_pages: items.length ? 1 : 0 } }
function renderApp(path = '/app/forecasts') { const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 60_000 }, mutations: { retry: false } } }); clients.push(client); return { client, ...render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></QueryClientProvider>) } }
const posts = (url) => requests.filter((item) => item.method === 'post' && (!url || item.url === url))
const payloads = (url) => posts(url).map((item) => JSON.parse(item.data))
async function reviewGeneration() { renderApp(); const button = await screen.findByRole('button', { name: 'Review seven-day forecast' }, { timeout: 10000 }); fireEvent.click(screen.getByRole('checkbox', { name: /verified this is a complete store-local/ })); await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button); return screen.findByRole('dialog', { name: 'Generate these seven dated estimates?' }) }
async function openRelease() { renderApp('/app/ml/models'); fireEvent.click(await screen.findByRole('button', { name: 'Review release #51' }, { timeout: 10000 })); return screen.findByRole('heading', { name: 'Deployment release #51' }) }
async function reviewActivation() { await openRelease(); fireEvent.change(screen.getByLabelText('Administrator review reason (at least 8 characters)'), { target: { value: 'Reviewed signed bias and complete store history.' } }); fireEvent.click(screen.getByRole('checkbox', { name: /reviewed this store release/ })); fireEvent.click(screen.getByRole('button', { name: 'Review activation' })); return screen.findByRole('dialog', { name: 'Activate this reviewed store release?' }) }
async function openAssessment() { renderApp('/app/reorder?forecast_id=81&product_id=5'); return screen.findByRole('button', { name: 'Review coverage assessment' }, { timeout: 10000 }) }
beforeEach(() => {
  requests = []; clients = []; custom = () => undefined; adapter = apiClient.defaults.adapter
  eligibility = structuredClone(eligibilityFixture); release = structuredClone(releaseFixture); forecasts = [structuredClone(forecastFixture)]; assessments = []; model = structuredClone(modelFixture)
  useAuthStore.setState({ token: null, user: null, store: null, role: null, expiresAt: null, sessionVersion: 0, notice: null }); useAuthStore.getState().setSession(session()); useForecastIntents.getState().clearAll()
  apiClient.defaults.adapter = async (config) => {
    requests.push(config); const result = custom(config); if (result !== undefined) return result
    if (config.url === '/api/auth/me') return response(config, { user: useAuthStore.getState().user, store: useAuthStore.getState().store, role: useAuthStore.getState().role })
    if (config.url === '/api/forecasts/eligibility') return response(config, eligibility)
    if (config.url === '/api/ml/models/active') return response(config, { active_release: eligibility.active_release })
    if (config.url === '/api/ml/models') return response(config, page([model], config.params))
    if (config.url === '/api/ml/models/31') return response(config, model)
    if (config.url === '/api/ml/models/31/release') return response(config, release, 202)
    if (config.url === '/api/ml/releases') return response(config, page([release], config.params))
    if (config.url === '/api/ml/releases/51') return response(config, release)
    if (config.url === '/api/ml/releases/51/activate') { release = { ...release, status: 'ACTIVE', can_activate: false }; eligibility.active_release = release; return response(config, release) }
    if (config.url === '/api/ml/releases/51/deactivate') { release = { ...release, status: 'INACTIVE', can_activate: true }; eligibility.active_release = null; return response(config, release) }
    if (config.url === '/api/forecasts/generate') return response(config, forecastFixture, 201)
    if (config.url === '/api/forecasts') return response(config, page(forecasts, config.params))
    if (config.url === '/api/forecasts/81') return response(config, forecastFixture)
    if (config.url === '/api/forecasts/81/points') return response(config, page(Array.from({ length: 7 }, (_, day) => ({ product_id: 5, product_name: product.product_name, sku: product.sku, forecast_date: `2026-11-0${day + 2}`, predicted_quantity: '1.125', qa_flags: ['Observed-sales estimate'] })), config.params))
    if (config.url === '/api/inventory/products/5/stock') return response(config, stock)
    if (config.url === '/api/reorder/assessments' && config.method === 'post') { assessments = [assessmentFixture]; return response(config, assessmentFixture, 201) }
    if (config.url === '/api/reorder/assessments') return response(config, page(assessments, config.params))
    if (config.url === '/api/reorder/assessments/91') return response(config, assessments[0] || assessmentFixture)
    throw new Error(`Unexpected forecast test request: ${config.method} ${config.url}`)
  }
})
afterEach(() => { apiClient.defaults.adapter = adapter; clients.forEach((client) => client.clear()); vi.restoreAllMocks() })

describe('honest store readiness and supported horizons', () => {
  it('keeps an empty store ineligible with genuine import guidance and no prediction numbers', async () => {
    eligibility = { ...eligibility, status: 'INELIGIBLE', can_generate: false, reason: 'The original store has no imported sales history.', history_fingerprint: null, last_observed_date: null, fully_observed_through: null, products: [], active_release: null }; forecasts = []
    renderApp(); expect(await screen.findByText(eligibility.reason, {}, { timeout: 10000 })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Import genuine store sales' })).toHaveAttribute('href', '/app/imports/sales')
    expect(screen.getByRole('button', { name: 'Review seven-day forecast' })).toBeDisabled()
    expect(await screen.findByText(/No predicted values are fabricated/)).toBeInTheDocument(); expect(posts()).toHaveLength(0)
    expect(screen.queryByTestId('forecast-chart')).not.toBeInTheDocument()
  })
  it('shows a real active release, cutoff and disabled future horizons', async () => {
    renderApp(); await screen.findByText('Complete current-store history and a verified active release are available.', {}, { timeout: 10000 })
    expect(screen.getByRole('option', { name: '14 days / coming later' })).toBeDisabled(); expect(screen.getByRole('option', { name: '30 days / coming later' })).toBeDisabled()
    expect(screen.getByText('Release #51')).toBeInTheDocument(); expect(screen.getAllByText('2026-11-01').length).toBeGreaterThan(0)
    expect(screen.getByRole('button', { name: 'Review seven-day forecast' })).toBeDisabled()
  })
  it('does not enable stale or missing-day history', async () => {
    eligibility.status = 'STALE'; eligibility.can_generate = false; eligibility.reason = 'Sales export is stale and contains unknown dates.'; eligibility.products[0].eligible = false; eligibility.products[0].missing_days = 2
    renderApp(); expect(await screen.findByText(eligibility.reason, {}, { timeout: 10000 })).toBeInTheDocument(); expect(screen.getByRole('button', { name: 'Review seven-day forecast' })).toBeDisabled(); expect(screen.getByText('Insufficient data')).toBeInTheDocument()
  })
  it('keeps missing-day coverage unknown for a product with no observations', async () => {
    eligibility.can_generate = false; eligibility.products[0] = { ...eligibility.products[0], eligible: false, observations: 0, last_date: null, missing_days: null }
    renderApp(); expect(await screen.findByText('Unknown / no history', {}, { timeout: 10000 })).toBeInTheDocument(); expect(screen.queryByText(/unexpected response/)).not.toBeInTheDocument(); expect(screen.getByRole('button', { name: 'Review seven-day forecast' })).toBeDisabled()
  })
  it('keeps loading readiness unknown until a real HTTP response arrives', async () => {
    custom = (config) => config.url === '/api/forecasts/eligibility' ? new Promise(() => {}) : undefined
    renderApp(); expect(await screen.findByText(/Checking genuine store data/, {}, { timeout: 10000 })).toBeInTheDocument(); expect(screen.queryByText('READY')).not.toBeInTheDocument()
  })
  it.each([403, 503])('sanitizes readiness failure %s and retries real data', async (status) => {
    custom = (config) => config.url === '/api/forecasts/eligibility' ? response(config, { detail: 'private/model/path traceback JWT' }, status) : undefined
    renderApp(); expect(await screen.findByRole('alert', {}, { timeout: 10000 })).toBeInTheDocument(); expect(screen.queryByText(/private\/model/)).not.toBeInTheDocument()
    custom = () => undefined; fireEvent.click(screen.getByRole('button', { name: 'Retry store readiness' })); await screen.findByText(eligibility.reason)
  })
  it('rejects malformed quantities rather than displaying fabricated forecast values', async () => {
    custom = (config) => config.url === '/api/forecasts/81' ? response(config, { ...forecastFixture, products: [{ ...product, predicted_quantity: -5 }] }) : undefined
    renderApp('/app/forecasts/81'); expect(await screen.findByRole('alert', {}, { timeout: 10000 })).toHaveTextContent('unexpected response'); expect(screen.queryByTestId('forecast-chart')).not.toBeInTheDocument()
  })
})

describe('reviewed immutable seven-day generation', () => {
  it('requires full-day attestation and a second confirmation with an exact UUID intent', async () => {
    const dialog = await reviewGeneration(); expect(posts()).toHaveLength(0)
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm seven-day forecast' }))
    await screen.findByRole('heading', { name: 'Forecast #81' }, { timeout: 10000 })
    expect(payloads('/api/forecasts/generate')[0]).toEqual({ release_id: 51, horizon: 7, as_of: expect.stringMatching(/Z$/), fully_observed_through: '2026-11-01', data_fingerprint: 'history-sha256', request_key: expect.stringMatching(/^[a-f0-9-]{36}$/) })
    expect(posts()[0].headers.get('Authorization')).toBe('Bearer forecast-token')
    expect(Object.keys(useForecastIntents.getState().intents)).toHaveLength(0)
  })
  it('canceling review makes no generation request', async () => {
    const dialog = await reviewGeneration(); fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' })); expect(posts()).toHaveLength(0); expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
  it('retries the identical timestamp, fingerprint, cutoff and key after timeout', async () => {
    custom = (config) => config.method === 'post' ? Promise.reject({ config, code: 'ECONNABORTED' }) : undefined
    const dialog = await reviewGeneration(); fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm seven-day forecast' }))
    const retry = await screen.findByRole('button', { name: 'Retry identical request' }); const first = payloads('/api/forecasts/generate')[0]
    expect(screen.getByLabelText('Last fully observed sales date')).toBeDisabled()
    custom = () => undefined; fireEvent.click(retry); await screen.findByRole('heading', { name: 'Forecast #81' }); expect(payloads('/api/forecasts/generate')).toEqual([first, first])
  })
  it('retains one uncertain generation intent when navigating away and returning', async () => {
    custom = (config) => config.method === 'post' ? Promise.reject({ config, code: 'ECONNABORTED' }) : undefined
    const dialog = await reviewGeneration(); fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm seven-day forecast' })); await screen.findByRole('button', { name: 'Retry identical request' }); const first = payloads('/api/forecasts/generate')[0]
    fireEvent.click(screen.getByRole('link', { name: 'Model releases' })); await screen.findByRole('heading', { name: 'Model versions' }); eligibility.fully_observed_through = '2026-11-02'; eligibility.history_fingerprint = 'new-history-after-export'; fireEvent.click(screen.getByRole('link', { name: 'Store Forecasts' }))
    expect(await screen.findByRole('button', { name: 'Retry identical request' })).toBeInTheDocument(); expect(Object.values(useForecastIntents.getState().intents)[0].payload).toEqual(first); expect(screen.getByLabelText('Last fully observed sales date')).toHaveValue('2026-11-01'); expect(screen.getByRole('checkbox', { name: /verified this is a complete/ })).toBeChecked(); expect(posts('/api/forecasts/generate')).toHaveLength(1)
  })
  it('blocks a reviewed generation when the source fingerprint changes', async () => {
    const { client } = renderApp(); const button = await screen.findByRole('button', { name: 'Review seven-day forecast' }, { timeout: 10000 }); fireEvent.click(screen.getByRole('checkbox', { name: /verified this is a complete/ })); fireEvent.click(button); await screen.findByRole('dialog')
    eligibility.history_fingerprint = 'new-history'
    await act(async () => client.invalidateQueries({ queryKey: ['forecasts', 1, 10, 'eligibility'] }))
    expect(await screen.findByText(/reviewed readiness or model changed/)).toBeInTheDocument(); expect(screen.getByRole('button', { name: 'Confirm seven-day forecast' })).toBeDisabled(); expect(posts()).toHaveLength(0)
  })
  it.each([409, 422])('handles definite generation rejection %s without exposing private details', async (status) => {
    custom = (config) => config.method === 'post' ? response(config, { detail: 'private SQL stack' }, status) : undefined
    const dialog = await reviewGeneration(); fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm seven-day forecast' })); expect(await screen.findByRole('alert')).toBeInTheDocument(); expect(screen.queryByText(/private SQL/)).not.toBeInTheDocument(); expect(useForecastIntents.getState().intents).toEqual({})
  })
  it('uses persisted seven dates, exact fractional transport and accessible points', async () => {
    renderApp('/app/forecasts/81'); const table = await screen.findByRole('table', { name: 'Accessible daily forecast quantities' }, { timeout: 10000 })
    expect(within(table).getAllByRole('row')).toHaveLength(8); expect(within(table).getByText('2026-11-08')).toBeInTheDocument(); expect(within(table).getAllByText('1.125 kg')).toHaveLength(7)
    const chart = JSON.parse(screen.getByTestId('forecast-chart').getAttribute('data-values')); expect(chart.map((point) => point.date)).toEqual(Array.from({ length: 7 }, (_, day) => `2026-11-0${day + 2}`)); expect(chart.every((point) => point.predicted === 1.125)).toBe(true)
    expect(await screen.findByText('Uninitialized stock / unknown balance')).toBeInTheDocument(); expect(screen.getByText('7.875 kg')).toBeInTheDocument()
  })
  it('distinguishes initialized zero sellable stock from an unknown balance', async () => {
    custom = (config) => config.url === '/api/inventory/products/5/stock' ? response(config, { ...stock, inventory_initialized: true, on_hand_stock: '10.000', expired_stock: '10.000', status: 'OUT_OF_STOCK', is_out_of_stock: true }) : undefined
    renderApp('/app/forecasts/81'); expect(await screen.findByText('0 kg sellable now', {}, { timeout: 10000 })).toBeInTheDocument(); expect(screen.getByText('Physical 10; expired 10')).toBeInTheDocument(); expect(screen.queryByText('Uninitialized stock / unknown balance')).not.toBeInTheDocument()
  })
  it('does not request malformed forecast IDs', async () => {
    renderApp('/app/forecasts/invalid'); expect(await screen.findByRole('alert', {}, { timeout: 10000 })).toHaveTextContent('identifier is invalid'); expect(requests.some((request) => request.url.startsWith('/api/forecasts/'))).toBe(false)
  })
  it('shows a foreign forecast as unavailable without leaking metadata', async () => {
    custom = (config) => config.url === '/api/forecasts/999' ? response(config, { detail: 'another-store-details' }, 404) : undefined
    renderApp('/app/forecasts/999'); expect(await screen.findByRole('alert', {}, { timeout: 10000 })).toHaveTextContent('unavailable in your current store'); expect(screen.queryByText('another-store-details')).not.toBeInTheDocument()
  })
})

describe('separate model refit and audited activation review', () => {
  it('shows public historical family/2017 metadata with no store release action', async () => {
    model.dataset_type = 'favorita'; model.provenance_label = 'PUBLIC FAVORITA BENCHMARK / DEVELOPMENT SUBSET'
    renderApp('/app/ml/models'); fireEvent.click(await screen.findByRole('button', { name: 'Review model version 31' }, { timeout: 10000 })); await screen.findByText(/cannot be released or activated for store SKUs/)
    expect(screen.getAllByText(/PUBLIC \/ HISTORICAL \/ FAMILY LEVEL \/ 2017/).length).toBeGreaterThan(0); expect(screen.queryByRole('button', { name: 'Review deployment refit' })).not.toBeInTheDocument(); expect(posts()).toHaveLength(0)
  })
  it('requires both completeness and accuracy review before queuing a distinct deployment refit', async () => {
    renderApp('/app/ml/models'); fireEvent.click(await screen.findByRole('button', { name: 'Review model version 31' }, { timeout: 10000 })); const review = await screen.findByRole('button', { name: 'Review deployment refit' })
    expect(review).toBeDisabled(); fireEvent.click(screen.getByRole('checkbox', { name: /verified all sales exports/ })); expect(review).toBeDisabled(); fireEvent.click(screen.getByRole('checkbox', { name: /reviewed the validation-selected/ })); fireEvent.click(review)
    const dialog = await screen.findByRole('dialog', { name: 'Queue this reviewed deployment refit?' }); expect(posts()).toHaveLength(0); fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm release refit' }))
    await screen.findByRole('heading', { name: 'Deployment release #51' }); expect(payloads('/api/ml/models/31/release')[0]).toMatchObject({ horizon: 7, data_fingerprint: 'history-sha256', fully_observed_through: '2026-11-01', review_acknowledged: true, request_key: expect.any(String) }); expect(posts('/api/ml/releases/51/activate')).toHaveLength(0)
  })
  it('shows genuine queued/refitting state without invented percentage progress', async () => {
    release.status = 'REFITTING'; release.can_activate = false; release.completed_at = null
    await openRelease(); expect(screen.getByRole('status')).toHaveTextContent('real persisted Celery release state'); expect(screen.queryByRole('button', { name: 'Review activation' })).not.toBeInTheDocument(); expect(screen.queryByText(/\d+%/)).not.toBeInTheDocument()
  })
  it('activates only after QA review, reason and separate confirmation', async () => {
    const dialog = await reviewActivation(); expect(posts()).toHaveLength(0); fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm activation' })); await waitFor(() => expect(posts('/api/ml/releases/51/activate')).toHaveLength(1))
    expect(payloads('/api/ml/releases/51/activate')[0]).toEqual({ reason: 'Reviewed signed bias and complete store history.', review_acknowledged: true, request_key: expect.stringMatching(/^[a-f0-9-]{36}$/) }); expect(await screen.findByRole('button', { name: 'Review deactivation' })).toBeInTheDocument()
  })
  it('disables activation for stale or tampered releases and shows safe artifact failure', async () => {
    release.status = 'FAILED'; release.can_activate = false; release.is_stale = true; release.error_summary = 'Do not show private path or model bytes'
    await openRelease(); expect(screen.queryByRole('button', { name: 'Review activation' })).not.toBeInTheDocument(); expect(screen.getByText(/could not be verified or refitted/)).toBeInTheDocument(); expect(screen.queryByText('Do not show private path or model bytes')).not.toBeInTheDocument()
  })
  it('shows recorded per-product signed bias and undefined zero-denominator WAPE', async () => {
    release.qa = { ...release.qa, validation_comparison: { seasonal_naive_7: { mae: 0.25, rmse: 0.5, wape: null, bias: 0.125 } }, per_product: [{ product_id: 5, validation: { mae: 0.25, rmse: 0.5, wape: null, bias: 0.125 }, test: { mae: 0.5, rmse: 0.75, wape: null, bias: -0.25 }, warnings: ['Historical signed bias is nonzero; review manually.'] }] }
    await openRelease(); const table = screen.getByRole('table', { name: 'Release per-product historical errors' }); expect(within(table).getByText('-0.25')).toBeInTheDocument(); expect(within(table).getAllByText('Undefined (zero actual total)')).toHaveLength(2); expect(within(table).getByText('Untouched historical test')).toBeInTheDocument()
  })
  it('replays the same activation UUID and reason on an uncertain response', async () => {
    custom = (config) => config.url.endsWith('/activate') ? Promise.reject({ config }) : undefined
    const dialog = await reviewActivation(); fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm activation' })); const retry = await screen.findByRole('button', { name: 'Retry identical request' }); const first = payloads('/api/ml/releases/51/activate')[0]
    custom = () => undefined; fireEvent.click(retry); await waitFor(() => expect(posts('/api/ml/releases/51/activate')).toHaveLength(2)); expect(payloads('/api/ml/releases/51/activate')).toEqual([first, first])
  })
})

describe('conservative coverage and unknown assumptions', () => {
  it('has no fabricated reorder quantity or purchase action for an empty store', async () => {
    forecasts = []; renderApp('/app/reorder'); expect(await screen.findByText(/No store forecasts are available/, {}, { timeout: 10000 })).toBeInTheDocument(); expect(screen.queryByRole('button', { name: /Place Order/i })).not.toBeInTheDocument(); expect(posts()).toHaveLength(0)
  })
  it('submits missing assumptions as null and displays a truthful refusal snapshot', async () => {
    fireEvent.click(await openAssessment()); const dialog = await screen.findByRole('dialog', { name: 'Save this coverage assessment?' }); fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm read-only assessment' }))
    await screen.findByRole('heading', { name: 'Coverage assessment #91' }); expect(payloads('/api/reorder/assessments')[0]).toEqual({ forecast_id: 81, product_id: 5, lead_time_days: null, review_period_days: null, safety_stock: null, unit_step: null, full_day_planning_acknowledged: false, request_key: expect.any(String) })
    expect(screen.getAllByText('INSUFFICIENT INPUTS').length).toBeGreaterThan(0); expect(screen.getAllByText('Unavailable / needs manual review')).toHaveLength(4); expect(screen.getByText(/Missing lead time/)).toBeInTheDocument()
  })
  it('preserves a fractional unit step and explicitly zero safety stock', async () => {
    await openAssessment(); fireEvent.change(screen.getByLabelText('Lead time (days)'), { target: { value: '1' } }); fireEvent.change(screen.getByLabelText('Review period (days)'), { target: { value: '6' } }); fireEvent.change(screen.getByLabelText('Safety quantity (kg)'), { target: { value: '0.000' } }); fireEvent.change(screen.getByLabelText('Quantity increment (kg)'), { target: { value: '0.125' } }); fireEvent.click(screen.getByRole('checkbox', { name: /conservative full-day planning/ })); fireEvent.click(screen.getByRole('button', { name: 'Review coverage assessment' })); fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Confirm read-only assessment' }))
    await waitFor(() => expect(posts('/api/reorder/assessments')).toHaveLength(1)); expect(payloads('/api/reorder/assessments')[0]).toMatchObject({ lead_time_days: 1, review_period_days: 6, safety_stock: '0.000', unit_step: '0.125', full_day_planning_acknowledged: true })
  })
  it('blocks a coverage window longer than seven days before submitting', async () => {
    await openAssessment(); fireEvent.change(screen.getByLabelText('Lead time (days)'), { target: { value: '4' } }); fireEvent.change(screen.getByLabelText('Review period (days)'), { target: { value: '4' } }); fireEvent.click(screen.getByRole('button', { name: 'Review coverage assessment' })); expect(await screen.findByRole('alert')).toHaveTextContent('validated seven-day forecast'); expect(posts()).toHaveLength(0)
  })
  it('keeps forecast product ownership explicit instead of silently remapping an unknown product', async () => {
    renderApp('/app/reorder?forecast_id=81&product_id=999'); expect(await screen.findByRole('alert', {}, { timeout: 10000 })).toHaveTextContent('not part of the selected current-store forecast'); expect(screen.queryByRole('button', { name: 'Review coverage assessment' })).not.toBeInTheDocument()
  })
})

describe('forecast role and session boundaries', () => {
  it.each(['/app/forecasts', '/app/forecasts/81', '/app/reorder', '/app/ml/models'])('denies cashier route %s before private business reads', async (path) => {
    useAuthStore.getState().setSession(session('CASHIER')); renderApp(path); expect(await screen.findByRole('heading', { name: 'Access denied' }, { timeout: 10000 })).toBeInTheDocument(); expect(requests.some((item) => item.url !== '/api/auth/me')).toBe(false); expect(screen.queryByRole('link', { name: 'Store Forecasts' })).not.toBeInTheDocument()
  })
  it('blocks old reviewed writes after delayed interceptors encounter a different store login', async () => {
    let releaseInterceptor
    const interceptor = apiClient.interceptors.request.use(async (config) => { if (config.url === '/api/forecasts/generate') await new Promise((done) => { releaseInterceptor = done }); return config })
    try {
      const promise = submitForecastOperation('generate', null, { request_key: 'original-intent' }).catch((error) => error)
      await waitFor(() => expect(releaseInterceptor).toBeTypeOf('function')); act(() => useAuthStore.getState().setSession({ ...session('ADMIN', 'new-token'), store: { ...store, id: 99 } })); releaseInterceptor(); expect((await promise).message).toBe('SESSION_CHANGED'); expect(posts()).toHaveLength(0)
    } finally { apiClient.interceptors.request.eject(interceptor) }
  })
  it('aborts a pending generation and cannot refill a later session after logout', async () => {
    let finish
    custom = (config) => config.method === 'post' ? new Promise((done) => { finish = () => done(response(config, forecastFixture)) }) : undefined
    const dialog = await reviewGeneration(); fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm seven-day forecast' })); await waitFor(() => expect(finish).toBeTypeOf('function')); const request = posts()[0]
    act(() => useAuthStore.getState().clearSession()); await act(async () => finish()); expect(await screen.findByRole('heading', { name: /Welcome back/ })).toBeInTheDocument(); expect(request.signal.aborted).toBe(true); expect(useForecastIntents.getState().intents).toEqual({}); expect(screen.queryByText('Forecast #81')).not.toBeInTheDocument()
  })
  it('clears private forecast queries and intents after a 401', async () => {
    const { client } = renderApp(); await screen.findByText(eligibility.reason, {}, { timeout: 10000 }); useForecastIntents.getState().put('1:10:generate', { payload: { request_key: 'uncertain' }, status: 'uncertain' })
    custom = (config) => config.url === '/api/forecasts/eligibility' ? response(config, { detail: 'Expired' }, 401) : undefined
    await act(async () => client.invalidateQueries({ queryKey: ['forecasts', 1, 10, 'eligibility'] })); expect(await screen.findByRole('heading', { name: /Welcome back/ })).toBeInTheDocument(); expect(useForecastIntents.getState().intents).toEqual({}); expect(client.getQueryCache().getAll()).toHaveLength(0)
  })
  it('clears reviewed intents when verified ADMIN access is revoked', async () => {
    const { client } = renderApp(); await screen.findByText(eligibility.reason, {}, { timeout: 10000 }); useForecastIntents.getState().put('1:10:generate', { payload: { request_key: 'uncertain' }, status: 'uncertain' })
    act(() => useAuthStore.getState().updateIdentity('forecast-token', { user, store, role: 'CASHIER' })); await waitFor(() => expect(useForecastIntents.getState().intents).toEqual({})); expect(client.getQueryCache().getAll().some((query) => query.queryKey[0] === 'forecasts')).toBe(false)
  })
})
