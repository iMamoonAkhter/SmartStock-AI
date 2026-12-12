import { useEffect, useRef, useState } from 'react'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { ArrowRight, FlaskConical } from 'lucide-react'
import { Link, useNavigate, useSearchParams } from 'react-router-dom'
import { createTrainingRun, fetchMlDatasets, fetchMlEligibility, mlErrorMessage } from '../api/ml'
import Modal from '../components/Modal'
import { useIdentity } from '../features/auth/ProtectedRoute'
import { MlError, MlHeader, MlLoading, MlMetadata, MlSource, MlStatus, MlWarnings } from '../features/ml/MlShared'
import { useAuthStore } from '../store/useAuthStore'
import { useTrainingIntent } from '../store/useTrainingIntent'
import { useReviewedDatasetIntents } from '../store/useReviewedDatasetIntents'

function DatasetCard({ item, action = true }) {
  return <article className="rounded-2xl border border-stone-200 bg-white p-6"><MlSource type={item.dataset_type} label={item.provenance.label} /><div className="mt-5 flex flex-wrap items-center justify-between gap-3"><h2 className="text-lg font-semibold text-stone-800">{item.dataset_type === 'favorita' ? 'Favorita development benchmark' : item.dataset_type === 'reviewed_sales' ? 'Quality-reviewed observed sales' : 'Current store history'}</h2><MlStatus status={item.eligibility.status} /></div><dl className="mt-6 grid grid-cols-2 gap-4 text-xs">{[['Observed rows', item.quality.row_count === null ? 'Not audited' : item.quality.row_count.toLocaleString()], ['Series', item.quality.series_count === null ? 'Not audited' : item.quality.series_count.toLocaleString()], ['First observation', item.quality.start_date || (item.quality.row_count === null ? 'Not audited' : 'No history')], ['Last observation', item.quality.end_date || (item.quality.row_count === null ? 'Not audited' : 'No history')]].map(([label, value]) => <div key={label}><dt className="text-[10px] text-stone-500">{label}</dt><dd className="mt-1 font-medium text-stone-700">{value}</dd></div>)}</dl><p className="mt-5 text-xs leading-6 text-stone-600">{item.eligibility.reason}</p><MlWarnings warnings={item.eligibility.warnings} /><details className="mt-5 text-xs"><summary className="cursor-pointer font-medium text-emerald-800">Quality and selection metadata</summary><div className="mt-4 space-y-5"><MlMetadata values={item.quality} /><MlMetadata values={item.selection} /><MlMetadata values={item.provenance} /></div></details>{item.fingerprint && <p className="mt-4 break-all text-[10px] leading-5 text-stone-400">Snapshot fingerprint: {item.fingerprint}</p>}{action && <Link to={item.dataset_type === 'reviewed_sales' ? '/app/data-quality/reviewed-datasets' : `/app/ml/train?dataset=${item.dataset_type}`} className="mt-6 inline-flex items-center gap-2 text-xs font-semibold text-emerald-800">Review experiment <ArrowRight size={14} aria-hidden="true" /></Link>}</article>
}

