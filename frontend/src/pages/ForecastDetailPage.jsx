import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from 'recharts'
import { fetchForecast, fetchForecastPoints } from '../api/forecasts'
import { fetchProductStock } from '../api/inventory'
import { useIdentity } from '../features/auth/ProtectedRoute'
import { ForecastError, ForecastHeader, ForecastLoading, ForecastStatus, ReviewedQuality } from '../features/forecasts/ForecastShared'
import { quantity } from '../features/inventory/decimal'
import { MlMetadata, MlPagination, MlWarnings } from '../features/ml/MlShared'
import { useAuthStore } from '../store/useAuthStore'

function CurrentStock({ productId, scope }) {
  const query = useQuery({ queryKey: [...scope, 'live-stock', productId], queryFn: ({ signal }) => fetchProductStock(productId, signal), retry: false })
  if (query.isPending) return <span className="text-[11px] text-stone-500">Checking live stock...</span>
  if (query.isError) return <span className="text-[11px] text-amber-900">Stock unavailable / manual review</span>
  const stock = query.data
  return stock.inventory_initialized ? <><p>{quantity(stock.sellable_stock)} {stock.unit} sellable now</p><p className="mt-1 text-[10px] text-stone-500">Physical {quantity(stock.on_hand_stock)}; expired {quantity(stock.expired_stock)}</p></> : <span className="text-[11px] text-amber-900">Uninitialized stock / unknown balance</span>
}

function ForecastPoints({ run, scope }) {
  const [selected, setSelected] = useState(run.products[0]?.product_id || null)
  const [page, setPage] = useState(1)
  const product = run.products.find((item) => item.product_id === selected)
  const params = { page, page_size: 100, ...(selected && { product_id: selected }) }
  const query = useQuery({ queryKey: [...scope, 'points', run.id, params], queryFn: ({ signal }) => fetchForecastPoints(run.id, params, signal), retry: false })
  const rows = query.data?.items || []
  // Only this display chart converts transport decimals to finite Numbers.
  // The server owns quantity arithmetic and the accessible table keeps strings.
  const chart = rows.map((point) => ({ date: point.forecast_date, predicted: Number(point.predicted_quantity) }))
  return <><section className="mt-6 overflow-hidden rounded-2xl border border-stone-200 bg-white"><div className="p-6"><h2 className="text-base font-semibold text-stone-800">Projected observed sales by product</h2><p className="mt-3 text-xs leading-6 text-stone-500">Forecast quantities are immutable saved estimates. Stock below is read live from inventory; receipt or disposal changes require a fresh coverage assessment.</p></div><div className="overflow-x-auto"><table className="catalog-table" aria-label="Product seven-day estimates and stock"><thead><tr><th>Product / SKU</th><th>Output dates</th><th>Estimated observed sales</th><th>Live stock availability</th><th>Warnings / actions</th></tr></thead><tbody>{run.products.map((item) => <tr key={item.product_id}><td><p className="font-semibold">{item.product_name}</p><p className="mt-1 font-mono text-[10px] text-stone-500">{item.sku}</p></td><td className="whitespace-nowrap">{run.forecast_from} – {run.forecast_through}</td><td>{quantity(item.predicted_quantity)} {item.unit}</td><td><CurrentStock productId={item.product_id} scope={scope} /></td><td><p className="max-w-xs text-[10px] leading-5 text-amber-900">{Array.isArray(item.warnings) && item.warnings.length ? item.warnings.join('; ') : 'Estimate requires manual review; observed sales can understate demand.'}</p><button className="mt-2 text-[11px] font-semibold text-emerald-800" onClick={() => { setSelected(item.product_id); setPage(1) }}>View daily {item.sku}</button><Link className="mt-2 block text-[11px] font-semibold text-emerald-800" to={`/app/reorder?forecast_id=${run.id}&product_id=${item.product_id}`}>Review coverage gap</Link></td></tr>)}</tbody></table></div></section><section className="mt-6 overflow-hidden rounded-2xl border border-stone-200 bg-white"><div className="border-b border-stone-100 p-6"><h2 className="text-base font-semibold text-stone-800">Seven dated future predictions</h2><p className="mt-3 text-xs leading-6 text-stone-500">Only saved output dates are plotted. These future estimates are separate from the historical backtest observations in ML experiments. No future actual sales are implied.</p><label htmlFor="forecast-product" className="filter-label mt-4">Forecast product</label><select id="forecast-product" className="form-input max-w-xl" value={selected || ''} onChange={(event) => { setSelected(Number(event.target.value)); setPage(1) }}>{run.products.map((item) => <option key={item.product_id} value={item.product_id}>{item.product_name} / {item.sku}</option>)}</select></div>{query.isPending ? <ForecastLoading>Loading persisted daily forecast points...</ForecastLoading> : query.isError ? <ForecastError query={query} label="Retry forecast points" /> : <>{rows.length > 0 && <div className="h-80 p-5" role="img" aria-label={`Estimated observed sales for ${product?.product_name || 'the selected product'}`}><ResponsiveContainer width="100%" height="100%"><LineChart data={chart}><CartesianGrid strokeDasharray="3 3" stroke="#e7e5e4" /><XAxis dataKey="date" tick={{ fontSize: 10 }} /><YAxis tick={{ fontSize: 10 }} /><Tooltip /><Line dataKey="predicted" name="Estimated observed sales" stroke="#356d4c" strokeWidth={2.5} dot connectNulls={false} /></LineChart></ResponsiveContainer></div>}<div className="overflow-x-auto"><table className="catalog-table" aria-label="Accessible daily forecast quantities"><thead><tr><th>Product / SKU</th><th>Forecast date</th><th>Estimated quantity</th><th>Quality flags</th></tr></thead><tbody>{rows.length ? rows.map((point) => <tr key={`${point.product_id}:${point.forecast_date}`}><td>{point.product_name} / {point.sku}</td><td>{point.forecast_date}</td><td>{quantity(point.predicted_quantity)} {product?.unit}</td><td className="text-[11px] leading-5">{point.qa_flags.length ? point.qa_flags.join('; ') : 'Saved model QA; review evaluation risk'}</td></tr>) : <tr><td colSpan={4} className="!py-8 text-center text-stone-500">No saved points are available for this selection.</td></tr>}</tbody></table></div><MlPagination data={query.data} setPage={setPage} name="forecast points" /></>}</section></>
}

