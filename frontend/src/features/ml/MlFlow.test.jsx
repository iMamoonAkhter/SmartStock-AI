import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../../App'
import { apiClient } from '../../api/client'
import { createTrainingRun } from '../../api/ml'
import { useAuthStore } from '../../store/useAuthStore'
import { useTrainingIntent } from '../../store/useTrainingIntent'

vi.mock('recharts', () => ({ ResponsiveContainer: ({ children }) => <div>{children}</div>, LineChart: ({ children, data }) => <div data-testid="evaluation-chart" data-values={JSON.stringify(data)}>{children}</div>, CartesianGrid: () => null, XAxis: () => null, YAxis: () => null, Tooltip: () => null, Legend: () => null, Line: () => null }))
const store = { id: 10, name: 'ML Grocery', code: 'ML-TEST', address: null, phone: null, timezone: 'Asia/Karachi', is_active: true }
const user = { id: 20, full_name: 'ML Admin', email: 'ml@example.test', is_active: true }
const identity = (role = 'ADMIN') => ({ user, store, role })
const session = (role = 'ADMIN', token = 'ml-token') => ({ ...identity(role), access_token: token, expires_at: new Date(Date.now() + 1_800_000).toISOString() })
const dataset = (type = 'favorita', eligible = true) => ({ dataset_type: type, fingerprint: `${type}-sha256`, available: true, eligibility: { status: eligible ? 'XGBOOST_ELIGIBLE' : 'INSUFFICIENT_DATA', can_train: eligible, reason: eligible ? 'Enough observed daily history for seven-day evaluation.' : 'No store history is available.', warnings: ['Observed sales may be limited by stockouts.'] }, quality: { row_count: eligible ? 720 : 0, series_count: eligible ? 2 : 0, start_date: eligible ? '2017-01-01' : null, end_date: eligible ? '2017-12-26' : null, zero_sale_rate: 0.12, missing_days: 0 }, provenance: { label: type === 'favorita' ? 'PUBLIC FAVORITA BENCHMARK / DEVELOPMENT SUBSET' : 'CURRENT STORE HISTORICAL SALES' }, selection: { stores: [1], families: ['GROCERY I'], selection_rule: 'Contiguous complete series' }, error: null })
const initialRun = { id: 71, store_id: 10, dataset_type: 'favorita', provenance_label: 'PUBLIC FAVORITA BENCHMARK / DEVELOPMENT SUBSET', created_by_user_id: 20, status: 'QUEUED', stage: 'QUEUED', task_id: 'worker-task-71', configuration: { horizon: 7, preset: 'development' }, dataset_fingerprint: 'favorita-sha256', created_at: '2026-11-02T08:00:00Z', started_at: null, heartbeat_at: null, completed_at: null, runtime_seconds: null, error_summary: null, selected_candidate: null, selection_reason: null, counts: {}, splits: {}, model_version_id: null }
const metric = { mae: 2.5, rmse: 3.25, wape: 12.5, bias: -0.5, observations: 28 }
const metrics = { run_id: 71, dataset_type: 'favorita', horizon: 7, metrics: { validation: { last_observed: metric, moving_average_7: { ...metric, mae: 1.5 }, seasonal_naive_7: { ...metric, mae: 1 }, xgboost: { ...metric, mae: 1.1 } }, test: { last_observed: metric, moving_average_7: metric, seasonal_naive_7: metric, xgboost: metric } }, selection: { candidate: 'seasonal_naive_7', reason: 'Seasonal naive had the smallest validation MAE.', validation_metric: 'MAE' }, splits: { horizon: 7, validation_origins: ['2017-12-05', '2017-12-12'], test_origin: '2017-12-19', origin_count: 3, origins: [{ split: 'test', origin: '2017-12-19', train_from: '2017-01-01', train_through: '2017-12-19', forecast_from: '2017-12-20', forecast_through: '2017-12-26', observed_labels: 14, coverage: 1 }] }, candidates: ['last_observed', 'moving_average_7', 'seasonal_naive_7', 'xgboost'].map((name) => ({ name, params: {} })), quality: { observations: 720, series_count: 2 } }
const observation = { split: 'test', origin: '2017-12-19', date: '2017-12-20', series_id: 'store:1/family:GROCERY I', actual: 15.5, predictions: { last_observed: 14, moving_average_7: 14.5, seasonal_naive_7: 15, xgboost: 15.25 } }
const model = { id: 31, run_id: 71, dataset_type: 'favorita', provenance_label: initialRun.provenance_label, format: 'xgboost-json', artifact_reference: 'favorita/run-71/model.json', artifact_checksum: 'b'.repeat(64), activation_state: 'EXPERIMENTAL_NOT_ACTIVATED', features: ['day_of_week', 'lag_1', 'rolling_mean_7'], hyperparameters: { n_estimators: 40, n_jobs: 1 }, metrics: {}, created_at: initialRun.created_at }
let adapter, requests, clients, custom, run, datasets, modelItems, comparisons, metricData
function response(config, data, status = 200) { const result = { config, data, status, statusText: String(status), headers: {} }; return status >= 400 ? Promise.reject({ config, response: result, isAxiosError: true }) : Promise.resolve(result) }
function page(items, params = {}) { return { items, page: params.page || 1, page_size: params.page_size || 20, total: items.length, total_pages: items.length ? 1 : 0 } }
function renderApp(path = '/app/ml') { const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 60_000 }, mutations: { retry: false } } }); clients.push(client); return { client, ...render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></QueryClientProvider>) } }
async function trainReady(path = '/app/ml/train?dataset=favorita') { renderApp(path); return screen.findByRole('button', { name: 'Start Training' }, { timeout: 10000 }) }
async function confirmTraining() { const button = await trainReady(); await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button); const dialog = await screen.findByRole('dialog', { name: 'Run this CPU training experiment?' }); fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm CPU experiment' })) }
function postPayloads() { return requests.filter((request) => request.method === 'post' && request.url === '/api/ml/training-runs').map((request) => JSON.parse(request.data)) }
beforeEach(() => {
  adapter = apiClient.defaults.adapter; requests = []; clients = []; custom = () => undefined
  run = structuredClone(initialRun); datasets = [dataset(), dataset('store_history', false)]; modelItems = []; comparisons = [structuredClone(observation)]; metricData = structuredClone(metrics)
  useAuthStore.setState({ token: null, user: null, store: null, role: null, expiresAt: null, sessionVersion: 0, notice: null })
  useAuthStore.getState().setSession(session()); useTrainingIntent.getState().clear()
  apiClient.defaults.adapter = async (config) => {
    requests.push(config)
    const override = custom(config); if (override !== undefined) return override
    if (config.url === '/api/auth/me') return response(config, { user: useAuthStore.getState().user, store: useAuthStore.getState().store, role: useAuthStore.getState().role })
    if (config.url === '/api/ml/datasets') return response(config, { items: datasets, horizon: 7, presets: ['development'] })
    if (config.url === '/api/ml/datasets/eligibility') return response(config, datasets.find((item) => item.dataset_type === config.params.dataset_type))
    if (config.url === '/api/ml/training-runs' && config.method === 'post') return response(config, run, 202)
    if (config.url === '/api/ml/training-runs') return response(config, page([run], config.params))
    if (config.url === '/api/ml/training-runs/71') return response(config, run)
    if (config.url === '/api/ml/training-runs/71/metrics') return response(config, metricData)
    if (config.url === '/api/ml/training-runs/71/evaluation') return response(config, page(comparisons, config.params))
    if (config.url === '/api/ml/models') return response(config, page(modelItems, config.params))
    if (config.url === '/api/ml/models/active') return response(config, { active_release: null })
    if (config.url === '/api/ml/releases') return response(config, page([], config.params))
    if (config.url === '/api/ml/models/31') return response(config, model)
    throw new Error(`Unexpected ML request: ${config.url}`)
  }
})
afterEach(() => { apiClient.defaults.adapter = adapter; clients.forEach((client) => client.clear()); vi.restoreAllMocks(); vi.useRealTimers() })

