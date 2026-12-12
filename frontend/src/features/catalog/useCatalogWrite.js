import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { catalogErrorMessage, deactivateCatalog, saveCatalog } from '../../api/catalog'
import { useAuthStore } from '../../store/useAuthStore'

export function useCatalogWrite(kind, storeId, onSuccess) {
  const client = useQueryClient()
  const active = useRef(false)
  const controller = useRef(null)
  const [state, setState] = useState({ pending: false, error: null })
  useEffect(() => { active.current = true; return () => { active.current = false; controller.current?.abort() } }, [])
  async function write({ values, id, deactivate = false }) {
    if (controller.current) return
    const { token, sessionVersion, store, role } = useAuthStore.getState()
    if (!token || store?.id !== storeId || role !== 'ADMIN') return
    const requestController = new AbortController()
    controller.current = requestController
    const current = () => {
      const next = useAuthStore.getState()
      return active.current && !requestController.signal.aborted && next.token === token && next.sessionVersion === sessionVersion && next.store?.id === storeId && next.role === 'ADMIN'
    }
    setState({ pending: true, error: null })
    try {
      const record = deactivate ? await deactivateCatalog(kind, id, requestController.signal) : await saveCatalog(kind, values, id, requestController.signal)
      if (!current()) return
      client.invalidateQueries({ queryKey: ['catalog', sessionVersion, storeId] })
      client.invalidateQueries({ queryKey: ['dashboard', sessionVersion, storeId] })
      client.invalidateQueries({ queryKey: ['inventory', sessionVersion, storeId] })
      for (const key of ['ml', 'forecasts', 'reorder', 'pos', 'data-quality']) client.invalidateQueries({ queryKey: [key, sessionVersion, storeId] })
      setState({ pending: false, error: null })
      toast.success(`${kind === 'categories' ? 'Category' : kind === 'products' ? 'Product' : 'Supplier'} ${deactivate ? 'deactivated' : id ? 'updated' : 'created'}.`)
      onSuccess(record)
    } catch (error) {
      if (current()) { const message = catalogErrorMessage(error); setState({ pending: false, error: message }); toast.error(message) }
    } finally { if (controller.current === requestController) controller.current = null }
  }
  return { ...state, write }
}
