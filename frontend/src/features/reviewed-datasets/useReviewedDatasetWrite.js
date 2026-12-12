import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { definitiveReviewedRejection, reviewedDatasetError, writeReviewedOperation } from '../../api/reviewedDatasets'
import { useAuthStore } from '../../store/useAuthStore'
import { useReviewedDatasetIntents } from '../../store/useReviewedDatasetIntents'

export default function useReviewedDatasetWrite(operation, storeId, onSuccess) {
  const version = useAuthStore((state) => state.sessionVersion)
  const scope = `${version}:${storeId}:${operation}`
  const intent = useReviewedDatasetIntents((state) => state.intents[scope])
  const client = useQueryClient()
  const controller = useRef(null), mounted = useRef(false)
  const [pending, setPending] = useState(false)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; controller.current?.abort() } }, [])
  const allowed = (auth) => auth.token && auth.role === 'ADMIN' && auth.sessionVersion === version && auth.store?.id === storeId
  function review(targetId, values, description) {
    if (!allowed(useAuthStore.getState()) || controller.current || useReviewedDatasetIntents.getState().intents[scope]) return
    useReviewedDatasetIntents.getState().put(scope, { operation, targetId, description, status: 'review', error: null, payload: { ...values, [operation === 'train' ? 'request_key' : 'idempotency_key']: crypto.randomUUID() } })
  }
  function clear() {
    const saved = useReviewedDatasetIntents.getState().intents[scope]
    if (!controller.current && ['review', 'rejected'].includes(saved?.status)) {
      useReviewedDatasetIntents.getState().clear(scope)
      if (saved.status === 'rejected') client.invalidateQueries({ queryKey: ['data-quality', version, storeId] })
    }
  }
  async function confirm() {
    const saved = useReviewedDatasetIntents.getState().intents[scope], auth = useAuthStore.getState()
    if (!saved || controller.current || !allowed(auth)) return
    const request = new AbortController(); controller.current = request
    const current = () => { const next = useAuthStore.getState(); return mounted.current && !request.signal.aborted && next.token === auth.token && allowed(next) }
    setPending(true); useReviewedDatasetIntents.getState().put(scope, { ...saved, status: 'submitted', error: null })
    try {
      const result = await writeReviewedOperation(saved.operation, saved.targetId, saved.payload, request.signal)
      if (!current()) return
      useReviewedDatasetIntents.getState().clear(scope)
      client.invalidateQueries({ queryKey: ['data-quality', version, storeId] })
      if (saved.operation === 'train') client.invalidateQueries({ queryKey: ['ml', version, storeId] })
      onSuccess?.(result)
    } catch (error) {
      if (!current()) return
      useReviewedDatasetIntents.getState().put(scope, { ...saved, status: definitiveReviewedRejection(error) ? 'rejected' : 'uncertain', error: reviewedDatasetError(error) })
      if (error.response?.status === 409) client.invalidateQueries({ queryKey: ['data-quality', version, storeId] })
    } finally { if (controller.current === request) controller.current = null; if (current()) setPending(false) }
  }
  return { intent, pending, review, clear, confirm }
}
