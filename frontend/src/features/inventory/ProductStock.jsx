import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchProductStock } from '../../api/inventory'
import { useAuthStore } from '../../store/useAuthStore'
import { quantity } from './decimal'
import { InventoryBadge, InventoryError, InventoryLoading } from './InventoryShared'

export function ProductStockLinks({ productId, active = true, compact = false }) {
  return <div className={`flex flex-wrap gap-x-3 gap-y-2 ${compact ? 'mt-2 text-[10px]' : 'mt-5 text-xs'} font-medium text-emerald-800`}><Link to={`/app/inventory?product_id=${productId}`} className="hover:underline">View stock</Link><Link to={`/app/inventory/batches?product_id=${productId}`} className="hover:underline">View batches</Link>{active && <Link to={`/app/inventory/receive?product_id=${productId}`} className="hover:underline">Receive stock</Link>}<Link to={`/app/inventory/movements?product_id=${productId}`} className="hover:underline">View movements</Link></div>
}
export default function ProductStock({ record, storeId }) {
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const stock = useQuery({ queryKey: ['inventory', sessionVersion, storeId, 'product-stock', record.id], queryFn: ({ signal }) => fetchProductStock(record.id, signal), retry: false })
  return <section aria-label="Product inventory" className="mt-6 rounded-xl border border-stone-200 bg-stone-50 p-4">{stock.isPending ? <InventoryLoading text="Loading product stock..." /> : stock.isError ? <InventoryError query={stock} /> : <><div className="flex flex-wrap items-center justify-between gap-3"><h4 className="text-sm font-semibold text-stone-700">Physical inventory</h4><InventoryBadge status={stock.data.status} /></div><dl className="mt-4 grid grid-cols-3 gap-3 text-xs">{[['On hand', 'on_hand_stock'], ['Sellable', 'sellable_stock'], ['Expired', 'expired_stock']].map(([label, key]) => <div key={key}><dt className="text-stone-500">{label}</dt><dd className="mt-2 font-semibold text-stone-700">{quantity(stock.data[key])} {record.unit}</dd></div>)}</dl><p className="mt-4 text-[11px] leading-5 text-stone-500">Minimum stock: {quantity(stock.data.minimum_stock)} {record.unit}. Quantities come from batch balances; every change requires an audited transaction.</p><ProductStockLinks productId={record.id} active={record.is_active} /></>}</section>
}
