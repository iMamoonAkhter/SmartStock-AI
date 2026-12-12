import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchPosSales } from '../api/pos'
import { useIdentity } from '../features/auth/ProtectedRoute'
import { formatPKR } from '../features/catalog/format'
import { MlPagination } from '../features/ml/MlShared'
import { PosError, PosHeader, PosLoading } from '../features/pos/PosShared'
import { useAuthStore } from '../store/useAuthStore'

export default function PosSalesPage() {
  const { store, role } = useIdentity()
  const version = useAuthStore((state) => state.sessionVersion)
  const [page, setPage] = useState(1)
  const [values, setValues] = useState({ search: '', date_from: '', date_to: '' })
  const [filters, setFilters] = useState({})
  const params = { ...filters, page, page_size: 20 }
  const query = useQuery({ queryKey: ['pos', version, store.id, 'sales', params], queryFn: ({ signal }) => fetchPosSales(params, signal), retry: false, staleTime: 0 })
  return <><PosHeader title={role === 'ADMIN' ? 'Store sales' : 'My receipts'} description={role === 'ADMIN' ? 'Completed cash sales for the current store, with original receipts and linked audited refunds.' : 'Your own completed cash sales in the current store. Other cashier receipts and administrative returns remain private.'} /><section className="overflow-hidden rounded-2xl border border-stone-200 bg-white"><form className="grid gap-4 border-b border-stone-100 p-5 sm:grid-cols-2 lg:grid-cols-[2fr_1fr_1fr_auto]" onSubmit={(event) => { event.preventDefault(); setFilters(Object.fromEntries(Object.entries(values).filter(([, value]) => value.trim()))); setPage(1) }}>{[['search', 'Receipt number or product'], ['date_from', 'Sale date from'], ['date_to', 'Sale date through']].map(([name, label]) => <div key={name}><label htmlFor={`pos-history-${name}`} className="filter-label">{label}</label><input id={`pos-history-${name}`} className="form-input" type={name === 'search' ? 'text' : 'date'} maxLength={name === 'search' ? 100 : undefined} value={values[name]} onChange={(event) => setValues((old) => ({ ...old, [name]: event.target.value }))} /></div>)}<button className="secondary-button self-end" type="submit">Filter receipts</button></form>{query.isPending ? <PosLoading>Loading saved cash receipts...</PosLoading> : query.isError ? <PosError query={query} label="Retry receipts" /> : <><div className="overflow-x-auto"><table className="catalog-table" aria-label="Saved POS receipts"><thead><tr><th>Receipt / date</th><th>Cashier</th><th>Original total</th><th>Refunded / net</th><th>View</th></tr></thead><tbody>{query.data.items.length ? query.data.items.map((sale) => <tr key={sale.id}><td><p className="font-semibold">{sale.receipt_number}</p><p className="mt-2 text-[10px] text-stone-500">{sale.business_date} · POS_LIVE</p></td><td>{sale.created_by_name}</td><td>{formatPKR(sale.total)}</td><td>{formatPKR(sale.refunded_total)} refunded<p className="mt-2 text-[10px] text-stone-500">{formatPKR(sale.net_total)} net</p></td><td><Link className="text-xs font-semibold text-emerald-800 hover:underline" to={`/app/pos/sales/${sale.id}`}>Open {sale.receipt_number}</Link></td></tr>) : <tr><td colSpan={5} className="!py-10 text-center text-stone-500">No completed POS receipts match. Imported history is a separate source.</td></tr>}</tbody></table></div><MlPagination data={query.data} setPage={setPage} name="POS receipts" /></>}</section></>
}
