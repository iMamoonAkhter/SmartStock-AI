import { useNavigate, useParams } from 'react-router-dom'
import { useIdentity } from '../features/auth/ProtectedRoute'
import ReviewedDatasetsWorkspace from '../features/reviewed-datasets/ReviewedDatasetsWorkspace'
import { useAuthStore } from '../store/useAuthStore'

export default function ReviewedDatasetsPage() {
  const { store } = useIdentity()
  const version = useAuthStore((state) => state.sessionVersion)
  const { datasetId } = useParams()
  const navigate = useNavigate()
  const valid = datasetId === undefined || (/^[1-9]\d*$/.test(datasetId) && Number.isSafeInteger(Number(datasetId)))
  if (!valid) return <p role="alert" className="text-sm text-red-700">This reviewed dataset identifier is invalid.</p>
  return <ReviewedDatasetsWorkspace store={store} version={version} datasetId={datasetId ? Number(datasetId) : null} onOpen={(id) => navigate(`/app/data-quality/reviewed-datasets/${id}`)} onQueued={(run) => navigate(`/app/ml/runs/${run.id}`)} />
}
