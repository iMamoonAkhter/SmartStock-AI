import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { act, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import App from '../../App'
import { apiClient } from '../../api/client'
import { useAuthStore } from '../../store/useAuthStore'

const store = { id: 10, name: 'Test Grocery', code: 'TEST-STORE', address: null, phone: null, timezone: 'Asia/Karachi', is_active: true }
const user = { id: 20, full_name: 'Test Admin', email: 'test@example.test', is_active: true }
const identity = (role = 'ADMIN') => ({ user, store, role })
const session = (role = 'ADMIN', token = 'test-bearer-token') => ({ ...identity(role), access_token: token, token_type: 'bearer', expires_in: 1800, expires_at: new Date(Date.now() + 1_800_000).toISOString() })
const member = { ...user, role: 'ADMIN', membership_is_active: true, created_at: '2026-10-30T10:00:00Z', last_login_at: null }
const clients = []
let originalAdapter
let requests

function response(config, data, status = 200) {
  const result = { config, data, status, statusText: String(status), headers: {} }
  if (status >= 400) return Promise.reject({ config, response: result, isAxiosError: true })
  return Promise.resolve(result)
}
function mockApi(handler = () => undefined) {
  apiClient.defaults.adapter = async (config) => {
    requests.push(config)
    const custom = handler(config)
    if (custom !== undefined) return custom
    if (config.url === '/api/auth/me') return response(config, identity())
    if (config.url === '/api/inventory/summary') return response(config, { on_hand_units: '0.000', sellable_units: '0.000', expired_units: '0.000', low_stock_products: 0, out_of_stock_products: 0, expiring_batches: 0, expired_batches: 0, recently_received_units: '0.000', store_date: '2026-10-31', timezone: 'Asia/Karachi' })
    if (config.url === '/api/imports/summary') return response(config, { total_completed_imports: 0, last_import_at: null, historical_sales_records: 0, failed_imports: 0 })
    if (config.url === '/api/historical-sales/summary') return response(config, { records: 0, units_sold: '0.000', total_sales: '0.00', daily: [] })
    if (config.url === '/api/dashboard/summary') return response(config, { active_products: 0, active_categories: 0, active_suppliers: 0 })
    if (config.url === '/api/admin/users') return response(config, { items: [member], total: 1, limit: 20, offset: 0 })
    throw new Error(`Unexpected test request: ${config.url}`)
  }
}
function renderApp(path = '/login') {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 }, mutations: { retry: false } } })
  clients.push(client)
  render(<QueryClientProvider client={client}><MemoryRouter initialEntries={[path]}><App /></MemoryRouter></QueryClientProvider>)
  return client
}
function enterLogin() {
  fireEvent.change(screen.getByLabelText('Email address'), { target: { value: ' TEST@example.test ' } })
  fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'A testing password!7' } })
  fireEvent.change(screen.getByLabelText('Store code'), { target: { value: ' TEST-STORE ' } })
  fireEvent.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
}

beforeEach(() => {
  originalAdapter = apiClient.defaults.adapter
  requests = []
  useAuthStore.setState({ token: null, user: null, store: null, role: null, expiresAt: null, sessionVersion: 0, notice: null })
  mockApi()
})
afterEach(() => {
  apiClient.defaults.adapter = originalAdapter
  clients.forEach((client) => client.clear())
  clients.length = 0
  vi.restoreAllMocks()
})

