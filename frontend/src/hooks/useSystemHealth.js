import { useQueries } from '@tanstack/react-query'
import { fetchHealth } from '../api/health'
import { services } from '../features/system/services'
import { usePreferences } from '../store/usePreferences'

export function useSystemHealth() {
  const autoRefresh = usePreferences((state) => state.autoRefresh)
  const queries = useQueries({
    queries: services.map((service) => ({
      queryKey: ['health', service.id],
      queryFn: ({ signal }) => fetchHealth(service, signal),
      retry: false,
      staleTime: 10_000,
      refetchInterval: autoRefresh ? 30_000 : false,
      refetchOnWindowFocus: false,
    })),
  })
  return {
    checks: services.map((service, index) => ({ service, query: queries[index] })),
    isFetching: queries.some((query) => query.isFetching),
    connectedCount: queries.filter((query) => query.isSuccess && !query.isError).length,
    pendingCount: queries.filter((query) => query.isPending).length,
    failedCount: queries.filter((query) => query.isError).length,
    refresh: () => Promise.all(queries.map((query) => query.refetch())),
  }
}
