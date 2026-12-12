import { Database, Layers3, PlugZap, Server, CircleAlert, Check } from 'lucide-react'
import StatusBadge from './StatusBadge'

const icons = { server: Server, database: Database, layers: Layers3, plug: PlugZap }

export default function ServiceCard({ service, query }) {
  const Icon = icons[service.icon]
  const state = query.isPending ? 'loading' : query.isError ? 'unavailable' : 'connected'
  const checkedAt = query.data?.checkedAt
  return (
    <article aria-label={`${service.name} connection`} className="flex min-w-0 flex-col rounded-2xl border border-stone-200/80 bg-white p-5 shadow-[0_2px_3px_rgba(26,40,31,0.015)] xl:p-6">
      <div className="mb-5 flex items-center justify-between gap-2">
        <span className="flex h-11 w-11 items-center justify-center rounded-xl border border-stone-200/70 bg-stone-50 text-[#32624f]"><Icon aria-hidden="true" size={21} strokeWidth={1.6} /></span>
        <StatusBadge state={state} />
      </div>
      <p className="mb-1 text-[10px] font-semibold uppercase tracking-[0.13em] text-stone-500">{service.kind}</p>
      <h3 className="text-lg font-semibold tracking-tight text-stone-900">{service.name}</h3>
      <p className="mt-2 min-h-12 text-xs leading-5 text-stone-500">{service.description}</p>
      <div className="mt-5 border-t border-stone-100 pt-4" aria-live="polite">
        {query.isPending ? (
          <p className="text-xs text-stone-500">Waiting for a health response…</p>
        ) : query.isError ? (
          <p className="flex items-start gap-2 text-xs leading-5 text-amber-800">
            <CircleAlert aria-hidden="true" size={14} className="mt-0.5 shrink-0" />
            {query.error.message}
          </p>
        ) : (
          <p className="flex items-center gap-1.5 text-xs text-stone-600">
            <Check aria-hidden="true" size={14} className="text-emerald-700" />
            Health check passed
            <span className="ml-auto font-mono text-[10px] text-stone-400">{query.data.responseTime} ms</span>
          </p>
        )}
        <div className="mt-3 flex flex-wrap items-center justify-between gap-1 text-[10px] text-stone-400">
          <span className="font-mono">Port {service.port}</span>
          <span>{checkedAt ? `${query.isError ? 'Last success' : 'Checked'} ${new Date(checkedAt).toLocaleTimeString([], { hour: '2-digit', minute: '2-digit', second: '2-digit' })}` : 'No successful check yet'}</span>
        </div>
      </div>
    </article>
  )
}
