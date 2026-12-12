import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Link, useNavigate } from 'react-router-dom'
import { fetchForecastEligibility, fetchForecasts } from '../api/forecasts'
import { useIdentity } from '../features/auth/ProtectedRoute'
import ForecastReadiness from '../features/forecasts/ForecastReadiness'
import { ForecastError, ForecastHeader, ForecastLoading, ForecastStatus, IntentReview } from '../features/forecasts/ForecastShared'
import useForecastWrite from '../features/forecasts/useForecastWrite'
import { MlPagination } from '../features/ml/MlShared'
import { mlDate } from '../features/ml/format'
import { useAuthStore } from '../store/useAuthStore'

function GenerateForm({ data, storeId }) {
  const navigate = useNavigate()
  const [cutoff, setCutoff] = useState(data.fully_observed_through || '')
  const [attestation, setAttestation] = useState(null)
  const write = useForecastWrite('generate', storeId, (run) => navigate(`/app/forecasts/${run.id}`))
  const frozen = Boolean(write.intent)
  const release = data.active_release
  const attestationKey = `${data.history_fingerprint}:${cutoff}`
  const attested = attestation === attestationKey
  const review = () => {
    if (!data.can_generate || !release || !attested || !cutoff || !data.history_fingerprint) return
    write.review('generate', null, { release_id: release.id, horizon: 7, as_of: new Date().toISOString(), fully_observed_through: cutoff, data_fingerprint: data.history_fingerprint })
  }
  const changed = write.intent && (write.intent.payload.data_fingerprint !== data.history_fingerprint || write.intent.payload.release_id !== release?.id || !data.can_generate)
  return <section className="mb-6 rounded-2xl border border-stone-200 bg-white p-6"><h2 className="text-base font-semibold text-stone-800">Review a seven-day store forecast</h2><p className="mt-3 text-xs leading-6 text-stone-500">The seven output dates follow the fully observed cutoff. A stale historical export is never relabeled as next week. Forecast generation saves an immutable estimate and changes no stock.</p><div className="mt-5 grid gap-5 sm:grid-cols-2"><div><label htmlFor="forecast-horizon" className="filter-label">Forecast horizon</label><select id="forecast-horizon" value="7" onChange={() => {}} className="form-input"><option value="7">7 days / evaluated</option><option value="14" disabled>14 days / coming later</option><option value="30" disabled>30 days / coming later</option></select><p className="mt-2 text-[11px] text-stone-500">14/30 days are coming later, after distinct horizon-specific backtests.</p></div><div><label htmlFor="forecast-cutoff" className="filter-label">Last fully observed sales date</label><input id="forecast-cutoff" type="date" className="form-input" value={write.intent?.payload.fully_observed_through || cutoff} max={data.fully_observed_through || undefined} disabled={frozen || !data.can_generate} onChange={(event) => { setCutoff(event.target.value); setAttestation(null) }} /></div></div><label className="mt-5 flex items-start gap-3 text-xs leading-6 text-stone-600"><input type="checkbox" checked={frozen || attested} disabled={frozen || !data.can_generate} onChange={(event) => setAttestation(event.target.checked ? attestationKey : null)} className="mt-1.5" />I verified this is a complete store-local sales day, including all exports; missing records or a partial day are not treated as zero sales.</label><button className="primary-button mt-5" disabled={frozen || !data.can_generate || !release || !attested || !cutoff} onClick={review}>Review seven-day forecast</button><IntentReview write={write} title="Generate these seven dated estimates?" blocked={changed} confirmLabel="Confirm seven-day forecast"><p>Use current-store release #{write.intent?.payload.release_id} with complete observed sales through {write.intent?.payload.fully_observed_through}. Recursive predictions estimate observed sales, with no guaranteed customer demand or calibrated confidence interval.</p></IntentReview></section>
}

function ForecastHistory({ scope }) {
  const [page, setPage] = useState(1)
  const params = { page, page_size: 20 }
  const query = useQuery({ queryKey: [...scope, 'history', params], queryFn: ({ signal }) => fetchForecasts(params, signal), retry: false })
  return <section className="overflow-hidden rounded-2xl border border-stone-200 bg-white"><h2 className="p-6 text-base font-semibold text-stone-800">Saved forecast snapshots</h2>{query.isPending ? <ForecastLoading>Loading saved forecasts...</ForecastLoading> : query.isError ? <ForecastError query={query} label="Retry forecast history" /> : <><div className="overflow-x-auto"><table className="catalog-table" aria-label="Saved store forecasts"><thead><tr><th>Forecast</th><th>Release</th><th>Output dates</th><th>As-of timestamp</th><th>Status</th><th>Review</th></tr></thead><tbody>{query.data.items.length ? query.data.items.map((run) => <tr key={run.id}><td>#{run.id}</td><td>#{run.release_id}</td><td className="whitespace-nowrap">{run.forecast_from} – {run.forecast_through}</td><td>{mlDate(run.as_of)}</td><td><ForecastStatus status={run.status} /></td><td><Link className="text-xs font-semibold text-emerald-800" to={`/app/forecasts/${run.id}`}>Review forecast #{run.id}</Link></td></tr>) : <tr><td colSpan={6} className="!py-10 text-center text-stone-500">No store forecasts have been generated. No predicted values are fabricated for an empty store.</td></tr>}</tbody></table></div><MlPagination data={query.data} setPage={setPage} name="forecast history" /></>}</section>
}

export default function ForecastsPage() {
  const { store } = useIdentity()
  const version = useAuthStore((state) => state.sessionVersion)
  const scope = ['forecasts', version, store.id]
  const query = useQuery({ queryKey: [...scope, 'eligibility'], queryFn: ({ signal }) => fetchForecastEligibility(signal), retry: false })
  return <><ForecastHeader title="Store forecasts" />{query.isPending ? <ForecastLoading>Checking genuine store data and model readiness...</ForecastLoading> : query.isError ? <ForecastError query={query} label="Retry store readiness" /> : <><div className="mb-4 flex justify-end"><button className="secondary-button" onClick={() => query.refetch()}>Refresh store readiness</button></div><ForecastReadiness data={query.data} /><GenerateForm key={`${version}:${store.id}`} data={query.data} storeId={store.id} /></>}<ForecastHistory scope={scope} /></>
}
