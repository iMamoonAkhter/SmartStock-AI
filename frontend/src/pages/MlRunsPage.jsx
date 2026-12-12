import { lazy, Suspense, useEffect, useState } from 'react'
import ReviewedModelLineage from '../features/reviewed-datasets/ReviewedModelLineage'
import { useQuery } from '@tanstack/react-query'
import { Link, useParams } from 'react-router-dom'
import { activeRun, fetchTrainingRun, fetchTrainingRuns, runStatuses } from '../api/ml'
import { useIdentity } from '../features/auth/ProtectedRoute'
import { MlError, MlHeader, MlLoading, MlMetadata, MlPagination, MlSource, MlStatus } from '../features/ml/MlShared'
import { mlDate, mlNumber } from '../features/ml/format'
import { useAuthStore } from '../store/useAuthStore'

// Queued/failed run review must not wait for completed-result charts to load.
const loadMlResults = () => import('../features/ml/MlResults')
const MlResults = lazy(loadMlResults)

function RunDetail({ runId, scope }) {
  const query = useQuery({ queryKey: [...scope, 'run', runId], queryFn: ({ signal }) => fetchTrainingRun(runId, signal), retry: false, refetchInterval: (query) => query.state.data && activeRun(query.state.data.status) ? 2000 : false, refetchIntervalInBackground: false })
  const status = query.data?.status
  useEffect(() => {
    // Download the next view after the run header commits, during real polling.
    // Importing the module does not request metrics or evaluation before completion.
    if (status && activeRun(status)) void loadMlResults().catch(() => {})
  }, [status])
  if (query.isPending) return <MlLoading>Loading saved training run...</MlLoading>
  if (query.isError) return <MlError query={query} label="Retry saved run" />
  const run = query.data
  return <><section className="mb-6 rounded-2xl border border-stone-200 bg-white p-6"><MlSource type={run.dataset_type} label={run.provenance_label} /><div className="mt-5 flex flex-wrap items-center justify-between gap-3"><h2 className="text-lg font-semibold text-stone-800">Training run #{run.id}</h2><MlStatus status={run.status} /></div><p className="mt-4 text-sm text-stone-600">Persisted stage: <strong>{run.stage}</strong></p>{activeRun(run.status) && <p role="status" className="mt-3 text-xs leading-6 text-stone-500">Checking the real worker state every two seconds while this page is open. Progress stages are reported by the worker; no completion percentage is estimated.</p>}{run.error_summary && <p role="alert" className="mt-4 rounded-xl border border-red-100 bg-red-50 p-4 text-sm text-red-800">{run.error_summary}</p>}{run.is_stale && <p role="alert" className="mt-4 text-xs leading-6 text-amber-800">The worker heartbeat is stale. A new run stays blocked until safe server recovery confirms no worker still holds the job lock. Review the development recovery runbook.</p>}<dl className="mt-6 grid gap-5 text-xs sm:grid-cols-2 xl:grid-cols-4">{[['Created', mlDate(run.created_at)], ['Started', mlDate(run.started_at)], ['Completed', mlDate(run.completed_at)], ['Reported runtime', run.runtime_seconds === null ? 'Not completed' : `${mlNumber(run.runtime_seconds, 2)} seconds`], ['Last heartbeat', mlDate(run.heartbeat_at)], ['Worker task ID', run.task_id || 'Not assigned']].map(([label, value]) => <div key={label}><dt className="text-[10px] text-stone-500">{label}</dt><dd className="mt-2 break-all leading-5 text-stone-700">{value}</dd></div>)}</dl><p className="mt-5 break-all text-[10px] leading-5 text-stone-400">Immutable dataset fingerprint: {run.dataset_fingerprint}</p><ReviewedModelLineage record={run} /><details className="mt-6 text-xs"><summary className="cursor-pointer font-semibold text-emerald-800">Configuration and processing counts</summary><div className="mt-4 space-y-6"><MlMetadata values={run.configuration} /><MlMetadata values={run.counts} /><MlMetadata values={run.splits} /></div></details></section>{run.status === 'COMPLETED' ? <Suspense fallback={<MlLoading>Loading persisted model comparison...</MlLoading>}><MlResults runId={run.id} scope={scope} /></Suspense> : <div className="rounded-xl border border-stone-200 bg-white p-6 text-sm leading-6 text-stone-500">{run.status === 'FAILED' ? 'This experiment failed. No completed comparison is claimed. Review the sanitized error and dataset eligibility before starting another experiment.' : 'Evaluation metrics and saved model metadata will appear after the real worker completes this experiment.'}</div>}</>
}

function RunHistory({ scope }) {
  const [page, setPage] = useState(1)
  const [status, setStatus] = useState('')
  const params = { page, page_size: 20, ...(status && { status }) }
  const query = useQuery({ queryKey: [...scope, 'runs', params], queryFn: ({ signal }) => fetchTrainingRuns(params, signal), retry: false, refetchInterval: (query) => query.state.data?.items.some((run) => activeRun(run.status)) ? 3000 : false })
  return <section className="overflow-hidden rounded-2xl border border-stone-200 bg-white"><div className="flex flex-wrap items-center justify-between gap-4 p-6"><h2 className="text-base font-semibold text-stone-800">Persisted training history</h2><div><label htmlFor="ml-run-status" className="filter-label">Run status</label><select id="ml-run-status" className="form-input !py-2 !text-xs" value={status} onChange={(event) => { setStatus(event.target.value); setPage(1) }}><option value="">All statuses</option>{runStatuses.map((value) => <option key={value}>{value}</option>)}</select></div></div>{query.isPending ? <MlLoading>Loading authorized run history...</MlLoading> : query.isError ? <MlError query={query} label="Retry run history" /> : <><div className="overflow-x-auto"><table className="catalog-table" aria-label="ML training run history"><thead><tr><th>Run</th><th>Dataset provenance</th><th>Status / stage</th><th>Created</th><th>Runtime</th><th>Review</th></tr></thead><tbody>{query.data.items.length ? query.data.items.map((run) => <tr key={run.id}><td className="font-semibold text-stone-700">#{run.id}</td><td><MlSource type={run.dataset_type} label={run.provenance_label} /></td><td><MlStatus status={run.status} /><p className="mt-2 text-[10px] text-stone-400">{run.stage}</p></td><td className="whitespace-nowrap text-[11px]">{mlDate(run.created_at)}</td><td>{run.runtime_seconds === null ? 'Pending' : `${mlNumber(run.runtime_seconds, 2)} s`}</td><td><Link aria-label={`Review training run ${run.id}`} className="text-xs font-semibold text-emerald-800" to={`/app/ml/runs/${run.id}`}>Review run</Link></td></tr>) : <tr><td colSpan={6} className="!py-12 text-center text-stone-500">No training runs match these filters. Review dataset eligibility before starting an experiment.</td></tr>}</tbody></table></div><MlPagination data={query.data} setPage={setPage} name="run history" /></>}</section>
}

export default function MlRunsPage({ detail = false }) {
  const { store } = useIdentity()
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const { runId } = useParams()
  const scope = ['ml', sessionVersion, store.id]
  const validId = /^[1-9]\d*$/.test(runId || '') && Number.isSafeInteger(Number(runId))
  return <><MlHeader title={detail ? 'Training run review' : 'Training run history'} />{detail ? validId ? <RunDetail key={runId} runId={Number(runId)} scope={scope} /> : <p role="alert" className="text-sm text-red-700">This training run identifier is invalid.</p> : <RunHistory scope={scope} />}</>
}