describe('ML dataset provenance and eligibility', () => {
  it('shows actual source counts, date ranges and separate public/store provenance', async () => {
    renderApp(); await screen.findByRole('heading', { name: 'ML experiment workspace' }, { timeout: 10000 })
    expect((await screen.findAllByText('PUBLIC FAVORITA BENCHMARK / DEVELOPMENT SUBSET')).length).toBeGreaterThan(0)
    expect(screen.getAllByText('CURRENT STORE HISTORICAL SALES').length).toBeGreaterThan(0)
    expect(screen.getAllByText('720').length).toBeGreaterThan(0); expect(screen.getAllByText('2017-01-01').length).toBeGreaterThan(0)
    expect(screen.getByText('INSUFFICIENT DATA')).toBeInTheDocument()
    expect(screen.getByText(/Missing store dates are not converted to zero demand/)).toBeInTheDocument()
    const request = requests.find((item) => item.url === '/api/ml/datasets')
    expect(request.headers.get('Authorization')).toBe('Bearer ml-token')
  })
  it('has honest empty local history and disables training', async () => {
    const button = await trainReady('/app/ml/train'); await screen.findByText('No store history is available.')
    expect(button).toBeDisabled(); expect(screen.getAllByText('0').length).toBeGreaterThan(0)
    expect(postPayloads()).toHaveLength(0)
  })
  it('allows a server-approved baseline-only experiment and labels the limitation', async () => {
    datasets[1] = { ...dataset('store_history'), eligibility: { status: 'BASELINE_ONLY', can_train: true, reason: 'Only baselines are eligible with 45 days.', warnings: ['History is shorter than 90 days.'] } }
    const button = await trainReady('/app/ml/train'); await waitFor(() => expect(button).toBeEnabled())
    expect(screen.getByText('BASELINE ONLY')).toBeInTheDocument(); expect(screen.getByText('History is shorter than 90 days.')).toBeInTheDocument()
  })
  it('shows audit loading without inventing a connected or eligible status', async () => {
    custom = (config) => config.url === '/api/ml/datasets' ? new Promise(() => {}) : undefined
    renderApp(); expect(await screen.findByRole('status', { name: '' }, { timeout: 10000 })).toBeInTheDocument()
    expect(screen.queryByText('XGBOOST ELIGIBLE')).not.toBeInTheDocument()
  })
  it.each([403, 503])('renders safe dataset failure %s and supports retry', async (status) => {
    custom = (config) => config.url === '/api/ml/datasets' ? response(config, { detail: 'private/path password traceback' }, status) : undefined
    renderApp(); expect(await screen.findByRole('alert', {}, { timeout: 10000 })).toBeInTheDocument()
    expect(screen.queryByText(/private\/path/)).not.toBeInTheDocument()
    custom = () => undefined; fireEvent.click(screen.getByRole('button', { name: 'Retry dataset audit' }))
    expect((await screen.findAllByText('720')).length).toBeGreaterThan(0)
  })
  it('rejects malformed server counts rather than showing fake statistics', async () => {
    datasets[0].quality.row_count = '720'; renderApp()
    expect(await screen.findByText(/unexpected response/, {}, { timeout: 10000 })).toBeInTheDocument()
    expect(screen.queryByText('720')).not.toBeInTheDocument()
  })
  it('preserves unknown pre-audit counts without inventing zero rows', async () => {
    datasets[0] = { ...dataset(), quality: { row_count: null, series_count: null, start_date: null, end_date: null }, eligibility: { status: 'AUDIT_REQUIRED', can_train: true, reason: 'The worker must validate the archive before training.', warnings: [] } }
    const button = await trainReady(); await waitFor(() => expect(button).toBeEnabled())
    expect(screen.getAllByText('Not audited')).toHaveLength(4); expect(screen.getByText('AUDIT REQUIRED')).toBeInTheDocument()
  })
})

