import { useEffect, useRef, useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { useNavigate } from 'react-router-dom'
import { Barcode, Search, ShoppingBasket, Trash2 } from 'lucide-react'
import { posErrorMessage, quotePosSale, searchPosCatalog } from '../api/pos'
import { useIdentity } from '../features/auth/ProtectedRoute'
import { formatPKR } from '../features/catalog/format'
import { lineCost, quantity } from '../features/inventory/decimal'
import { cashChange, cartTotal, posMoney, posQuantity, scanText, searchText } from '../features/pos/decimal'
import { PosError, PosHeader, PosIntentReview, PosLoading } from '../features/pos/PosShared'
import usePosWrite from '../features/pos/usePosWrite'
import { useAuthStore } from '../store/useAuthStore'
import { usePosWorkspace } from '../store/usePosWorkspace'
import Modal from '../components/Modal'

const emptyCart = { items: [], cash: '' }
export default function PosPage() {
  const { store } = useIdentity()
  const version = useAuthStore((state) => state.sessionVersion)
  const scope = `${version}:${store.id}`
  const cart = usePosWorkspace((state) => state.carts[scope]) || emptyCart
  const navigate = useNavigate()
  const write = usePosWrite('sale', store.id, null, (sale) => navigate(`/app/pos/sales/${sale.id}`))
  const [scan, setScan] = useState('')
  const [scanFeedback, setScanFeedback] = useState('')
  const [scanError, setScanError] = useState(null)
  const [scanCount, setScanCount] = useState(0)
  const [search, setSearch] = useState('')
  const [searchTerm, setSearchTerm] = useState(null)
  const [manualQuantity, setManualQuantity] = useState('1.000')
  const [error, setError] = useState(null)
  const [quoting, setQuoting] = useState(false)
  const [clearing, setClearing] = useState(false)
  const scanner = useRef(null)
  const queue = useRef([])
  const draining = useRef(false)
  const mounted = useRef(false)
  const requests = useRef(new Set())
  const quoteLock = useRef(false)
  const frozen = Boolean(write.intent) || quoting
  useEffect(() => { const activeRequests = requests.current; mounted.current = true; scanner.current?.focus(); return () => { mounted.current = false; queue.current = []; for (const controller of activeRequests) controller.abort() } }, [])
  const searchQuery = useQuery({ queryKey: ['pos', version, store.id, 'catalog', searchTerm], queryFn: ({ signal }) => searchPosCatalog({ query: searchTerm, exact: false, page: 1, page_size: 20 }, signal), enabled: searchTerm !== null, retry: false, staleTime: 0 })
  function current(auth) { const next = useAuthStore.getState(); return mounted.current && next.token === auth.token && next.sessionVersion === version && next.store?.id === store.id && next.role === auth.role }
  function focusScan() { scanner.current?.focus() }
  function addProduct(product, amount) {
    if (quoteLock.current || usePosWorkspace.getState().intents[`${scope}:sale`]) return
    if (cart.items.length >= 100 && !cart.items.some((item) => item.id === product.id)) { setError('A cart may contain at most 100 distinct products.'); return }
    usePosWorkspace.getState().add(scope, product, amount)
    setError(null); focusScan()
  }
  async function drainScans() {
    if (draining.current) return
    draining.current = true
    const auth = useAuthStore.getState()
    try {
      while (queue.current.length && current(auth)) {
        const text = queue.current.shift()
        const controller = new AbortController(); requests.current.add(controller)
        try {
          const result = await searchPosCatalog({ query: text, exact: true, page: 1, page_size: 20 }, controller.signal)
          if (!current(auth)) return
          if (result.items.length !== 1 || result.total !== 1) { setScanError(result.total ? 'This scan is ambiguous. Select a product using manual search.' : 'No exact SKU or barcode match. Use manual search to find an existing product.'); continue }
          addProduct(result.items[0], '1.000')
          setScanError(null); setScanFeedback(`Added ${result.items[0].name}. Scan ${text} processed.`)
        } catch (failure) { if (current(auth)) setScanError(posErrorMessage(failure)) }
        finally { requests.current.delete(controller); if (current(auth)) setScanCount(queue.current.length) }
      }
    } finally { draining.current = false; if (current(auth)) { setScanCount(0); focusScan() } }
  }
  function submitScan(event) {
    event.preventDefault()
    if (frozen || quoteLock.current) return
    const text = scanText(scanner.current?.value ?? scan)
    if (text === null) { setScanError('Use at most 100 printable characters for a barcode or SKU.'); return }
    if (!text) return
    if (queue.current.length >= 20) { setScanError('The scan queue is busy. Wait for acknowledgement before scanning more items.'); return }
    setScan(''); if (scanner.current) scanner.current.value = ''
    queue.current.push(text); setScanCount(queue.current.length); drainScans()
  }
  const total = cartTotal(cart.items)
  const change = total === null ? null : cashChange(cart.cash, total)
  async function reviewSale() {
    if (quoteLock.current || write.intent || !cart.items.length || total === null || change === null || draining.current) return
    quoteLock.current = true; setQuoting(true); setError(null)
    const auth = useAuthStore.getState()
    const controller = new AbortController(); requests.current.add(controller)
    try {
      const items = cart.items.map((item) => ({ product_id: item.id, quantity: posQuantity.parse(item.quantity) }))
      const quote = await quotePosSale(items, controller.signal)
      if (!current(auth)) return
      const freshChange = cashChange(cart.cash, quote.total)
      if (freshChange === null) { setError('Fresh server prices exceed the cash received. Update the tender and review the new total.'); return }
      write.review({ items: quote.items.map((item) => ({ product_id: item.product_id, quantity: item.quantity, reviewed_unit_price: item.unit_price })), reviewed_total: quote.total, cash_tendered: posMoney.parse(cart.cash) }, { quote, change: freshChange })
    } catch (failure) { if (current(auth)) setError(posErrorMessage(failure)) }
    finally { requests.current.delete(controller); quoteLock.current = false; if (current(auth)) setQuoting(false) }
  }
  return <><PosHeader title="Cash checkout" description="Scan an existing product or use manual search. The server checks current prices, sellable FEFO stock and cash totals before one atomic sale." /><div className="grid items-start gap-6 xl:grid-cols-[minmax(0,1fr)_minmax(340px,0.9fr)]"><section className="space-y-5"><div className="rounded-2xl border border-stone-200 bg-white p-6"><h2 className="flex items-center gap-2 text-base font-semibold text-stone-800"><Barcode size={19} aria-hidden="true" />Barcode / SKU scanner</h2><form onSubmit={submitScan} className="mt-5"><label htmlFor="pos-scan" className="filter-label">Scan barcode or exact SKU</label><div className="flex gap-2"><input ref={scanner} id="pos-scan" className="form-input font-mono" autoComplete="off" spellCheck="false" value={scan} disabled={frozen} onChange={(event) => setScan(event.target.value)} onKeyDown={(event) => { if (event.key === 'Enter') { event.preventDefault(); if (!event.repeat) submitScan(event) } }} aria-describedby="pos-scan-hint" /><button className="primary-button shrink-0" disabled={frozen} type="submit">Add scan</button></div><p id="pos-scan-hint" className="mt-3 text-xs leading-6 text-stone-500">Keyboard-wedge scanner: Enter adds one unit. Leading zeros are preserved. Weight/litre quantities can be edited in the cart.</p></form><p role="status" aria-live="polite" className="mt-3 text-xs text-emerald-800">{scanCount > 0 ? `Processing ${scanCount} queued scan(s)...` : scanFeedback}</p>{scanError && <p role="alert" className="mt-3 text-xs leading-6 text-red-700">{scanError}</p>}</div><div className="rounded-2xl border border-stone-200 bg-white p-6"><h2 className="flex items-center gap-2 text-base font-semibold text-stone-800"><Search size={18} aria-hidden="true" />Manual product search</h2><form className="mt-5" onSubmit={(event) => { event.preventDefault(); const value = searchText(search); if (value === null) { setError('Use at most 200 printable search characters.'); return } if (value === searchTerm) searchQuery.refetch(); else setSearchTerm(value) }}><label htmlFor="pos-search" className="filter-label">Product name, SKU or barcode</label><div className="flex gap-2"><input id="pos-search" className="form-input" disabled={frozen} value={search} onChange={(event) => setSearch(event.target.value)} /><button className="secondary-button" disabled={frozen} type="submit">Search products</button></div></form><div className="mt-4"><label htmlFor="pos-manual-quantity" className="filter-label">Quantity to add</label><input id="pos-manual-quantity" className="form-input max-w-40" inputMode="decimal" disabled={frozen} value={manualQuantity} onChange={(event) => setManualQuantity(event.target.value)} /></div>{searchTerm !== null && (searchQuery.isPending ? <PosLoading>Searching current-store products...</PosLoading> : searchQuery.isError ? <PosError query={searchQuery} label="Retry product search" /> : <><ul className="mt-5 divide-y divide-stone-100">{searchQuery.data.items.map((item) => <li className="flex flex-wrap items-center justify-between gap-3 py-4" key={item.id}><div><p className="text-sm font-medium">{item.name}</p><p className="mt-1 font-mono text-[10px] text-stone-500">{item.sku} / {item.barcode || 'No barcode'}</p><p className="mt-1 text-xs text-stone-500">{formatPKR(item.selling_price)} / {item.unit} · {item.inventory_initialized ? `${quantity(item.sellable_stock)} sellable` : 'Inventory not initialized'}</p></div><button type="button" disabled={frozen || !posQuantity.safeParse(manualQuantity).success} className="secondary-button" onClick={() => addProduct(item, posQuantity.parse(manualQuantity))}>Add {item.sku}</button></li>)}</ul>{!searchQuery.data.items.length && <p className="mt-5 text-sm text-stone-500">No current-store products match. No product will be created.</p>}{searchQuery.data.total > searchQuery.data.items.length && <p className="mt-3 text-xs text-stone-500">Showing the first 20 matches. Narrow the search to select another product.</p>}</>)}</div></section><section className="overflow-hidden rounded-2xl border border-stone-200 bg-white"><div className="flex flex-wrap items-center justify-between gap-3 border-b border-stone-100 p-6"><h2 className="flex items-center gap-2 text-base font-semibold text-stone-800"><ShoppingBasket size={19} aria-hidden="true" />Current cart</h2><button className="secondary-button" disabled={frozen || !cart.items.length} onClick={() => setClearing(true)}>Clear cart</button></div><div className="overflow-x-auto"><table className="catalog-table" aria-label="Checkout cart"><thead><tr><th>Product</th><th>Quantity / unit</th><th>Line preview</th><th>Remove</th></tr></thead><tbody>{cart.items.length ? cart.items.map((item) => <tr key={item.id}><td><p className="font-medium">{item.name}</p><p className="mt-1 font-mono text-[10px] text-stone-500">{item.sku}</p><p className="mt-2 text-[10px] text-stone-500">{formatPKR(item.selling_price)} / {item.unit}</p></td><td><label className="sr-only" htmlFor={`cart-qty-${item.id}`}>Quantity for {item.sku}</label><input id={`cart-qty-${item.id}`} className="form-input min-w-24 max-w-32 !p-2" inputMode="decimal" value={item.quantity} disabled={frozen} aria-invalid={!posQuantity.safeParse(item.quantity).success} onChange={(event) => usePosWorkspace.getState().edit(scope, item.id, event.target.value)} /><span className="mt-1 block text-[10px]">{item.unit}</span></td><td className="whitespace-nowrap">{formatPKR(lineCost(item.quantity, item.selling_price))}</td><td><button className="row-action" aria-label={`Remove ${item.sku}`} disabled={frozen} onClick={() => { usePosWorkspace.getState().remove(scope, item.id); focusScan() }}><Trash2 size={15} aria-hidden="true" /></button></td></tr>) : <tr><td colSpan={4} className="!py-9 text-center text-stone-500">Scan or select products to begin. There is no posted sale yet.</td></tr>}</tbody></table></div><div className="border-t border-stone-100 p-6"><div className="flex justify-between gap-4 text-sm"><span>Cart price preview</span><strong aria-label="Cart price preview">{formatPKR(total)}</strong></div><p className="mt-3 text-xs leading-6 text-stone-500">Current prices and eligible stock are fetched again for review. Finalized receipts are immutable; an unposted cart can be discarded.</p><label htmlFor="pos-cash" className="filter-label mt-5">Cash received (PKR)</label><input id="pos-cash" className="form-input" inputMode="decimal" disabled={frozen} value={cart.cash} onChange={(event) => usePosWorkspace.getState().cash(scope, event.target.value)} /><div className="mt-4 flex justify-between text-sm"><span>Change preview</span><strong aria-label="Change preview">{change === null ? 'Enter sufficient valid cash' : formatPKR(change)}</strong></div>{error && <p role="alert" className="mt-4 text-xs leading-6 text-red-700">{error}</p>}{quoting && <p role="status" className="mt-4 text-xs">Checking fresh prices and stock...</p>}<button className="primary-button mt-6 w-full justify-center" disabled={frozen || !cart.items.length || total === null || change === null || scanCount > 0} onClick={reviewSale}>Review cash sale</button><PosIntentReview key={write.intent?.payload.idempotency_key || 'none'} write={write} /></div></section></div>{clearing && <Modal title="Discard this unposted cart?" onClose={() => setClearing(false)}><p className="text-sm leading-6">This cart has not been posted. Clear its items and tender from this login's memory?</p><div className="mt-6 flex justify-end gap-3"><button className="secondary-button" onClick={() => setClearing(false)}>Keep cart</button><button className="danger-button" onClick={() => { usePosWorkspace.getState().clearCart(scope); setClearing(false); focusScan() }}>Discard cart</button></div></Modal>}</>
}
