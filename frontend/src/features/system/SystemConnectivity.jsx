import { Activity, ArrowUpRight, CircleAlert, RefreshCw, ShieldCheck } from 'lucide-react'
import { Link } from 'react-router-dom'
import ServiceCard from '../../components/ServiceCard'
import { useSystemHealth } from '../../hooks/useSystemHealth'
import { usePreferences } from '../../store/usePreferences'

export default function SystemConnectivity({ detailed = false }) {
  const { checks, isFetching, connectedCount, pendingCount, failedCount, refresh } = useSystemHealth()
  const autoRefresh = usePreferences((state) => state.autoRefresh)
  const toggleAutoRefresh = usePreferences((state) => state.toggleAutoRefresh)
  const summary = pendingCount ? 'Checking your environment' : failedCount ? 'Some services need attention' : 'All systems connected'
  const SummaryIcon = failedCount ? CircleAlert : pendingCount ? Activity : ShieldCheck
  return (
    <section aria-labelledby="connectivity-heading">
      <div className="mb-6 flex flex-wrap items-end justify-between gap-4">
        <div>
          <div className="flex items-center gap-2">
            <h2 id="connectivity-heading" className="text-lg font-semibold tracking-tight text-stone-900">System connectivity</h2>
            <span className="rounded bg-white px-1.5 py-0.5 text-[10px] font-medium text-stone-500 ring-1 ring-stone-200">Live</span>
          </div>
          <p className="mt-1.5 text-xs text-stone-500">Real health checks from your local services.</p>
        </div>
        <div className="flex flex-wrap items-center gap-4">
          <button type="button" role="switch" aria-checked={autoRefresh} onClick={toggleAutoRefresh} className="flex items-center gap-2 text-[11px] text-stone-500">
            <span className={`relative h-[18px] w-8 rounded-full transition-colors ${autoRefresh ? 'bg-[#42694b]' : 'bg-stone-300'}`}>
              <span className={`absolute top-[3px] h-3 w-3 rounded-full bg-white transition-transform ${autoRefresh ? 'translate-x-[17px]' : 'translate-x-[3px]'}`} />
            </span>
            Auto-refresh
          </button>
          <button type="button" onClick={refresh} disabled={isFetching} className="inline-flex items-center gap-2 rounded-lg border border-stone-200 bg-white px-3 py-2 text-[11px] font-semibold text-stone-700 transition-colors hover:bg-stone-50 disabled:cursor-wait disabled:opacity-60">
            <RefreshCw aria-hidden="true" size={13} className={isFetching ? 'animate-spin' : ''} />
            {isFetching ? 'Checking…' : 'Refresh status'}
          </button>
        </div>
      </div>
      <div role="status" className={`mb-5 flex flex-wrap items-center justify-between gap-3 rounded-xl border px-4 py-3 ${failedCount ? 'border-amber-200/70 bg-amber-50/60' : 'border-[#dce6d4] bg-[#eff4e9]'}`}>
        <div className="flex items-center gap-2.5">
          <SummaryIcon aria-hidden="true" size={17} className={failedCount ? 'text-amber-700' : 'text-[#4e7045]'} />
          <span className={`text-xs font-medium ${failedCount ? 'text-amber-900' : 'text-[#3b5c35]'}`}>{summary}</span>
        </div>
        <span className="text-[11px] text-stone-500">{connectedCount} of {checks.length} services connected</span>
      </div>
      <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        {checks.map(({ service, query }) => <ServiceCard key={service.id} service={service} query={query} />)}
      </div>
      <div className="mt-4 flex flex-wrap items-center justify-between gap-3 text-[10px] text-stone-400">
        <span>{autoRefresh ? 'Automatically checks every 30 seconds while this tab is active.' : 'Auto-refresh is paused. Use Refresh status to check services.'}</span>
        {!detailed && (
          <Link to="/connectivity" className="flex items-center gap-1 font-medium text-[#46604b]">
            View connection details <ArrowUpRight aria-hidden="true" size={12} />
          </Link>
        )}
      </div>
      {detailed && (
        <div className="mt-8 rounded-2xl border border-stone-200 bg-white p-5 md:p-6">
          <h3 className="text-sm font-semibold text-stone-800">Health-check endpoints</h3>
          <p className="mt-2 text-xs leading-5 text-stone-500">MySQL is checked with SELECT 1 and Redis with PING through FastAPI. An unavailable dependency does not stop the application health endpoint.</p>
          <ul className="mt-5 divide-y divide-stone-100">
            {checks.map(({ service }) => (
              <li key={service.id} className="flex flex-wrap items-center justify-between gap-2 py-3 text-xs">
                <span className="font-medium text-stone-700">{service.name}</span>
                <a href={service.endpoint} target="_blank" rel="noreferrer" className="flex items-center gap-2 break-all font-mono text-[11px] text-emerald-800 hover:underline">
                  GET {service.endpoint}<ArrowUpRight aria-hidden="true" size={12} />
                </a>
              </li>
            ))}
          </ul>
        </div>
      )}
    </section>
  )
}
