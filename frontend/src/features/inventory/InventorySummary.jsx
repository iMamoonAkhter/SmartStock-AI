import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchInventorySummary } from '../../api/inventory'
import { useAuthStore } from '../../store/useAuthStore'
import { quantity } from './decimal'
import { InventoryError, InventoryLoading } from './InventoryShared'

export default function InventorySummary({ storeId, compact = false }) {
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const summary = useQuery({ queryKey: ['inventory', sessionVersion, storeId, 'summary'], queryFn: ({ signal }) => fetchInventorySummary(signal), retry: false })
  const cards = compact ? [['low_stock_products', 'Low-stock products', '/alerts?kind=low_stock'], ['out_of_stock_products', 'Out-of-stock products', '/alerts?kind=out_of_stock'], ['expiring_batches', 'Expiring batches (30 days)', '/alerts?kind=expiring_30'], ['recently_received_units', 'Units received (7 days)', '/receipts']] : [['on_hand_units', 'Physical on-hand units', ''], ['sellable_units', 'Sellable units', ''], ['out_of_stock_products', 'Out-of-stock products', '/alerts?kind=out_of_stock'], ['low_stock_products', 'Low-stock products', '/alerts?kind=low_stock'], ['expiring_batches', 'Expiring batches (30 days)', '/alerts?kind=expiring_30'], ['expired_batches', 'Expired batches', '/alerts?kind=expired']]
  return <section aria-label="Inventory statistics" className="mb-8">{summary.isPending ? <InventoryLoading text="Loading inventory statistics..." /> : summary.isError ? <div className="rounded-2xl border border-stone-200 bg-white"><InventoryError query={summary} /></div> : <><div className={`grid gap-4 sm:grid-cols-2 ${compact ? 'xl:grid-cols-4' : 'xl:grid-cols-3'}`}>{cards.map(([key, title, path]) => <Link key={key} to={`/app/inventory${path}`} className="rounded-2xl border border-stone-200/80 bg-white p-5 transition-colors hover:border-[#a5b895]"><p className="text-[11px] text-stone-500">{title}</p><p className="mt-4 text-2xl font-semibold tracking-tight text-stone-800">{typeof summary.data[key] === 'string' ? quantity(summary.data[key]) : summary.data[key]}</p></Link>)}</div><p className="mt-3 text-[10px] leading-5 text-stone-400">Store date: {summary.data.store_date} ({summary.data.timezone}). Expiry today is sellable. Low stock includes zero sellable stock.</p></>}</section>
}
