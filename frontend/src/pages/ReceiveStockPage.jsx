import { useState } from 'react'
import { useFieldArray, useForm, useWatch } from 'react-hook-form'
import { zodResolver } from '@hookform/resolvers/zod'
import { useQuery } from '@tanstack/react-query'
import { Link, useSearchParams } from 'react-router-dom'
import { CheckCircle2, Plus, Trash2 } from 'lucide-react'
import { catalogErrorMessage, fetchCatalog } from '../api/catalog'
import { FormField } from '../components/FormField'
import Modal from '../components/Modal'
import { useIdentity } from '../features/auth/ProtectedRoute'
import { formatPKR } from '../features/catalog/format'
import { lineCost, quantity, receiptCost } from '../features/inventory/decimal'
import { useInventoryProducts } from '../features/inventory/InventoryProductPicker'
import { InventoryHeader, InventoryLoading } from '../features/inventory/InventoryShared'
import { blankReceiptLine, receivingSchema } from '../features/inventory/validation'
import { useInventoryWrite } from '../features/inventory/useInventoryWrite'
import { useAuthStore } from '../store/useAuthStore'
import { ReceiptDetails } from './InventoryPage'

async function activeSuppliers(signal) {
  const items = []
  let page = 1, pages = 1
  do {
    const result = await fetchCatalog('suppliers', { page, page_size: 100, is_active: true, sort_by: 'name', sort_order: 'asc' }, signal)
    items.push(...result.items); pages = result.total_pages; page += 1
  } while (page <= pages)
  return items
}
export default function ReceiveStockPage() {
  const { store } = useIdentity()
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const [url] = useSearchParams()
  const operation = useInventoryWrite('receipts', store.id)
  const [reviewOpen, setReviewOpen] = useState(!!operation.intent)
  const [search, setSearch] = useState('')
  const [selectedProducts, setSelectedProducts] = useState({})
  const suppliers = useQuery({ queryKey: ['catalog', sessionVersion, store.id, 'suppliers', 'receiving-options'], queryFn: ({ signal }) => activeSuppliers(signal), retry: false })
  const products = useInventoryProducts(store.id, search, true)
  const draft = operation.intent?.payload
  const defaults = draft ? { supplier_id: String(draft.supplier_id), supplier_invoice_number: draft.supplier_invoice_number || '', items: draft.items.map((item) => ({ ...item, product_id: String(item.product_id), batch_number: item.batch_number || '', expiry_date: item.expiry_date || '' })) } : { supplier_id: '', supplier_invoice_number: '', items: [{ ...blankReceiptLine(), product_id: url.get('product_id') || '' }] }
  const form = useForm({ resolver: zodResolver(receivingSchema), defaultValues: defaults })
  const { fields, append, remove } = useFieldArray({ control: form.control, name: 'items' })
  const items = useWatch({ control: form.control, name: 'items' }) || []
  const supplierId = useWatch({ control: form.control, name: 'supplier_id' })
  const productOptions = [...new Map([...(products.data?.items || []), ...Object.values(selectedProducts)].map((item) => [item.id, item])).values()]
  const total = receiptCost(items)
  const locked = !!operation.intent
  function preview(values) {
    operation.preview(values, { supplier: suppliers.data?.find((item) => item.id === values.supplier_id)?.name || `Supplier #${values.supplier_id}`, products: Object.fromEntries(productOptions.map((item) => [item.id, item.name])) })
    setReviewOpen(true)
  }
  function closeReview() {
    if (['preview', 'rejected'].includes(operation.intent?.status)) operation.clear()
    setReviewOpen(false)
  }
  const intent = operation.intent
  return <><InventoryHeader title="Receive stock" description="Record a supplier delivery in one atomic transaction. Every line creates a separate traceable batch." />
    {intent?.status === 'success' ? <section className="rounded-2xl border border-[#dce6d4] bg-white p-6 md:p-8"><CheckCircle2 className="mb-4 text-emerald-700" size={28} aria-hidden="true" /><h2 className="mb-6 text-xl font-semibold text-stone-800">Stock received successfully</h2><ReceiptDetails record={intent.result} timezone={store.timezone} /><div className="mt-7 flex flex-wrap gap-3"><Link to="/app/inventory" className="primary-button">View updated inventory</Link><Link to="/app/inventory/receipts" className="secondary-button">Receiving history</Link><button type="button" onClick={() => { operation.clear(); form.reset({ supplier_id: '', supplier_invoice_number: '', items: [blankReceiptLine()] }); setReviewOpen(false) }} className="secondary-button">Receive another delivery</button></div></section> : <>
      {intent && !reviewOpen && <div className="mb-6 rounded-xl border border-amber-200 bg-amber-50 p-5"><h2 className="text-sm font-semibold text-amber-900">This receipt is awaiting confirmation</h2><p className="mt-2 text-xs leading-6 text-amber-900">The original details and request key are retained. Retry this request to check its result before receiving the delivery again.</p><button type="button" onClick={() => setReviewOpen(true)} className="secondary-button mt-4">Review pending receipt</button></div>}
      <form noValidate onSubmit={form.handleSubmit(preview)} className="rounded-2xl border border-stone-200 bg-white p-5 md:p-7"><fieldset disabled={locked || operation.pending}>
        <div className="mb-7 grid gap-5 sm:grid-cols-2"><div><label htmlFor="receipt-supplier" className="mb-2 block text-sm font-medium text-stone-700">Supplier *</label><select id="receipt-supplier" className="form-input" value={supplierId} {...form.register('supplier_id')} disabled={locked || suppliers.isPending || suppliers.isError} aria-invalid={!!form.formState.errors.supplier_id}><option value="">{suppliers.isPending ? 'Loading suppliers...' : 'Choose an active supplier'}</option>{(suppliers.data || []).map((item) => <option key={item.id} value={String(item.id)}>{item.name}</option>)}</select>{form.formState.errors.supplier_id && <p role="alert" className="mt-2 text-xs text-red-700">{form.formState.errors.supplier_id.message}</p>}{suppliers.isError && <p role="alert" className="mt-2 text-xs text-red-700">{catalogErrorMessage(suppliers.error)} <button type="button" className="underline" onClick={() => suppliers.refetch()}>Retry suppliers</button></p>}{suppliers.data?.length === 0 && <p className="mt-2 text-xs text-stone-500">Create or reactivate a supplier in Supplier Management first.</p>}</div><FormField id="receipt-invoice" label="Supplier invoice number" registration={form.register('supplier_invoice_number')} error={form.formState.errors.supplier_invoice_number} maxLength={128} hint="Optional business reference, preserved with the receipt." /></div>
        <div className="mb-6 flex flex-wrap items-end justify-between gap-4"><div><h2 className="text-base font-semibold text-stone-800">Delivery items</h2><p className="mt-2 text-xs leading-6 text-stone-500">A product may appear more than once for different batch numbers or expiry dates.</p></div><div className="w-full sm:w-72"><label htmlFor="receiving-product-search" className="filter-label">Search available products</label><input id="receiving-product-search" type="search" maxLength={200} value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Name, SKU, or barcode" className="form-input !text-xs" /></div></div>
        {products.isPending && <InventoryLoading text="Loading active products..." />}{products.isError && <p role="alert" className="mb-5 text-xs text-red-700">{catalogErrorMessage(products.error)} <button type="button" onClick={() => products.refetch()} className="underline">Retry products</button></p>}{products.data?.total > 100 && <p className="mb-4 text-xs text-stone-500">First 100 matching products shown. Narrow your search to find another item.</p>}
        <div className="space-y-5">{fields.map((field, index) => {
          const errors = form.formState.errors.items?.[index] || {}
          const cost = lineCost(items[index]?.quantity_received, items[index]?.purchase_cost)
          return <section aria-label={`Receipt line ${index + 1}`} key={field.id} className="rounded-xl border border-stone-200 bg-[#fcfcfa] p-4 md:p-5"><div className="mb-5 flex items-center justify-between gap-3"><h3 className="text-xs font-semibold text-stone-700">Item {index + 1}</h3><button type="button" aria-label={`Remove item ${index + 1}`} disabled={fields.length === 1} className="row-action disabled:opacity-30" onClick={() => remove(index)}><Trash2 size={15} aria-hidden="true" /></button></div><div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3"><div className="sm:col-span-2 xl:col-span-1"><label htmlFor={`receipt-product-${index}`} className="mb-2 block text-sm font-medium text-stone-700">Product {index + 1} *</label><select id={`receipt-product-${index}`} className="form-input" value={items[index]?.product_id || ''} aria-invalid={!!errors.product_id} {...form.register(`items.${index}.product_id`, { onChange: (event) => { const selected = productOptions.find((item) => String(item.id) === event.target.value); if (selected) { setSelectedProducts((previous) => ({ ...previous, [selected.id]: selected })); if (!form.getValues(`items.${index}.purchase_cost`)) form.setValue(`items.${index}.purchase_cost`, selected.purchase_price) } } })}><option value="">Choose an active product</option>{items[index]?.product_id && !productOptions.some((item) => String(item.id) === items[index].product_id) && <option value={items[index].product_id}>Selected product #{items[index].product_id}</option>}{productOptions.map((item) => <option key={item.id} value={String(item.id)}>{item.name} | {item.sku}</option>)}</select>{errors.product_id && <p role="alert" className="mt-2 text-xs text-red-700">{errors.product_id.message}</p>}</div><FormField id={`receipt-quantity-${index}`} label={`Quantity ${index + 1} *`} registration={form.register(`items.${index}.quantity_received`)} error={errors.quantity_received} inputMode="decimal" maxLength={16} placeholder="0.000" /><FormField id={`receipt-cost-${index}`} label={`Unit purchase cost ${index + 1} (PKR) *`} registration={form.register(`items.${index}.purchase_cost`)} error={errors.purchase_cost} inputMode="decimal" maxLength={13} placeholder="0.00" /><FormField id={`receipt-batch-${index}`} label={`Batch number ${index + 1}`} registration={form.register(`items.${index}.batch_number`)} error={errors.batch_number} maxLength={100} /><FormField id={`receipt-expiry-${index}`} label={`Expiry date ${index + 1}`} type="date" registration={form.register(`items.${index}.expiry_date`)} error={errors.expiry_date} /><div className="flex flex-col justify-center"><p className="text-xs text-stone-500">Line total</p><p className="mt-2 text-base font-semibold tabular-nums text-stone-800">{cost === null ? 'Enter quantity and cost' : formatPKR(cost)}</p></div></div></section>
        })}</div>{form.formState.errors.items?.root && <p role="alert" className="mt-3 text-xs text-red-700">{form.formState.errors.items.root.message}</p>}
        <button type="button" className="secondary-button mt-5" disabled={fields.length >= 100} onClick={() => append(blankReceiptLine())}><Plus size={15} aria-hidden="true" />Add delivery item</button>
        <div className="mt-7 flex flex-wrap items-end justify-between gap-5 border-t border-stone-100 pt-6"><div><p className="text-xs text-stone-500">Total receipt cost</p><p className="mt-2 text-2xl font-semibold tracking-tight text-stone-800" aria-live="polite">{total === null ? 'Complete the delivery items' : formatPKR(total)}</p><p className="mt-2 text-[10px] text-stone-400">Exact decimal amounts; each line rounded to two cost decimals.</p></div><button type="submit" disabled={suppliers.isPending || suppliers.isError || products.isPending || products.isError} className="primary-button">Preview receipt</button></div>
      </fieldset></form>
    </>}
    {reviewOpen && intent && intent.status !== 'success' && <Modal title="Confirm stock receipt" onClose={closeReview} busy={operation.pending} wide><p className="text-sm leading-6 text-stone-600">Receive this delivery from <strong>{intent.labels?.supplier}</strong>{intent.payload.supplier_invoice_number ? `, invoice ${intent.payload.supplier_invoice_number}` : ''}? All lines will succeed together or roll back together.</p><div className="mt-5 overflow-x-auto"><table className="catalog-table"><thead><tr>{['Product', 'Quantity', 'Unit cost', 'Batch', 'Expiry', 'Line total'].map((label) => <th key={label} scope="col">{label}</th>)}</tr></thead><tbody>{intent.payload.items.map((item, index) => <tr key={index}><td>{intent.labels?.products?.[item.product_id] || `Product #${item.product_id}`}</td><td>{quantity(item.quantity_received)}</td><td className="whitespace-nowrap">{formatPKR(item.purchase_cost)}</td><td>{item.batch_number || 'Separate unnumbered batch'}</td><td>{item.expiry_date || 'No expiry date'}</td><td className="whitespace-nowrap">{formatPKR(lineCost(item.quantity_received, item.purchase_cost))}</td></tr>)}</tbody></table></div><p className="mt-5 text-right text-lg font-semibold text-stone-800">Total: {formatPKR(receiptCost(intent.payload.items))}</p>{intent.error && <p role="alert" className="mt-5 rounded-lg bg-amber-50 p-4 text-xs leading-6 text-amber-900">{intent.error} {intent.status !== 'rejected' && 'The exact original request key and payload will be reused.'}</p>}{!['preview', 'rejected'].includes(intent.status) && <p className="mt-4 text-[11px] leading-6 text-stone-500">This request is retained during this login only. After reloading or signing out, review receiving and movement history before entering the same operation again.</p>}<div className="mt-6 flex flex-wrap justify-end gap-3">{['preview', 'rejected'].includes(intent.status) && <button type="button" className="secondary-button" disabled={operation.pending} onClick={closeReview}>Back to edit</button>}<button type="button" className="primary-button" disabled={operation.pending} onClick={operation.confirm}>{operation.pending ? 'Confirming receipt...' : intent.status === 'preview' ? 'Confirm receipt' : 'Retry same receipt'}</button></div></Modal>}
  </>
}
