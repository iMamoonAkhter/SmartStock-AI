import { LoaderCircle } from 'lucide-react'

export default function StatusBadge({ state }) {
  const labels = { loading: 'Checking', connected: 'Connected', unavailable: 'Unavailable' }
  const colors = { loading: 'bg-stone-100 text-stone-600', connected: 'bg-emerald-50 text-emerald-800', unavailable: 'bg-amber-50 text-amber-900' }
  return (
    <span className={`inline-flex shrink-0 items-center gap-1.5 rounded-full px-2.5 py-1 text-[11px] font-semibold ${colors[state]}`}>
      {state === 'loading' ? <LoaderCircle aria-hidden="true" size={12} className="animate-spin" /> : <span className={`h-1.5 w-1.5 rounded-full ${state === 'connected' ? 'bg-emerald-600' : 'bg-amber-600'}`} />}
      {labels[state]}
    </span>
  )
}
