import { useState } from 'react'
import { useQuery } from '@tanstack/react-query'
import { fetchReviewedDatasets } from '../../api/reviewedDatasets'
import { useAuthStore } from '../../store/useAuthStore'
import { AccessDenied } from '../auth/ProtectedRoute'
import { QualityLoading, QualityStatus, QualityWarnings } from '../data-quality/DataQualityShared'
import { MlPagination } from '../ml/MlShared'
import { ReviewedError, ReviewedHeader, ReviewedIntent } from './ReviewedDatasetShared'
import AssessmentForm from './AssessmentForm'
import DatasetDetail from './DatasetDetail'
import useReviewedDatasetWrite from './useReviewedDatasetWrite'

function AdminWorkspace({ store, version, datasetId, onOpen, onQueued }) {
  const [page, setPage] = useState(1), [status, setStatus] = useState(''), [showForm, setShowForm] = useState(false)
  const [notice, setNotice] = useState(null)
  const params = { page, page_size: 20, ...(status ? { status } : {}) }
  const list = useQuery({ queryKey: ['data-quality', version, store.id, 'reviewed-datasets', 'list', params], queryFn: ({ signal }) => fetchReviewedDatasets(params, signal), enabled: !datasetId, retry: false, staleTime: 0 })
  const assessment = useReviewedDatasetWrite('assess', store.id, (result) => { setNotice(`Immutable assessment #${result.id} was saved. Its current evidence and approval state must be checked separately.`); onOpen(result.id) })
  return <><ReviewedHeader store={store} /><ReviewedIntent key={assessment.intent?.payload.idempotency_key || 'assessment-none'} write={assessment} />{notice && <p role="status" className="mb-5 rounded-xl border border-stone-200 bg-white p-4 text-xs leading-6">{notice}</p>}{datasetId ? <DatasetDetail key={datasetId} datasetId={datasetId} store={store} version={version} onQueued={onQueued} /> : <><QualityWarnings warnings={['Only explicitly approved, fresh VERIFIED_REAL observations can enter evaluated training. Owner TEST/DEMO imports remain ineligible.', 'Phase 9 previews keep their immutable training_connected:false contract. This separate workflow does not reinterpret old snapshots.', 'Reviewed-sales release/refit/activation and operational forecasting are unsupported. Existing legacy seven-day forecasting remains separate.']} /><div className="mb-5 flex flex-wrap items-center justify-between gap-3"><h2 className="text-lg font-semibold">Saved current-store dataset assessments</h2><button className="primary-button" disabled={!!assessment.intent} onClick={() => setShowForm((old) => !old)}>{showForm ? 'Hide dataset selection' : 'Choose reviewed dataset scope'}</button></div>{showForm && <AssessmentForm store={store} version={version} write={assessment} />}<label className="mb-5 mt-6 block max-w-xs text-xs">Saved dataset status<select className="form-input mt-2" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1) }}><option value="">All assessment states</option><option value="INELIGIBLE">INELIGIBLE</option><option value="AWAITING_APPROVAL">AWAITING_APPROVAL</option><option value="APPROVED">APPROVED — freshness still required</option></select></label>{list.isPending ? <QualityLoading /> : list.isError ? <ReviewedError query={list} /> : <section className="overflow-hidden rounded-2xl border border-stone-200 bg-white"><div className="overflow-x-auto"><table className="catalog-table" aria-label="Saved reviewed ML datasets"><thead><tr><th>Dataset / local range</th><th>Saved status / freshness</th><th>Scope / observed labels</th><th>Approval / review</th></tr></thead><tbody>{list.data.items.length ? list.data.items.map((item) => <tr key={item.id}><td><p className="font-semibold">#{item.id} · reviewed_sales</p><p className="mt-2 text-[10px]">{item.date_from} through {item.date_to}</p></td><td><QualityStatus value={item.effective_status} /><p className="mt-2 text-[10px]">{item.eligibility.status}</p></td><td>{item.counts.products} products · {item.counts.days} days<p className="mt-2 text-[10px]">{item.counts.observed_cells} observed / {item.counts.verified_zero_cells} evidenced zero cells</p></td><td><p className="text-[10px]">{item.approved_at || 'Not approved'}</p><button className="mt-3 text-xs font-semibold text-emerald-800 hover:underline" onClick={() => onOpen(item.id)}>Inspect dataset {item.id}</button></td></tr>) : <tr><td colSpan={4} className="!py-10 text-center text-stone-500">No reviewed dataset assessments match. Nothing is approved or trained automatically.</td></tr>}</tbody></table></div><MlPagination data={list.data} setPage={setPage} name="reviewed datasets" /></section>}</>}</>
}

export default function ReviewedDatasetsWorkspace(props) {
  const role = useAuthStore((state) => state.role)
  return role === 'ADMIN' ? <AdminWorkspace {...props} /> : <AccessDenied />
}