function TrainingForm({ datasets, storeId, sessionVersion }) {
  const navigate = useNavigate()
  const client = useQueryClient()
  const [search] = useSearchParams()
  const [type, setType] = useState(() => useTrainingIntent.getState().intent?.dataset_type || (search.get('dataset') === 'favorita' ? 'favorita' : 'store_history'))
  const [confirmation, setConfirmation] = useState(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState(null)
  const controller = useRef(null)
  const mounted = useRef(false)
  const intent = useTrainingIntent((state) => state.intent)
  const eligibility = useQuery({ queryKey: ['ml', sessionVersion, storeId, 'eligibility', type], queryFn: ({ signal }) => fetchMlEligibility(type, signal), retry: false })
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; controller.current?.abort() } }, [])
  const reviewedIntent = useReviewedDatasetIntents((state) => state.intents[`${sessionVersion}:${storeId}:train`])
  const item = eligibility.data
  const frozen = Boolean(intent || reviewedIntent)
  const review = () => {
    if (reviewedIntent || !item?.eligibility.can_train || !item.fingerprint) return
    setConfirmation({ dataset_type: type, horizon: 7, preset: 'development', request_key: crypto.randomUUID(), data_fingerprint: item.fingerprint })
  }
  const submit = async (payload) => {
    if (controller.current) return
    const { token, role, store, sessionVersion: version } = useAuthStore.getState()
    if (!token || role !== 'ADMIN' || store?.id !== storeId || version !== sessionVersion) return
    useTrainingIntent.getState().put(payload)
    const request = new AbortController(); controller.current = request
    const current = () => { const next = useAuthStore.getState(); return mounted.current && !request.signal.aborted && next.token === token && next.sessionVersion === version && next.store?.id === storeId && next.role === 'ADMIN' }
    setPending(true); setError(null)
    try {
      const result = await createTrainingRun(payload, request.signal)
      if (!current()) return
      useTrainingIntent.getState().clear()
      client.invalidateQueries({ queryKey: ['ml', version, storeId] })
      setConfirmation(null); setPending(false)
      navigate(`/app/ml/runs/${result.id}`)
    } catch (failure) {
      if (!current()) return
      // Definitive rejection permits a freshly reviewed intent. Network/5xx and
      // unexpected responses retain the identical UUID and data fingerprint.
      if ([400, 403, 404, 409, 422].includes(failure.response?.status)) useTrainingIntent.getState().clear()
      setError(mlErrorMessage(failure)); setConfirmation(null); setPending(false)
    } finally { if (controller.current === request) controller.current = null }
  }
  return <><section className="mb-6 rounded-2xl border border-stone-200 bg-white p-6"><h2 className="text-base font-semibold text-stone-800">Configure a bounded experiment</h2><p className="mt-3 text-xs leading-6 text-stone-500">The development preset runs on CPU with a seven-day recursive evaluation horizon. Candidate selection uses validation only; final holdout results are reported afterward. No model is activated.</p><div className="mt-6 grid gap-5 sm:grid-cols-3"><div><label htmlFor="ml-source" className="filter-label">Dataset source</label><select id="ml-source" className="form-input" value={intent?.dataset_type || type} disabled={pending || frozen} onChange={(event) => { setType(event.target.value); setError(null) }}><option value="store_history">Current store historical sales</option><option value="favorita">Public Favorita development subset</option></select></div><div><label htmlFor="ml-horizon" className="filter-label">Evaluation horizon</label><select id="ml-horizon" className="form-input" disabled value="7"><option value="7">7 daily observations</option></select></div><div><label htmlFor="ml-preset" className="filter-label">CPU resource preset</label><select id="ml-preset" className="form-input" disabled value="development"><option value="development">Development (bounded)</option></select></div></div>{!datasets.presets.includes('development') && <p role="alert" className="mt-4 text-sm text-red-700">The supported development preset is currently unavailable.</p>}{reviewedIntent && <p role="alert" className="mt-5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs leading-6 text-amber-900">A reviewed-dataset evaluation has an uncertain acknowledgement. <Link className="font-semibold underline" to={`/app/data-quality/reviewed-datasets/${reviewedIntent.targetId}`}>Recover its identical saved request</Link> before starting another origin.</p>}{error && <p role="alert" className="mt-5 text-sm text-red-700">{error}</p>}{intent && <div className="mt-5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs leading-6 text-amber-900"><p>The previous queue request has an uncertain result. Its dataset, snapshot and request key remain frozen. Review run history, then retry this identical request to recover its saved result.</p><Link to="/app/ml/runs" className="mt-2 inline-block font-semibold underline">Review run history</Link><button type="button" className="secondary-button ml-4" disabled={pending} onClick={() => submit(intent)}>{pending ? 'Checking saved experiment...' : 'Retry same experiment'}</button></div>}<div className="mt-6 flex flex-wrap items-center justify-between gap-4 border-t border-stone-100 pt-5"><p className="max-w-xl text-[11px] leading-5 text-stone-500">Observed sales may be limited by missing exports, closures or stockouts. Evaluation does not measure unobserved customer demand.</p><button type="button" className="primary-button" disabled={pending || frozen || !item?.eligibility.can_train || !item?.fingerprint || !datasets.presets.includes('development')} onClick={review}><FlaskConical size={15} aria-hidden="true" />Start Training</button></div></section>{eligibility.isPending ? <MlLoading>Checking current dataset eligibility...</MlLoading> : eligibility.isError ? <MlError query={eligibility} label="Retry eligibility" /> : <><div className="mb-4 flex justify-end"><button type="button" className="secondary-button" disabled={pending} onClick={() => eligibility.refetch()}>Refresh eligibility</button></div><DatasetCard item={item} action={false} /></>}{confirmation && <Modal title="Run this CPU training experiment?" busy={pending} onClose={() => setConfirmation(null)}><p className="text-sm leading-6 text-stone-600">This queues a real background job for {confirmation.dataset_type === 'favorita' ? 'the public Favorita development subset' : 'your current store historical sales'}. It consumes CPU and saves versioned evaluation results. Inventory remains unchanged and the model stays inactive.</p><p className="mt-4 break-all text-[10px] leading-5 text-stone-500">Reviewed snapshot: {confirmation.data_fingerprint}</p>{item?.fingerprint !== confirmation.data_fingerprint && <p role="alert" className="mt-4 text-sm text-amber-800">Dataset eligibility changed. Close this dialog and review the current snapshot.</p>}<div className="mt-6 flex justify-end gap-3"><button className="secondary-button" disabled={pending} onClick={() => setConfirmation(null)}>Cancel</button><button className="primary-button" disabled={pending || item?.fingerprint !== confirmation.data_fingerprint || !item?.eligibility.can_train} onClick={() => submit(confirmation)}>{pending ? 'Queueing experiment...' : 'Confirm CPU experiment'}</button></div></Modal>}</>
}

export default function MlPage({ train = false }) {
  const { store } = useIdentity()
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const datasets = useQuery({ queryKey: ['ml', sessionVersion, store.id, 'datasets'], queryFn: ({ signal }) => fetchMlDatasets(signal), retry: false })
  return <><MlHeader title={train ? 'Train and evaluate' : 'ML experiment workspace'} /><aside className="mb-6 rounded-xl border border-stone-200 bg-white p-5 text-xs leading-6"><Link className="font-semibold text-emerald-800 hover:underline" to="/app/data-quality/reviewed-datasets">Reviewed ML dataset workflow</Link><p className="mt-2 text-stone-500">Explicit source/day review, historical SKU/unit evidence, immutable assessment and separate approval precede optional evaluated training. This origin is never selected as latest automatically; the two legacy dataset choices keep their existing behavior.</p></aside>{datasets.isPending ? <MlLoading>Auditing available training sources...</MlLoading> : datasets.isError ? <MlError query={datasets} label="Retry dataset audit" /> : train ? <TrainingForm datasets={datasets.data} storeId={store.id} sessionVersion={sessionVersion} /> : <><div className="grid gap-6 xl:grid-cols-2">{datasets.data.items.map((item) => <DatasetCard key={item.dataset_type} item={item} />)}</div><div className="mt-7 rounded-xl border border-stone-200 bg-white p-5 text-xs leading-6 text-stone-500">Public benchmark families are separate from store products and barcodes. Missing store dates are not converted to zero demand. This workspace reports historical backtests only; operational store forecasts require a separate reviewed deployment release and explicit activation.</div></>}</>
}