function ForecastDetail({ forecastId, scope }) {
  const query = useQuery({ queryKey: [...scope, 'detail', forecastId], queryFn: ({ signal }) => fetchForecast(forecastId, signal), retry: false })
  if (query.isPending) return <ForecastLoading>Loading the saved forecast and provenance...</ForecastLoading>
  if (query.isError) return <ForecastError query={query} label="Retry saved forecast" />
  const run = query.data
  return <><section className="rounded-2xl border border-stone-200 bg-white p-6"><div className="flex flex-wrap items-center justify-between gap-4"><h2 className="text-lg font-semibold text-stone-800">Forecast #{run.id}</h2><ForecastStatus status={run.status} /></div><p className="mt-3 text-sm leading-6 text-stone-600">{run.forecast_from} – {run.forecast_through}. Estimated observed sales; not revenue, profit or guaranteed customer demand.</p><div className="mt-6"><MlMetadata values={{ current_store_release: run.release_id, as_of: run.as_of, fully_observed_through: run.fully_observed_through, horizon_days: run.horizon, created_at: run.created_at, source_snapshot: run.dataset_fingerprint }} /></div><MlWarnings warnings={run.warnings} /><details className="mt-5 text-xs"><summary className="cursor-pointer font-semibold text-emerald-800">Recorded model quality and lineage</summary><div className="mt-4 space-y-5"><MlMetadata values={run.qa} /><MlMetadata values={run.release} /></div></details></section><section className="mt-6 rounded-2xl border border-stone-200 bg-white p-6"><h2 className="text-base font-semibold text-stone-800">Store-specific historical error and bias</h2><ReviewedQuality qa={run.qa?.release} products={run.products} /><p className="mt-4 text-xs leading-6 text-stone-500">Review the recorded release QA and source training run before using these estimates. Public Favorita error rates are not applied to store products.</p></section><ForecastPoints key={run.id} run={run} scope={scope} /></>
}

export default function ForecastDetailPage() {
  const { forecastId } = useParams()
  const { store } = useIdentity()
  const version = useAuthStore((state) => state.sessionVersion)
  const valid = /^[1-9]\d*$/.test(forecastId || '') && Number.isSafeInteger(Number(forecastId))
  return <><ForecastHeader title="Forecast review" />{valid ? <ForecastDetail forecastId={Number(forecastId)} scope={['forecasts', version, store.id]} /> : <p role="alert" className="text-sm text-red-700">This forecast identifier is invalid.</p>}</>
}
