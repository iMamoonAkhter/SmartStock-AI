import { useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useAuthStore } from '../../store/useAuthStore'
import { toast } from 'sonner'

export default function SessionBoundary({ children }) {
  const client = useQueryClient()
  const token = useAuthStore((state) => state.token)
  const expiresAt = useAuthStore((state) => state.expiresAt)
  const sessionVersion = useAuthStore((state) => state.sessionVersion)

  useEffect(() => useAuthStore.subscribe((state, previous) => {
    if (previous.token && (previous.token !== state.token || previous.sessionVersion !== state.sessionVersion || previous.store?.id !== state.store?.id || (previous.role === 'ADMIN' && state.role !== 'ADMIN'))) {
      client.cancelQueries()
      client.clear()
      toast.dismiss()
    }
  }), [client])

  useEffect(() => {
    if (!token) return
    const expire = () => {
      if (useAuthStore.getState().sessionVersion === sessionVersion) useAuthStore.getState().clearSession('Your session has expired. Please sign in again.', token)
    }
    const remaining = expiresAt - Date.now()
    if (remaining <= 0) { expire(); return }
    const timer = window.setTimeout(expire, Math.min(remaining, 2_147_483_647))
    return () => window.clearTimeout(timer)
  }, [token, expiresAt, sessionVersion])

  return children
}
