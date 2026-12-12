import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { toast } from 'sonner'
import { inventoryErrorMessage, isDefinitiveInventoryRejection, submitInventory } from '../../api/inventory'
import { useAuthStore } from '../../store/useAuthStore'
import { useInventoryIntents } from '../../store/useInventoryIntents'

export function useInventoryWrite(kind, storeId) {
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const scope = `${sessionVersion}:${storeId}:${kind}`
  const intent = useInventoryIntents((state) => state.intents[scope])
  const client = useQueryClient()
  const active = useRef(false)
  const controller = useRef(null)
  const [pending, setPending] = useState(false)
  useEffect(() => {
    active.current = true
    return () => { active.current = false; controller.current?.abort() }
  }, [])
  function preview(values, labels = {}) {
    const auth = useAuthStore.getState()
    if (auth.role !== 'ADMIN' || auth.store?.id !== storeId || !auth.token) return
    const payload = JSON.parse(JSON.stringify({ ...values, idempotency_key: crypto.randomUUID() }))
    useInventoryIntents.getState().put(scope, { payload, labels, status: 'preview', error: null })
  }
  function clear() { if (!controller.current) useInventoryIntents.getState().clear(scope) }
  async function confirm() {
    const currentIntent = useInventoryIntents.getState().intents[scope]
    if (!currentIntent || currentIntent.status === 'success' || controller.current) return
    const auth = useAuthStore.getState()
    if (!auth.token || auth.role !== 'ADMIN' || auth.store?.id !== storeId || auth.sessionVersion !== sessionVersion) return
    const requestController = new AbortController()
    controller.current = requestController
    const current = () => {
      const next = useAuthStore.getState()
      return active.current && !requestController.signal.aborted && next.token === auth.token && next.sessionVersion === sessionVersion && next.store?.id === storeId && next.role === 'ADMIN'
    }
    setPending(true)
    useInventoryIntents.getState().put(scope, { ...currentIntent, status: 'submitted', error: null })
    try {
      const result = await submitInventory(kind, currentIntent.payload, requestController.signal)
      if (!current()) return
      useInventoryIntents.getState().put(scope, { ...currentIntent, status: 'success', result, error: null })
      for (const key of ['inventory', 'catalog', 'dashboard', 'forecasts', 'reorder', 'pos', 'data-quality']) client.invalidateQueries({ queryKey: [key, sessionVersion, storeId] })
      toast.success(kind === 'receipts' ? 'Stock received and recorded.' : 'Stock adjustment recorded.')
    } catch (error) {
      if (!current()) return
      const message = inventoryErrorMessage(error)
      useInventoryIntents.getState().put(scope, { ...currentIntent, status: isDefinitiveInventoryRejection(error) ? 'rejected' : 'uncertain', error: message })
      toast.error(message)
    } finally { if (controller.current === requestController) controller.current = null; if (current()) setPending(false) }
  }
  return { intent, pending, preview, clear, confirm }
}
