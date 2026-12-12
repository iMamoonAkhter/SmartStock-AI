import { QueryClient, QueryClientProvider } from '@tanstack/react-query'
import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { apiClient } from '../../api/client'
import { services } from './services'
import { usePreferences } from '../../store/usePreferences'
import SystemConnectivity from './SystemConnectivity'

function success(url) {
  return Promise.resolve({ data: { status: 'ok', service: services.find((service) => service.endpoint === url).expectedService } })
}
function renderConnectivity() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false, gcTime: 0 } } })
  render(<QueryClientProvider client={client}><MemoryRouter><SystemConnectivity /></MemoryRouter></QueryClientProvider>)
  return client
}
beforeEach(() => usePreferences.setState({ autoRefresh: false }))
afterEach(() => vi.restoreAllMocks())

describe('system connectivity', () => {
  it('shows loading until real responses arrive', () => {
    vi.spyOn(apiClient, 'get').mockReturnValue(new Promise(() => {}))
    const client = renderConnectivity()
    expect(screen.getByText('Checking your environment')).toBeInTheDocument()
    expect(screen.getAllByText('Checking')).toHaveLength(4)
    expect(screen.queryByText('Connected')).not.toBeInTheDocument()
    client.clear()
  })
  it('shows successful HTTP responses and refreshes all four checks', async () => {
    const get = vi.spyOn(apiClient, 'get').mockImplementation(success)
    const client = renderConnectivity()
    expect(await screen.findByText('All systems connected')).toBeInTheDocument()
    expect(screen.getAllByText('Connected')).toHaveLength(4)
    fireEvent.click(screen.getByRole('button', { name: 'Refresh status' }))
    await waitFor(() => expect(get).toHaveBeenCalledTimes(8))
    client.clear()
  })
  it('keeps a failed dependency unavailable even when other services respond', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation((url) => url.endsWith('/database') ? Promise.reject({ response: { status: 503 } }) : success(url))
    const client = renderConnectivity()
    expect(await screen.findByText('Some services need attention')).toBeInTheDocument()
    expect(screen.getByText('3 of 4 services connected')).toBeInTheDocument()
    expect(screen.getByText('Unavailable')).toBeInTheDocument()
    client.clear()
  })
  it('does not show stale cached success as connected after a refresh fails', async () => {
    const get = vi.spyOn(apiClient, 'get').mockImplementation(success)
    const client = renderConnectivity()
    await screen.findByText('All systems connected')
    get.mockRejectedValue({ response: { status: 503 } })
    fireEvent.click(screen.getByRole('button', { name: 'Refresh status' }))
    await waitFor(() => expect(screen.getAllByText('Unavailable')).toHaveLength(4))
    expect(screen.getByText('0 of 4 services connected')).toBeInTheDocument()
    expect(screen.queryByText('Connected')).not.toBeInTheDocument()
    client.clear()
  })
  it('allows pausing and resuming automatic checks', async () => {
    vi.spyOn(apiClient, 'get').mockImplementation(success)
    const client = renderConnectivity()
    const toggle = screen.getByRole('switch', { name: 'Auto-refresh' })
    expect(toggle).toHaveAttribute('aria-checked', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-checked', 'true')
    await screen.findByText('All systems connected')
    client.clear()
  })
})
