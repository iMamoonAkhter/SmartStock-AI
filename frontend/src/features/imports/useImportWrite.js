import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { importErrorMessage } from '../../api/imports'
import { useAuthStore } from '../../store/useAuthStore'

// A timed-out confirmation retains the identical revision for safe replay.
export default function useImportWrite(storeId) {
  const client = useQueryClient()
  const active = useRef(false)
  const controller = useRef(null)
  const [state, setState] = useState({ pending: false, error: null })
  useEffect(() => { active.current = true; return () => { active.current = false; controller.current?.abort() } }, [])
  async function run(operation, onSuccess, { quiet = false, changed = false, onError } = {}) {
    if (controller.current) return
    const { token, sessionVersion, store, role } = useAuthStore.getState()
    if (!token || store?.id !== storeId || role !== 'ADMIN') return
    const request = new AbortController()
    controller.current = request
    const current = () => {
      const next = useAuthStore.getState()
      return active.current && !request.signal.aborted && next.token === token && next.sessionVersion === sessionVersion && next.store?.id === storeId && next.role === 'ADMIN'
    }
    setState({ pending: true, error: null })
    try {
      const result = await operation(request.signal)
      if (!current()) return
      if (changed) {
        for (const key of ['imports', 'historical-sales', 'catalog', 'dashboard', 'ml', 'forecasts', 'reorder', 'pos', 'data-quality']) client.invalidateQueries({ queryKey: [key, sessionVersion, storeId] })
      }
      setState({ pending: false, error: null })
      onSuccess?.(result)
    } catch (error) {
      if (current()) {
        const message = importErrorMessage(error)
        setState({ pending: false, error: message })
        if (!quiet) toast.error(message)
        onError?.(error)
      }
    } finally { if (controller.current === request) controller.current = null }
  }
  return { ...state, run }
}