describe('reviewed CPU training and safe queue requests', () => {
  it('requires confirmation and queues the exact reviewed snapshot with a UUID intent', async () => {
    const button = await trainReady(); await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button)
    const dialog = await screen.findByRole('dialog', { name: 'Run this CPU training experiment?' })
    expect(postPayloads()).toHaveLength(0); expect(within(dialog).getByText(/real background job/)).toBeInTheDocument()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Confirm CPU experiment' }))
    await screen.findByRole('heading', { name: 'Training run #71' }, { timeout: 10000 })
    expect(postPayloads()[0]).toEqual({ dataset_type: 'favorita', horizon: 7, preset: 'development', request_key: expect.stringMatching(/^[a-f0-9-]{36}$/), data_fingerprint: 'favorita-sha256' })
    expect(useTrainingIntent.getState().intent).toBeNull()
  })
  it('canceling the CPU confirmation never queues a task', async () => {
    const button = await trainReady(); await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button)
    const dialog = await screen.findByRole('dialog'); fireEvent.click(within(dialog).getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument(); expect(postPayloads()).toHaveLength(0)
  })
  it('retains an identical key and fingerprint after an uncertain timeout', async () => {
    custom = (config) => config.method === 'post' ? Promise.reject({ config, code: 'ECONNABORTED' }) : undefined
    await confirmTraining(); await screen.findByText(/previous queue request has an uncertain result/)
    const first = postPayloads()[0]
    expect(screen.getByLabelText('Dataset source')).toBeDisabled(); expect(screen.getByRole('button', { name: 'Start Training' })).toBeDisabled()
    custom = () => undefined; fireEvent.click(screen.getByRole('button', { name: 'Retry same experiment' }))
    await screen.findByRole('heading', { name: 'Training run #71' }); expect(postPayloads()).toEqual([first, first])
  })
  it('keeps an uncertain intent when navigating away and returning during the same login', async () => {
    custom = (config) => config.method === 'post' ? Promise.reject({ config }) : undefined
    await confirmTraining(); await screen.findByRole('button', { name: 'Retry same experiment' })
    const first = postPayloads()[0]; fireEvent.click(screen.getByRole('link', { name: 'Review run history' }))
    await screen.findByRole('heading', { name: 'Training run history' }); fireEvent.click(screen.getByRole('link', { name: 'Train', exact: true }))
    expect(await screen.findByRole('button', { name: 'Retry same experiment' })).toBeInTheDocument()
    expect(useTrainingIntent.getState().intent).toEqual(first)
  })
  it.each([409, 422])('unfreezes a definitively rejected %s queue request without exposing errors', async (status) => {
    custom = (config) => config.method === 'post' ? response(config, { detail: 'secret database stack' }, status) : undefined
    await confirmTraining(); expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText(/secret database/)).not.toBeInTheDocument(); expect(useTrainingIntent.getState().intent).toBeNull()
    expect(screen.getByRole('button', { name: 'Start Training' })).toBeEnabled()
  })
  it('ignores a successful late queue response after logout', async () => {
    let resolve
    custom = (config) => config.method === 'post' ? new Promise((done) => { resolve = () => done(response(config, run)) }) : undefined
    await confirmTraining(); await waitFor(() => expect(resolve).toBeTypeOf('function'))
    act(() => useAuthStore.getState().clearSession()); await act(async () => resolve())
    expect(await screen.findByRole('heading', { name: /Welcome back/ })).toBeInTheDocument(); expect(useTrainingIntent.getState().intent).toBeNull()
    expect(screen.queryByText('Training run #71')).not.toBeInTheDocument()
  })
  it('blocks a reviewed confirmation when the dataset fingerprint changes', async () => {
    const { client } = renderApp('/app/ml/train?dataset=favorita')
    const button = await screen.findByRole('button', { name: 'Start Training' }, { timeout: 10000 })
    await waitFor(() => expect(button).toBeEnabled()); fireEvent.click(button)
    await screen.findByRole('dialog'); datasets[0].fingerprint = 'new-snapshot'
    await act(async () => client.invalidateQueries({ queryKey: ['ml', 1, 10, 'eligibility', 'favorita'] }))
    expect(await screen.findByText(/Dataset eligibility changed/)).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Confirm CPU experiment' })).toBeDisabled(); expect(postPayloads()).toHaveLength(0)
  })
  it('ignores an old queue result when a different login and store replace the session', async () => {
    let resolve
    custom = (config) => config.method === 'post' ? new Promise((done) => { resolve = () => done(response(config, run)) }) : undefined
    await confirmTraining(); await waitFor(() => expect(resolve).toBeTypeOf('function'))
    act(() => useAuthStore.getState().setSession({ ...session('ADMIN', 'new-ml-token'), store: { ...store, id: 99, name: 'Different Grocery' } }))
    await act(async () => resolve())
    expect(useAuthStore.getState().token).toBe('new-ml-token'); expect(useTrainingIntent.getState().intent).toBeNull()
    expect(screen.queryByText('Training run #71')).not.toBeInTheDocument()
  })
})

