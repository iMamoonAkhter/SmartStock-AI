import { lazy, Suspense } from 'react'
import { useQuery } from '@tanstack/react-query'
import { AlertTriangle, LoaderCircle } from 'lucide-react'
import { catalogErrorMessage, fetchCatalogDetail } from '../../api/catalog'
import Modal from '../../components/Modal'
import { useAuthStore } from '../../store/useAuthStore'
import { formatPKR, formatTimestamp } from './format'
import { useCatalogWrite } from './useCatalogWrite'
import ProductStock from '../inventory/ProductStock'

// Listing and read-only details do not need the edit form's validation stack.
const CatalogForm = lazy(() => import('./CatalogForm'))

export function ActiveBadge({ active }) {
  return <span className={`inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-[10px] font-medium ${active ? 'bg-[#edf4e7] text-[#446437]' : 'bg-stone-100 text-stone-500'}`}><span aria-hidden="true" className={`h-1.5 w-1.5 rounded-full ${active ? 'bg-[#77965d]' : 'bg-stone-400'}`} />{active ? 'Active' : 'Inactive'}</span>
}
function Details({ kind, record, storeId }) {
  const fields = kind === 'products' ? [['SKU', record.sku], ['Barcode', record.barcode], ['Category', record.category_name], ['Purchase price', formatPKR(record.purchase_price)], ['Selling price', formatPKR(record.selling_price)], ['Minimum stock', record.minimum_stock], ['Unit', record.unit], ['Description', record.description]] : kind === 'suppliers' ? [['Phone', record.phone], ['Email', record.email], ['Address', record.address]] : [['Description', record.description]]
  return <><div className="mb-6 flex flex-wrap items-center justify-between gap-3"><h3 className="break-words text-xl font-semibold text-stone-900">{record.name}</h3><ActiveBadge active={record.is_active} /></div><dl className="grid gap-x-7 gap-y-5 sm:grid-cols-2">{[...fields, ['Created', formatTimestamp(record.created_at)], ['Updated', formatTimestamp(record.updated_at)]].map(([label, value]) => <div key={label} className={['Description', 'Address'].includes(label) ? 'sm:col-span-2' : ''}><dt className="text-[10px] font-semibold uppercase tracking-wider text-stone-400">{label}</dt><dd className="mt-2 whitespace-pre-wrap break-words text-sm leading-6 text-stone-700">{value || 'Not provided'}</dd></div>)}</dl>{kind === 'products' && <ProductStock record={record} storeId={storeId} />}</>
}
export default function CatalogDialog({ kind, action, storeId, onClose, categories = [], optionsPending, optionsError, retryOptions }) {
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const singular = kind === 'categories' ? 'category' : kind === 'products' ? 'product' : 'supplier'
  const detail = useQuery({ queryKey: ['catalog', sessionVersion, storeId, kind, 'detail', action.id], queryFn: ({ signal }) => fetchCatalogDetail(kind, action.id, signal), enabled: !!action.id, retry: false, staleTime: 0 })
  const operation = useCatalogWrite(kind, storeId, onClose)
  const title = action.mode === 'create' ? `Add ${singular}` : action.mode === 'edit' ? `Edit ${singular}` : action.mode === 'deactivate' ? `Deactivate ${singular}?` : `${singular[0].toUpperCase()}${singular.slice(1)} details`
  return <Modal title={title} onClose={onClose} busy={operation.pending} wide={kind === 'products' && ['create', 'edit'].includes(action.mode)}>
    {action.id && (detail.isPending || !detail.isFetchedAfterMount) ? <div role="status" className="flex items-center gap-3 py-10 text-sm text-stone-500"><LoaderCircle size={18} className="animate-spin" aria-hidden="true" />Loading {singular}…</div>
      : action.id && detail.isError ? <div role="alert"><p className="text-sm text-red-700">{catalogErrorMessage(detail.error)}</p><button type="button" onClick={() => detail.refetch()} className="secondary-button mt-5">Try again</button></div>
        : action.mode === 'view' ? <Details kind={kind} record={detail.data} storeId={storeId} />
          : action.mode === 'deactivate' ? <><div className="mb-5 flex items-start gap-3"><AlertTriangle className="shrink-0 text-amber-600" size={23} aria-hidden="true" /><div><p className="break-words text-sm leading-6 text-stone-700">Deactivate <strong>{detail.data.name}</strong>?</p><p className="mt-2 text-xs leading-6 text-stone-500">The record and its historical references will be preserved. You can reactivate it by editing its status.{kind === 'categories' && ' Existing products keep their category; it cannot be selected for new active products.'}</p></div></div>{operation.error && <p role="alert" className="mb-5 text-sm text-red-700">{operation.error}</p>}<div className="flex justify-end gap-3"><button type="button" disabled={operation.pending} onClick={onClose} className="secondary-button">Cancel</button><button type="button" disabled={operation.pending || !detail.data.is_active} onClick={() => operation.write({ id: action.id, deactivate: true })} className="danger-button">{operation.pending ? 'Deactivating…' : 'Confirm deactivation'}</button></div></>
            : <Suspense fallback={<p role="status" className="py-10 text-sm text-stone-500">Loading catalog form...</p>}><CatalogForm kind={kind} record={detail.data} categories={categories} optionsPending={optionsPending} optionsError={optionsError} retryOptions={retryOptions} pending={operation.pending} error={operation.error} onCancel={onClose} onSubmit={(values) => operation.write({ id: action.id, values })} /></Suspense>}
  </Modal>
}
