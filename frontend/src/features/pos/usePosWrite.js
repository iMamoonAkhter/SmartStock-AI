import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { definitivePosRejection, fetchPosReturns, posErrorMessage, recoverPosSale, submitPosOperation } from '../../api/pos'
import { useAuthStore } from '../../store/useAuthStore'
import { usePosWorkspace } from '../../store/usePosWorkspace'
import { announcePosStockChange, invalidatePosViews } from './cache'

export default function usePosWrite(kind, storeId, saleId, onSuccess) {
  const version = useAuthStore((state) => state.sessionVersion)
  const scope = `${version}:${storeId}:${kind}${saleId ? `:${saleId}` : ''}`
  const intent = usePosWorkspace((state) => state.intents[scope])
  const client = useQueryClient()
  const mounted = useRef(false)
  const controller = useRef(null)
  const [pending, setPending] = useState(false)
  const [lookupMessage, setLookupMessage] = useState(null)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; controller.current?.abort() } }, [])
  const allowed = (auth) => auth.token && auth.sessionVersion === version && auth.store?.id === storeId && (kind !== 'return' || auth.role === 'ADMIN')
  function review(values, labels) {
    if (!allowed(useAuthStore.getState()) || controller.current || usePosWorkspace.getState().intents[scope]) return
    usePosWorkspace.getState().put(scope, { payload: { ...values, idempotency_key: crypto.randomUUID() }, labels, status: 'review', error: null })
    setLookupMessage(null)
  }
  function clear() {
    const saved = usePosWorkspace.getState().intents[scope]
    if (!controller.current && ['review', 'rejected'].includes(saved?.status)) usePosWorkspace.getState().clearIntent(scope)
  }
  async function perform(recovery = false) {
    const saved = usePosWorkspace.getState().intents[scope]
    const auth = useAuthStore.getState()
    if (!saved || controller.current || !allowed(auth)) return
    const request = new AbortController(); controller.current = request
    const current = () => { const next = useAuthStore.getState(); return mounted.current && !request.signal.aborted && next.token === auth.token && next.role === auth.role && allowed(next) }
    setPending(true); setLookupMessage(null)
    if (!recovery) usePosWorkspace.getState().put(scope, { ...saved, status: 'submitted', error: null })
    try {
      const result = recovery ? kind === 'sale' ? await recoverPosSale(saved.payload.idempotency_key, request.signal) : (await fetchPosReturns(saleId, request.signal)).items.find((item) => item.idempotency_key === saved.payload.idempotency_key) : await submitPosOperation(kind, saleId, saved.payload, request.signal)
      if (!current()) return
      if (!result) { setLookupMessage('No committed return with this key was found. The outcome can still be in flight; retry only this identical saved request.'); return }
      if (result.idempotency_key !== saved.payload.idempotency_key) throw new Error('UNEXPECTED_OPERATION_RESPONSE')
      usePosWorkspace.getState().clearIntent(scope)
      if (kind === 'sale') usePosWorkspace.getState().clearCart(`${version}:${storeId}`)
      invalidatePosViews(client, version, storeId)
      announcePosStockChange(storeId)
      onSuccess(result)
    } catch (error) {
      if (!current()) return
      if (recovery) setLookupMessage(error.response?.status === 404 ? 'No committed receipt with this key was found. The outcome can still be in flight; retry only this identical saved request.' : posErrorMessage(error))
      else usePosWorkspace.getState().put(scope, { ...saved, status: definitivePosRejection(error) ? 'rejected' : 'uncertain', error: posErrorMessage(error) })
    } finally { if (controller.current === request) controller.current = null; if (current()) setPending(false) }
  }
  return { intent, pending, lookupMessage, review, clear, confirm: () => perform(), recover: () => perform(true) }
}
