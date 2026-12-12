import { ChevronLeft, ChevronRight, LoaderCircle, PackagePlus, SearchX } from 'lucide-react'
import { Link } from 'react-router-dom'
import { inventoryErrorMessage } from '../../api/inventory'
import { useIdentity } from '../auth/ProtectedRoute'

export const stockLabels = { NOT_INITIALIZED: 'Not initialized', OUT_OF_STOCK: 'Out of stock', LOW_STOCK: 'Low stock', IN_STOCK: 'In stock' }
export const expiryLabels = { EXPIRED: 'Expired', EXPIRING_3_DAYS: 'Within 3 days', EXPIRING_7_DAYS: 'Within 7 days', EXPIRING_30_DAYS: 'Within 30 days', FRESH: 'Fresh', NO_EXPIRY: 'No expiry date' }
export const movementLabels = { RECEIPT: 'Receipt', ADJUSTMENT_IN: 'Adjustment in', ADJUSTMENT_OUT: 'Adjustment out', DAMAGE: 'Damage', EXPIRY_DISPOSAL: 'Expiry disposal' }
export function InventoryBadge({ status }) {
  const tone = ['EXPIRED', 'OUT_OF_STOCK'].includes(status) ? 'bg-red-50 text-red-700' : ['LOW_STOCK', 'EXPIRING_3_DAYS', 'EXPIRING_7_DAYS'].includes(status) ? 'bg-amber-50 text-amber-800' : ['IN_STOCK', 'FRESH'].includes(status) ? 'bg-[#edf4e7] text-[#446437]' : 'bg-stone-100 text-stone-500'
  return <span className={`inline-block whitespace-nowrap rounded-full px-2.5 py-1 text-[10px] font-medium ${tone}`}>{stockLabels[status] || expiryLabels[status] || movementLabels[status] || status}</span>
}
export function InventoryHeader({ title, description }) {
  const { role } = useIdentity()
  const links = [{ path: '', title: 'Overview' }, { path: '/batches', title: 'Batches' }, ...(role === 'ADMIN' ? [{ path: '/receipts', title: 'Receipts' }, { path: '/movements', title: 'Movements' }, { path: '/adjustments', title: 'Adjustments' }, { path: '/alerts', title: 'Alerts' }] : [])]
  return <><p className="eyebrow">Physical inventory</p><div className="mb-6 mt-3 flex flex-wrap items-end justify-between gap-4"><div><h1 className="page-title">{title}</h1><p className="mt-3 max-w-2xl text-sm leading-6 text-stone-500">{description}</p></div>{role === 'ADMIN' && <Link to="/app/inventory/receive" className="primary-button"><PackagePlus size={16} aria-hidden="true" />Receive stock</Link>}</div><nav aria-label="Inventory navigation" className="mb-7 flex gap-2 overflow-x-auto border-b border-stone-200 pb-4">{links.map(({ path, title: label }) => <Link key={path} to={`/app/inventory${path}`} className="shrink-0 rounded-lg border border-stone-200 bg-white px-3.5 py-2 text-[11px] font-medium text-stone-600 hover:border-[#9db58b] hover:text-emerald-900">{label}</Link>)}</nav></>
}
export function InventoryLoading({ text = 'Loading inventory...' }) { return <p role="status" className="flex min-h-36 items-center justify-center gap-3 p-6 text-sm text-stone-500"><LoaderCircle size={19} className="animate-spin" aria-hidden="true" />{text}</p> }
export function InventoryError({ query }) { return <div className="p-6"><p role="alert" className="text-sm leading-6 text-red-700">{inventoryErrorMessage(query.error)}</p><button type="button" onClick={() => query.refetch()} className="secondary-button mt-4">Retry inventory</button></div> }
export function InventoryEmpty({ text = 'No records match these filters.' }) { return <div className="flex min-h-40 flex-col items-center justify-center p-8 text-center text-sm text-stone-500"><SearchX size={28} className="mb-4 text-stone-300" aria-hidden="true" />{text}</div> }
export function InventoryPagination({ data, page, setPage, pageSize, setPageSize, fetching }) {
  return <div className="flex flex-wrap items-center justify-between gap-4 border-t border-stone-100 px-5 py-4 text-[11px] text-stone-500"><label className="flex items-center gap-2">Rows per page<select aria-label="Rows per page" className="rounded-md border border-stone-200 bg-white px-2 py-1.5" value={pageSize} onChange={(event) => { setPageSize(Number(event.target.value)); setPage(1) }}>{[10, 20, 50, 100].map((size) => <option key={size}>{size}</option>)}</select></label><div className="flex items-center gap-4"><span aria-live="polite">Page {page} of {Math.max(1, data.total_pages)} | {data.total} total</span><button type="button" aria-label="Previous page" disabled={page <= 1 || fetching} onClick={() => setPage((value) => value - 1)} className="pagination-button"><ChevronLeft size={16} aria-hidden="true" /></button><button type="button" aria-label="Next page" disabled={page >= data.total_pages || fetching} onClick={() => setPage((value) => value + 1)} className="pagination-button"><ChevronRight size={16} aria-hidden="true" /></button></div></div>
}
export function inventoryTimestamp(value, timezone = 'Asia/Karachi') {
  const date = new Date(value)
  return Number.isNaN(date.getTime()) ? 'Unavailable' : new Intl.DateTimeFormat('en-PK', { dateStyle: 'medium', timeStyle: 'short', timeZone: timezone }).format(date)
}