describe('login and protected application', () => {
  it('renders accessible login fields and supports password visibility', async () => {
    renderApp()
    expect(await screen.findByRole('heading', { name: 'Welcome back.' })).toBeInTheDocument()
    expect(screen.getByLabelText('Email address')).toHaveAttribute('type', 'email')
    expect(screen.getByLabelText('Store code')).toBeInTheDocument()
    expect(screen.getByLabelText('Password')).toHaveAttribute('type', 'password')
    fireEvent.click(screen.getByRole('button', { name: 'Show password' }))
    expect(screen.getByLabelText('Password')).toHaveAttribute('type', 'text')
    fireEvent.click(screen.getByRole('button', { name: 'Hide password' }))
    expect(screen.getByLabelText('Password')).toHaveAttribute('type', 'password')
  })

  it('validates required input before making an HTTP request', async () => {
    renderApp()
    fireEvent.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
    expect(await screen.findByText('Email is required.')).toBeInTheDocument()
    expect(screen.getByText('Password is required.')).toBeInTheDocument()
    expect(screen.getByText('Store code is required.')).toBeInTheDocument()
    expect(requests).toHaveLength(0)
  })

  it('rejects malformed email input', async () => {
    renderApp()
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'bad-email' } })
    fireEvent.click(screen.getByRole('button', { name: 'Sign in to workspace' }))
    expect(await screen.findByText('Enter a valid email address.')).toBeInTheDocument()
    expect(requests).toHaveLength(0)
  })

  it('signs in through HTTP, normalizes fields, checks the live profile, and keeps tokens in memory', async () => {
    const storage = vi.spyOn(Storage.prototype, 'setItem')
    mockApi((config) => config.url === '/api/auth/login' ? response(config, session()) : undefined)
    renderApp()
    enterLogin()
    expect(await screen.findByRole('heading', { name: 'Welcome, Test.' })).toBeInTheDocument()
    const loginRequest = requests.find((request) => request.url === '/api/auth/login')
    expect(JSON.parse(loginRequest.data)).toEqual({ email: 'test@example.test', password: 'A testing password!7', store_code: 'TEST-STORE' })
    const meRequest = requests.find((request) => request.url === '/api/auth/me')
    expect(meRequest.headers.get('Authorization')).toBe('Bearer test-bearer-token')
    expect(loginRequest.headers.get('Authorization')).toBeUndefined()
    expect(useAuthStore.getState().token).toBe('test-bearer-token')
    expect(storage).not.toHaveBeenCalled()
  })

  it('shows a loading state and prevents duplicate login submissions', async () => {
    let complete
    mockApi((config) => config.url === '/api/auth/login' ? new Promise((resolve) => { complete = () => resolve(response(config, session())) }) : undefined)
    renderApp()
    enterLogin()
    expect(await screen.findByRole('button', { name: 'Signing in…' })).toBeDisabled()
    expect(screen.getByLabelText('Email address')).toBeDisabled()
    await waitFor(() => expect(complete).toBeDefined())
    complete()
    await screen.findByRole('heading', { name: 'Welcome, Test.' })
  })

  it('aborts an unmounted login and ignores its delayed response after a newer sign-in', async () => {
    let completeOldLogin
    let oldSignal
    let attempts = 0
    mockApi((config) => {
      if (config.url !== '/api/auth/login') return undefined
      attempts += 1
      if (attempts > 1) return response(config, session('ADMIN', 'new-session-token'))
      oldSignal = config.signal
      // Simulate an already-completing transport that cannot honor cancellation.
      // The component's generation guard must still reject this old response.
      config.signal = undefined
      return new Promise((resolve) => { completeOldLogin = () => resolve(response(config, session('ADMIN', 'old-session-token'))) })
    })
    renderApp()
    enterLogin()
    await waitFor(() => expect(completeOldLogin).toBeDefined())
    fireEvent.click(screen.getByRole('link', { name: 'System status' }))
    await screen.findByRole('heading', { name: 'Connection details' })
    expect(oldSignal.aborted).toBe(true)
    fireEvent.click(screen.getByRole('link', { name: 'SmartStock AI home' }))
    await screen.findByRole('heading', { name: 'Welcome back.' })
    enterLogin()
    await screen.findByRole('heading', { name: 'Welcome, Test.' })
    expect(useAuthStore.getState().token).toBe('new-session-token')
    await act(async () => { completeOldLogin() })
    expect(useAuthStore.getState().token).toBe('new-session-token')
    expect(screen.getByRole('heading', { name: 'Welcome, Test.' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('ignores a pending login when a newer client session has already been installed and cleared', async () => {
    let completeLogin
    mockApi((config) => config.url === '/api/auth/login' ? new Promise((resolve) => { completeLogin = () => resolve(response(config, session('ADMIN', 'outdated-token'))) }) : undefined)
    renderApp()
    enterLogin()
    await waitFor(() => expect(completeLogin).toBeDefined())
    act(() => {
      useAuthStore.getState().setSession(session('ADMIN', 'newer-token'))
      useAuthStore.getState().clearSession()
    })
    await act(async () => { completeLogin() })
    expect(useAuthStore.getState().token).toBeNull()
    expect(screen.getByRole('heading', { name: 'Welcome back.' })).toBeInTheDocument()
    expect(screen.queryByRole('alert')).not.toBeInTheDocument()
  })

  it('handles incorrect credentials without rendering raw backend details', async () => {
    mockApi((config) => response(config, { detail: 'private mysql://password' }, 401))
    renderApp()
    enterLogin()
    expect(await screen.findByText('Unable to sign in. Check your email, password, and store code.')).toBeInTheDocument()
    expect(screen.queryByText(/mysql/)).not.toBeInTheDocument()
    expect(useAuthStore.getState().token).toBeNull()
  })

  it.each([403, 422, 500])('sanitizes HTTP %i errors', async (status) => {
    mockApi((config) => response(config, { detail: 'sensitive traceback' }, status))
    renderApp()
    enterLogin()
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(screen.queryByText('sensitive traceback')).not.toBeInTheDocument()
    expect(useAuthStore.getState().token).toBeNull()
  })

  it('redirects an unauthenticated protected route to login', async () => {
    renderApp('/app/profile')
    expect(await screen.findByRole('heading', { name: 'Welcome back.' })).toBeInTheDocument()
    expect(requests).toHaveLength(0)
  })

  it('shows ADMIN navigation after verifying the database identity', async () => {
    useAuthStore.getState().setSession(session())
    renderApp('/app')
    expect(await screen.findByRole('link', { name: 'Users' })).toHaveAttribute('href', '/app/users')
    const navigation = screen.getByRole('navigation', { name: 'Main navigation' })
    for (const name of ['Dashboard', 'Products', 'Categories', 'Suppliers', 'Profile', 'System Status']) expect(within(navigation).getByRole('link', { name })).toBeInTheDocument()
  })

  it('uses the freshly verified CASHIER role instead of a stale ADMIN login role', async () => {
    useAuthStore.getState().setSession(session('ADMIN'))
    mockApi((config) => config.url === '/api/auth/me' ? response(config, identity('CASHIER')) : undefined)
    renderApp('/app')
    await screen.findByRole('heading', { name: 'Welcome, Test.' })
    expect(screen.queryByRole('link', { name: 'Users' })).not.toBeInTheDocument()
    expect(screen.queryByRole('link', { name: 'Manage users' })).not.toBeInTheDocument()
    expect(useAuthStore.getState().role).toBe('CASHIER')
  })

  it('denies a CASHIER directly visiting the users page', async () => {
    useAuthStore.getState().setSession(session('CASHIER'))
    mockApi((config) => config.url === '/api/auth/me' ? response(config, identity('CASHIER')) : undefined)
    renderApp('/app/users')
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument()
    expect(requests.some((request) => request.url === '/api/admin/users')).toBe(false)
  })

  it('renders real profile and current store details', async () => {
    useAuthStore.getState().setSession(session())
    renderApp('/app/profile')
    expect(await screen.findByText('test@example.test')).toBeInTheDocument()
    expect(screen.getByText('Asia/Karachi')).toBeInTheDocument()
    expect(screen.getByText(/tokens remain valid on the server until they expire/)).toBeInTheDocument()
  })

  it('logs out and clears the session and private query cache', async () => {
    useAuthStore.getState().setSession(session())
    const client = renderApp('/app')
    await screen.findByRole('heading', { name: 'Welcome, Test.' })
    client.setQueryData(['private-data'], { value: 'private' })
    fireEvent.click(screen.getAllByRole('button', { name: 'Log out' })[0])
    expect(await screen.findByRole('heading', { name: 'Welcome back.' })).toBeInTheDocument()
    expect(useAuthStore.getState().token).toBeNull()
    expect(useAuthStore.getState().user).toBeNull()
    expect(client.getQueryData(['private-data'])).toBeUndefined()
    expect(client.getQueryCache().getAll()).toHaveLength(0)
  })

  it('clears the session and redirects on a protected HTTP 401', async () => {
    useAuthStore.getState().setSession(session())
    mockApi((config) => config.url === '/api/admin/users' ? response(config, { detail: 'Unauthorized' }, 401) : undefined)
    renderApp('/app/users')
    expect(await screen.findByRole('heading', { name: 'Welcome back.' })).toBeInTheDocument()
    expect(screen.getByText('Your session has expired. Please sign in again.')).toBeInTheDocument()
    expect(useAuthStore.getState().token).toBeNull()
  })

  it('shows access denied for HTTP 403 while retaining the session', async () => {
    useAuthStore.getState().setSession(session())
    mockApi((config) => config.url === '/api/admin/users' ? response(config, { detail: 'Forbidden' }, 403) : undefined)
    renderApp('/app/users')
    expect(await screen.findByRole('heading', { name: 'Access denied' })).toBeInTheDocument()
    expect(useAuthStore.getState().token).toBe('test-bearer-token')
    expect(screen.getByRole('link', { name: 'Dashboard' })).toBeInTheDocument()
  })

  it('does not log out a newer session when an older HTTP request returns 401', async () => {
    let fail
    useAuthStore.getState().setSession(session('ADMIN', 'old-token'))
    mockApi((config) => new Promise((resolve, reject) => { fail = () => reject({ config, response: { status: 401 } }) }))
    const request = apiClient.get('/api/auth/me', { requiresAuth: true })
    const caught = request.catch((error) => error)
    await waitFor(() => expect(fail).toBeDefined())
    useAuthStore.getState().setSession(session('ADMIN', 'new-token'))
    fail()
    await caught
    expect(useAuthStore.getState().token).toBe('new-token')
  })

  it('distinguishes successive sessions even if the server returns the same bearer token', async () => {
    let fail
    useAuthStore.getState().setSession(session())
    mockApi((config) => new Promise((resolve, reject) => { fail = () => reject({ config, response: { status: 401 } }) }))
    const request = apiClient.get('/api/auth/me', { requiresAuth: true }).catch((error) => error)
    await waitFor(() => expect(fail).toBeDefined())
    useAuthStore.getState().setSession(session())
    fail()
    await request
    expect(useAuthStore.getState().token).toBe('test-bearer-token')
  })

  it('expires a session locally without making a protected HTTP request', async () => {
    useAuthStore.getState().setSession({ ...session(), expires_at: new Date(Date.now() - 1000).toISOString() })
    renderApp('/app')
    expect(await screen.findByRole('heading', { name: 'Welcome back.' })).toBeInTheDocument()
    expect(requests).toHaveLength(0)
    expect(useAuthStore.getState().token).toBeNull()
  })
})

describe('admin cashier creation', () => {
  it('loads users scoped by the backend, validates strong passwords, and creates a CASHIER without accepting a role/store ID', async () => {
    useAuthStore.getState().setSession(session())
    mockApi((config) => config.url === '/api/admin/users' && config.method === 'post' ? response(config, { ...member, id: 30, full_name: 'Test Cashier', role: 'CASHIER' }, 201) : undefined)
    renderApp('/app/users')
    expect(await screen.findByText('Store members')).toBeInTheDocument()
    expect(await screen.findByText('1 member')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Add cashier' }))
    fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Test Cashier' } })
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'cashier@example.test' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'weak' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create cashier' }))
    expect(await screen.findByText('Use at least 12 characters.')).toBeInTheDocument()
    expect(requests.some((request) => request.method === 'post')).toBe(false)
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Cashier Strong 7!' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create cashier' }))
    expect(await screen.findByText('Cashier account created for this store.')).toBeInTheDocument()
    expect(JSON.parse(requests.find((request) => request.method === 'post').data)).toEqual({ full_name: 'Test Cashier', email: 'cashier@example.test', password: 'Cashier Strong 7!' })
    expect(screen.queryByLabelText('Password')).not.toBeInTheDocument()
  })

  it('reports duplicate account errors without exposing backend internals', async () => {
    useAuthStore.getState().setSession(session())
    mockApi((config) => config.method === 'post' ? response(config, { detail: 'duplicate users_email secret' }, 409) : undefined)
    renderApp('/app/users')
    await screen.findByText('1 member')
    fireEvent.click(screen.getByRole('button', { name: 'Add cashier' }))
    fireEvent.change(screen.getByLabelText('Full name'), { target: { value: 'Test Cashier' } })
    fireEvent.change(screen.getByLabelText('Email address'), { target: { value: 'cashier@example.test' } })
    fireEvent.change(screen.getByLabelText('Password'), { target: { value: 'Cashier Strong 7!' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create cashier' }))
    expect(await screen.findByText('This account could not be created. Check the email address or contact your administrator.')).toBeInTheDocument()
    expect(screen.queryByText('duplicate users_email secret')).not.toBeInTheDocument()
  })
})