describe('persisted runs, evaluation and model versions', () => {
  it('shows actual stages and polls queued work to completed, then stops polling', async () => {
    renderApp('/app/ml/runs/71'); await screen.findByRole('heading', { name: 'Training run #71' }, { timeout: 10000 })
    expect(screen.getByText('QUEUED', { selector: 'strong' })).toBeInTheDocument()
    run = { ...run, status: 'COMPLETED', stage: 'COMPLETED', runtime_seconds: 6.25, completed_at: '2026-11-02T08:01:00Z' }
    await screen.findByRole('heading', { name: 'Candidate comparison' }, { timeout: 5000 })
    expect(screen.getByText('6.25 seconds')).toBeInTheDocument()
    expect(screen.queryByText(/completion percentage is estimated/)).not.toBeInTheDocument()
    const calls = requests.filter((item) => item.url === '/api/ml/training-runs/71').length
    await new Promise((resolve) => setTimeout(resolve, 2200))
    expect(requests.filter((item) => item.url === '/api/ml/training-runs/71')).toHaveLength(calls)
  })
  it('shows a real failed stage and no fabricated metrics', async () => {
    run = { ...run, status: 'FAILED', stage: 'FAILED', error_summary: 'Dataset changed during training.' }
    renderApp('/app/ml/runs/71'); expect(await screen.findByRole('alert', {}, { timeout: 10000 })).toHaveTextContent('Dataset changed during training.')
    expect(screen.queryByRole('table', { name: 'Validation candidate metrics' })).not.toBeInTheDocument()
    expect(requests.some((item) => item.url.endsWith('/metrics'))).toBe(false)
  })
  it('reports a stale heartbeat without claiming recovery or completion', async () => {
    run = { ...run, is_stale: true }; renderApp('/app/ml/runs/71')
    expect(await screen.findByRole('alert', {}, { timeout: 10000 })).toHaveTextContent('worker heartbeat is stale')
    expect(screen.queryByText('COMPLETED')).not.toBeInTheDocument()
  })
  it('renders all four comparable candidates and preserves validation-based selection', async () => {
    run.status = 'COMPLETED'; renderApp('/app/ml/runs/71')
    const table = await screen.findByRole('table', { name: 'Validation candidate metrics' }, { timeout: 10000 })
    expect(within(table).getAllByRole('row')).toHaveLength(5)
    expect(within(table).getByText('XGBoost CPU')).toBeInTheDocument()
    expect(await screen.findByText('Seasonal naive had the smallest validation MAE.')).toBeInTheDocument()
    expect(screen.getByRole('table', { name: 'Final untouched test candidate metrics' })).toBeInTheDocument()
  })
  it('accepts canonical candidate hyperparameters from the real pipeline', async () => {
    run.status = 'COMPLETED'; metricData.candidates = metricData.candidates.map(({ name }) => ({ name, hyperparameters: { n_jobs: 1 } }))
    renderApp('/app/ml/runs/71')
    expect(await screen.findByRole('table', { name: 'Validation candidate metrics' }, { timeout: 10000 })).toBeInTheDocument()
  })
  it('displays undefined WAPE explicitly rather than zero percent', async () => {
    run.status = 'COMPLETED'; metricData.metrics.test.xgboost = { ...metricData.metrics.test.xgboost, wape: null }; renderApp('/app/ml/runs/71')
    expect(await screen.findByText('Undefined (zero actual total)', {}, { timeout: 10000 })).toBeInTheDocument()
  })
  it('renders a baseline-only comparison without inventing XGBoost results', async () => {
    run.status = 'COMPLETED'; delete metricData.metrics.validation.xgboost; delete metricData.metrics.test.xgboost
    comparisons = []
    renderApp('/app/ml/runs/71')
    const table = await screen.findByRole('table', { name: 'Validation candidate metrics' }, { timeout: 10000 })
    expect(within(table).getAllByRole('row')).toHaveLength(4); expect(within(table).queryByText('XGBoost CPU')).not.toBeInTheDocument()
  })
  it('displays per-series metrics supplied by the backend', async () => {
    run.status = 'COMPLETED'; metricData.metrics.per_series = { validation: { 'public:GROCERY I': { xgboost: { ...metric, mae: 7.75 } } }, test: { 'public:GROCERY I': { xgboost: metric } } }
    renderApp('/app/ml/runs/71')
    const table = await screen.findByRole('table', { name: 'Series validation candidate metrics' }, { timeout: 10000 })
    expect(within(table).getByText('7.75')).toBeInTheDocument()
    expect(screen.getByLabelText('Evaluated product or public family')).toHaveValue('public:GROCERY I')
  })
  it('keeps chart comparisons within one series and one origin with an accessible table', async () => {
    run.status = 'COMPLETED'; comparisons.push({ ...observation, series_id: 'store:2/family:DAIRY', actual: 999 })
    renderApp('/app/ml/runs/71'); const table = await screen.findByRole('table', { name: 'Actual versus predicted backtest values' }, { timeout: 10000 })
    expect(within(table).getByText('15.5')).toBeInTheDocument(); expect(within(table).getByText('999')).toBeInTheDocument()
    expect(JSON.parse(screen.getByTestId('evaluation-chart').dataset.values)).toHaveLength(1)
    fireEvent.change(screen.getByLabelText('Series and origin on this page'), { target: { value: JSON.stringify(['store:2/family:DAIRY', observation.origin, 'test']) } })
    expect(JSON.parse(screen.getByTestId('evaluation-chart').dataset.values)[0].actual).toBe(999)
  })
  it('changes the evaluation split using the server filter', async () => {
    run.status = 'COMPLETED'; renderApp('/app/ml/runs/71'); await screen.findByLabelText('Evaluation split', {}, { timeout: 10000 })
    fireEvent.change(screen.getByLabelText('Evaluation split'), { target: { value: 'validation' } })
    await waitFor(() => expect(requests.filter((item) => item.url.endsWith('/evaluation')).at(-1).params).toMatchObject({ split: 'validation', page: 1, page_size: 100 }))
  })
  it('shows a truthful empty evaluation table', async () => {
    run.status = 'COMPLETED'; comparisons = []; renderApp('/app/ml/runs/71')
    expect(await screen.findByText('No observed evaluation labels are available for this split.', {}, { timeout: 10000 })).toBeInTheDocument()
  })
  it('paginates the bounded saved evaluation rather than loading the full dataset', async () => {
    run.status = 'COMPLETED'
    custom = (config) => config.url.endsWith('/evaluation') ? response(config, { ...page(comparisons, config.params), total: 140, total_pages: 2 }) : undefined
    renderApp('/app/ml/runs/71'); await screen.findByText('Page 1 of 2 | 140 total', {}, { timeout: 10000 })
    fireEvent.click(screen.getByRole('button', { name: 'Next evaluation page' }))
    await waitFor(() => expect(requests.filter((item) => item.url.endsWith('/evaluation')).at(-1).params).toMatchObject({ page: 2, page_size: 100 }))
  })
  it('paginates real run history and resets the page for status filters', async () => {
    custom = (config) => config.url === '/api/ml/training-runs' ? response(config, { ...page([run], config.params), total: 40, total_pages: 2 }) : undefined
    renderApp('/app/ml/runs'); await screen.findByText('Page 1 of 2 | 40 total', {}, { timeout: 10000 })
    fireEvent.click(screen.getByRole('button', { name: 'Next run history page' })); await screen.findByText('Page 2 of 2 | 40 total')
    fireEvent.change(screen.getByLabelText('Run status'), { target: { value: 'COMPLETED' } })
    await waitFor(() => expect(requests.filter((item) => item.url === '/api/ml/training-runs').at(-1).params).toMatchObject({ page: 1, status: 'COMPLETED' }))
  })
  it('provides a real no-run history state', async () => {
    custom = (config) => config.url === '/api/ml/training-runs' ? response(config, page([], config.params)) : undefined
    renderApp('/app/ml/runs'); expect(await screen.findByText(/No training runs match/, {}, { timeout: 10000 })).toBeInTheDocument()
  })
  it('displays an honest no-model state and no activation action', async () => {
    renderApp('/app/ml/models'); expect(await screen.findByText(/No saved model versions/, {}, { timeout: 10000 })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Activate/ })).not.toBeInTheDocument()
  })
  it('loads safe model metadata and checksum from the model endpoint', async () => {
    modelItems = [model]; custom = (config) => config.url === '/api/ml/models/31' ? response(config, { ...model, model_checksum: 'native-xgb-checksum', dependency_versions: { xgboost: '3.1.0' }, encoders: { series: { 'store:1/family:GROCERY I': 0 } } }) : undefined; renderApp('/app/ml/models')
    fireEvent.click(await screen.findByRole('button', { name: 'Review model version 31' }, { timeout: 10000 }))
    expect(await screen.findByText(model.artifact_checksum)).toBeInTheDocument()
    expect(screen.getByText('day_of_week, lag_1, rolling_mean_7')).toBeInTheDocument()
    expect(screen.getByText('favorita/run-71/model.json')).toBeInTheDocument(); expect(screen.getByText('native-xgb-checksum')).toBeInTheDocument(); expect(screen.getByText('3.1.0')).toBeInTheDocument()
    expect(requests.some((item) => item.url === '/api/ml/models/31')).toBe(true)
  })
  it('does not request an invalid run identifier', async () => {
    renderApp('/app/ml/runs/not-an-id'); expect(await screen.findByRole('alert', {}, { timeout: 10000 })).toHaveTextContent('identifier is invalid')
    expect(requests.some((item) => /training-runs\//.test(item.url))).toBe(false)
  })
})

