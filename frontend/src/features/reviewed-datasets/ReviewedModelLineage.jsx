import { Link } from 'react-router-dom'

export default function ReviewedModelLineage({ record }) {
  if (record.dataset_type !== 'reviewed_sales') return null
  const datasetId = record.reviewed_dataset_id || record.configuration?.reviewed_dataset_id
  const manifestHash = record.reviewed_manifest_hash || record.dataset_fingerprint
  return <section className="mt-5 rounded-xl border border-amber-200 bg-amber-50 p-4 text-xs leading-6 text-amber-900"><h3 className="font-semibold">Explicit reviewed observed-sales origin</h3><p>Gross original observations and evidenced open-day zeros retain approved dataset lineage. Returns are separate refund events. Evaluation does not establish latent demand or owner-store accuracy.</p>{Number.isSafeInteger(datasetId) && <Link className="mt-3 inline-block font-semibold text-emerald-800 hover:underline" to={`/app/data-quality/reviewed-datasets/${datasetId}`}>Inspect reviewed dataset #{datasetId}</Link>}{manifestHash && <p className="mt-3 break-all font-mono text-[10px]">Reviewed manifest: {manifestHash}</p>}<p className="mt-3">REVIEWED_RELEASE_UNSUPPORTED: This origin is evaluated only. Deployment refit and activation remain unavailable; legacy seven-day releases stay separate.</p></section>
}
