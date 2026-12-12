import { createContext, useContext, useEffect } from 'react'
import { useQuery } from '@tanstack/react-query'
import { Navigate, Outlet, useLocation } from 'react-router-dom'
import { LoaderCircle, ShieldAlert } from 'lucide-react'
import { authErrorMessage, fetchIdentity } from '../../api/auth'
import { useAuthStore } from '../../store/useAuthStore'

const IdentityContext = createContext(null)
export function useIdentity() { return useContext(IdentityContext) }

export function AccessDenied() {
  return <section className="rounded-2xl border border-amber-200 bg-amber-50 p-7"><ShieldAlert className="mb-4 text-amber-700" aria-hidden="true" size={28} /><h1 className="text-xl font-semibold text-stone-900">Access denied</h1><p className="mt-3 text-sm leading-6 text-stone-600">Your current store role does not have permission to view this page. Contact your store administrator if your access needs to change.</p></section>
}

export default function ProtectedRoute() {
  const token = useAuthStore((state) => state.token)
  const location = useLocation()
  if (!token) return <Navigate to="/login" replace state={{ from: location.pathname }} />
  return <VerifiedRoute token={token} />
}

function VerifiedRoute({ token }) {
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const identity = useQuery({ queryKey: ['identity', sessionVersion], queryFn: ({ signal }) => fetchIdentity(signal), retry: false, staleTime: 0, refetchInterval: 60_000, refetchOnWindowFocus: true })

  useEffect(() => {
    if (identity.data && token) useAuthStore.getState().updateIdentity(token, identity.data)
  }, [identity.data, token])

  if (identity.isPending) return <div role="status" className="flex min-h-screen items-center justify-center gap-3 text-sm text-emerald-900"><LoaderCircle size={20} className="animate-spin" aria-hidden="true" />Verifying your session…</div>
  if (identity.isError) return <main className="mx-auto max-w-lg px-6 py-20">{identity.error.response?.status === 403 ? <AccessDenied /> : <><h1 className="text-xl font-semibold text-stone-900">We couldn’t verify your session</h1><p role="alert" className="mt-3 text-sm text-stone-600">{authErrorMessage(identity.error)}</p><button type="button" className="primary-button mt-6" onClick={() => identity.refetch()}>Try again</button></>}<button type="button" className="mt-6 block text-sm font-semibold text-emerald-800 hover:underline" onClick={() => useAuthStore.getState().clearSession()}>Return to sign in</button></main>
  return <IdentityContext.Provider key={`${sessionVersion}-${identity.data.store.id}`} value={identity.data}><Outlet /></IdentityContext.Provider>
}

export function AdminRoute() {
  const identity = useIdentity()
  return identity?.role === 'ADMIN' ? <Outlet /> : <AccessDenied />
}
