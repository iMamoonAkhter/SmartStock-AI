import { useQuery } from '@tanstack/react-query'
import { useParams } from 'react-router-dom'
import { Printer } from 'lucide-react'
import { fetchPosReceipt } from '../api/pos'
import { useIdentity } from '../features/auth/ProtectedRoute'
import PosReceipt from '../features/pos/PosReceipt'
import PosReturnForm from '../features/pos/PosReturnForm'
import { PosError, PosHeader, PosLoading } from '../features/pos/PosShared'
import { useAuthStore } from '../store/useAuthStore'

export default function PosReceiptPage() {
  const { saleId } = useParams()
  const { store, role } = useIdentity()
  const version = useAuthStore((state) => state.sessionVersion)
  const valid = /^[1-9]\d*$/.test(saleId || '') && Number.isSafeInteger(Number(saleId))
  const query = useQuery({ queryKey: ['pos', version, store.id, 'receipt', saleId], queryFn: ({ signal }) => fetchPosReceipt(saleId, signal), enabled: valid, retry: false, staleTime: 0 })
  return <><PosHeader title="Saved cash receipt" description="The original sale, exact cash amounts and linked returns come from committed server records. Printing uses your browser; it does not post a new transaction." />{!valid ? <p role="alert" className="text-sm text-red-700">The receipt identifier is invalid.</p> : query.isPending ? <PosLoading>Loading committed receipt...</PosLoading> : query.isError ? <PosError query={query} label="Retry saved receipt" /> : <><div className="pos-no-print mb-5 flex justify-end"><button className="secondary-button" onClick={() => window.print()}><Printer size={16} aria-hidden="true" />Print receipt</button></div><PosReceipt sale={query.data} />{role === 'ADMIN' && <PosReturnForm key={saleId} sale={query.data} />}</>}</>
}