describe('ML role and session boundaries', () => {
  it('does not send an old intent with a newer login after delayed request interceptors', async () => {
    let release
    const interceptor = apiClient.interceptors.request.use(async (config) => { if (config.url === '/api/ml/training-runs') await new Promise((done) => { release = done }); return config })
    try {
      const promise = createTrainingRun({ dataset_type: 'favorita' }).catch((error) => error)
      await waitFor(() => expect(release).toBeTypeOf('function'))
      act(() => useAuthStore.getState().setSession({ ...session('ADMIN', 'next-token'), store: { ...store, id: 99 } }))
      release()
      expect((await promise).message).toBe('SESSION_CHANGED'); expect(postPayloads()).toHaveLength(0)
    } finally { apiClient.interceptors.request.eject(interceptor) }
  })
  it.each(['/app/ml', '/app/ml/train', '/app/ml/runs', '/app/ml/runs/71', '/app/ml/models'])('denies cashier route %s before ML requests', async (path) => {
    useAuthStore.getState().setSession(session('CASHIER')); renderApp(path)
    expect(await screen.findByRole('heading', { name: 'Access denied' }, { timeout: 10000 })).toBeInTheDocument()
    expect(requests.some((item) => item.url.startsWith('/api/ml/'))).toBe(false)
    expect(screen.queryByRole('link', { name: 'ML Experiments' })).not.toBeInTheDocument()
  })
  it('clears ML caches and uncertain intent at logout', async () => {
    const { client } = renderApp(); await screen.findAllByText('720', {}, { timeout: 10000 })
    useTrainingIntent.getState().put({ request_key: 'uncertain' }); act(() => useAuthStore.getState().clearSession())
    await waitFor(() => expect(client.getQueryCache().getAll()).toHaveLength(0)); expect(useTrainingIntent.getState().intent).toBeNull()
  })
  it('scopes query keys by verified store and login version', async () => {
    const { client } = renderApp(); await screen.findAllByText('720', {}, { timeout: 10000 })
    expect(client.getQueryCache().getAll().some((query) => JSON.stringify(query.queryKey) === JSON.stringify(['ml', 1, 10, 'datasets']))).toBe(true)
  })
  it('cancels polling requests at logout and ignores their late result', async () => {
    let resolve
    custom = (config) => config.url === '/api/ml/training-runs/71' ? new Promise((done) => { resolve = () => done(response(config, run)) }) : undefined
    renderApp('/app/ml/runs/71'); await waitFor(() => expect(resolve).toBeTypeOf('function'))
    const pending = requests.find((item) => item.url === '/api/ml/training-runs/71')
    act(() => useAuthStore.getState().clearSession()); await act(async () => resolve())
    expect(pending.signal.aborted).toBe(true); expect(screen.queryByText('Training run #71')).not.toBeInTheDocument()
  })
})
