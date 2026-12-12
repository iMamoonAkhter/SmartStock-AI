import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { catalogErrorMessage, fetchCatalog } from '../../api/catalog'
import { useAuthStore } from '../../store/useAuthStore'

export function useInventoryProducts(storeId, search, activeOnly = false) {
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const params = { page: 1, page_size: 100, sort_by: 'name', sort_order: 'asc', ...(search.trim() && { search: search.trim() }), ...(activeOnly && { is_active: true }) }
  return useQuery({ queryKey: ['catalog', sessionVersion, storeId, 'products', 'inventory-options', params], queryFn: ({ signal }) => fetchCatalog('products', params, signal), retry: false })
}
export default function InventoryProductPicker({ storeId, value, onChange, activeOnly = false, label = 'Product filter', id = 'inventory-product', disabled = false }) {
  const [search, setSearch] = useState('')
  const products = useInventoryProducts(storeId, search, activeOnly)
  return <div><label htmlFor={`${id}-search`} className="filter-label">Search products</label><input id={`${id}-search`} type="search" className="form-input !py-2.5 !text-xs" value={search} onChange={(event) => setSearch(event.target.value)} maxLength={200} placeholder="Name, SKU, or barcode" disabled={disabled} /><label htmlFor={id} className="filter-label mt-3">{label}</label><select id={id} className="form-input !py-2.5 !text-xs" value={value} onChange={(event) => onChange(event.target.value)} disabled={disabled || products.isPending || products.isError}><option value="">{products.isPending ? 'Loading products...' : 'Select a product / all products'}</option>{value && !products.data?.items.some((item) => String(item.id) === value) && <option value={value}>Selected product #{value}</option>}{(products.data?.items || []).map((item) => <option key={item.id} value={String(item.id)}>{item.name} | {item.sku}{!item.is_active ? ' (inactive)' : ''}</option>)}</select>{products.data?.total > 100 && <p className="mt-2 text-[10px] text-stone-500">First 100 matches shown. Narrow your product search.</p>}{products.isError && <p role="alert" className="mt-2 text-xs text-red-700">{catalogErrorMessage(products.error)} <button type="button" onClick={() => products.refetch()} className="underline">Retry products</button></p>}</div>
}
