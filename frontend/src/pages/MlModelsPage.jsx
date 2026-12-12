import { useState } from 'react'
import ReviewedModelLineage from '../features/reviewed-datasets/ReviewedModelLineage'
import { useQuery } from '@tanstack/react-query'
import { Link } from 'react-router-dom'
import { fetchMlModel, fetchMlModels } from '../api/ml'
import { useIdentity } from '../features/auth/ProtectedRoute'
import { MlError, MlHeader, MlLoading, MlMetadata, MlPagination, MlSource } from '../features/ml/MlShared'
import { mlDate } from '../features/ml/format'
import ModelReleases, { ReleaseCandidateReview } from '../features/forecasts/ModelReleases'
import { useAuthStore } from '../store/useAuthStore'

function ModelDetail({ id, scope, onReleased }) {
  const query = useQuery({ queryKey: [...scope, 'model', id], queryFn: ({ signal }) => fetchMlModel(id, signal), retry: false })
  if (query.isPending) return <MlLoading>Loading safe model metadata...</MlLoading>
  if (query.isError) return <MlError query={query} label="Retry model metadata" />
  const model = query.data
  return <section className="mt-6 rounded-2xl border border-stone-200 bg-white p-6"><h2 className="mb-5 text-base font-semibold text-stone-800">Model version #{model.id}</h2><MlSource type={model.dataset_type} label={model.provenance_label} /><p className="mt-4 text-xs leading-6 text-stone-500">Versioned artifact metadata is read-only. Public benchmark models remain separate from local store models. Evaluation versions remain immutable; only a verified current-store candidate may create a separate deployment release below.</p><div className="mt-6"><MlMetadata values={{ format: model.format, activation_state: model.activation_state, artifact_reference: model.artifact_reference, artifact_checksum: model.artifact_checksum, created_at: model.created_at, features: model.features, granularity: model.granularity, selected_candidate: model.selected_candidate, model_reference: model.model_reference, model_checksum: model.model_checksum, runtime_seconds: model.runtime_seconds }} /></div><h3 className="mb-4 mt-6 text-xs font-semibold text-stone-700">Recorded hyperparameters</h3><MlMetadata values={model.hyperparameters} /><h3 className="mb-4 mt-6 text-xs font-semibold text-stone-700">Reproducibility metadata</h3><MlMetadata values={{ dependency_versions: model.dependency_versions, encoders: model.encoders }} /><Link to={`/app/ml/runs/${model.run_id}`} className="mt-6 inline-block text-xs font-semibold text-emerald-800">Review source training run #{model.run_id}</Link><ReviewedModelLineage record={model} /><ReleaseCandidateReview model={model} scope={scope} onReleased={onReleased} /></section>
}

export default function MlModelsPage() {
  const { store } = useIdentity()
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const [page, setPage] = useState(1)
  const [selected, setSelected] = useState(null)
  const [selectedRelease, setSelectedRelease] = useState(null)
  const scope = ['ml', sessionVersion, store.id]
  const params = { page, page_size: 20 }
  const query = useQuery({ queryKey: [...scope, 'models', params], queryFn: ({ signal }) => fetchMlModels(params, signal), retry: false })
  return <><MlHeader title="Model versions">Historical evaluation versions and separately reviewed current-store deployment releases. Only a verified store release can be explicitly activated for seven-day serving.</MlHeader><ModelReleases scope={scope} selected={selectedRelease} onSelect={setSelectedRelease} /><section className="overflow-hidden rounded-2xl border border-stone-200 bg-white"><div className="p-6"><h2 className="text-base font-semibold text-stone-800">Authorized versioned artifacts</h2><p className="mt-3 text-xs leading-6 text-stone-500">Only safe server-owned metadata is displayed. There is no model upload. Public historical family-level benchmarks cannot be activated for this store.</p></div>{query.isPending ? <MlLoading>Loading model versions...</MlLoading> : query.isError ? <MlError query={query} label="Retry model versions" /> : <><div className="overflow-x-auto"><table className="catalog-table" aria-label="ML model versions"><thead><tr><th>Version / run</th><th>Provenance</th><th>Format</th><th>Activation</th><th>Created</th><th>Metadata</th></tr></thead><tbody>{query.data.items.length ? query.data.items.map((model) => <tr key={model.id}><td className="font-semibold text-stone-700">#{model.id}<Link to={`/app/ml/runs/${model.run_id}`} className="mt-2 block text-[10px] font-normal text-emerald-800">Run #{model.run_id}</Link></td><td><MlSource type={model.dataset_type} label={model.provenance_label} /></td><td>{model.format}</td><td>{model.activation_state}</td><td className="whitespace-nowrap text-[11px]">{mlDate(model.created_at)}</td><td><button className="secondary-button" aria-label={`Review model version ${model.id}`} onClick={() => setSelected(model.id)}>Review metadata</button></td></tr>) : <tr><td colSpan={6} className="!py-12 text-center text-stone-500">No saved model versions are available. A completed experiment will create a versioned artifact.</td></tr>}</tbody></table></div><MlPagination data={query.data} setPage={setPage} name="model versions" /></>}</section>{selected && <ModelDetail key={selected} id={selected} scope={scope} onReleased={(release) => setSelectedRelease(release.id)} />}</>
}
