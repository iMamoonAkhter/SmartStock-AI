import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { dataQualityErrorMessage, definitiveDataQualityRejection, writeDataQuality } from '../../api/dataQuality'
import { useAuthStore } from '../../store/useAuthStore'
import { useDataQualityIntents } from '../../store/useDataQualityIntents'

export default function useDataQualityWrite(operation, storeId, onSuccess) {
  const version = useAuthStore((state) => state.sessionVersion)
  const scope = `${version}:${storeId}:${operation}`
  const intent = useDataQualityIntents((state) => state.intents[scope])
  const client = useQueryClient()
  const mounted = useRef(false)
  const controller = useRef(null)
  const [pending, setPending] = useState(false)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; controller.current?.abort() } }, [])
  const allowed = (auth) => auth.token && auth.role === 'ADMIN' && auth.store?.id === storeId && auth.sessionVersion === version
  function review(path, values, description) {
    if (!allowed(useAuthStore.getState()) || controller.current || useDataQualityIntents.getState().intents[scope]) return
    useDataQualityIntents.getState().put(scope, { path, payload: { ...values, idempotency_key: crypto.randomUUID() }, description, status: 'review', error: null })
  }
  function clear() {
    const saved = useDataQualityIntents.getState().intents[scope]
    if (!controller.current && ['review', 'rejected', 'success'].includes(saved?.status)) {
      useDataQualityIntents.getState().clear(scope)
      if (saved.status === 'rejected') client.invalidateQueries({ queryKey: ['data-quality', version, storeId] })
    }
  }
  async function confirm() {
    const saved = useDataQualityIntents.getState().intents[scope]
    const auth = useAuthStore.getState()
    if (!saved || controller.current || !allowed(auth) || saved.status === 'success') return
    const request = new AbortController(); controller.current = request
    const current = () => { const next = useAuthStore.getState(); return mounted.current && !request.signal.aborted && next.token === auth.token && allowed(next) }
    setPending(true)
    useDataQualityIntents.getState().put(scope, { ...saved, status: 'submitted', error: null })
    try {
      const result = await writeDataQuality(saved.path, saved.payload, request.signal)
      if (!current()) return
      useDataQualityIntents.getState().put(scope, { ...saved, status: 'success', result, error: null })
      client.invalidateQueries({ queryKey: ['data-quality', version, storeId] })
      onSuccess?.(result)
    } catch (error) {
      if (!current()) return
      useDataQualityIntents.getState().put(scope, { ...saved, status: definitiveDataQualityRejection(error) ? 'rejected' : 'uncertain', error: dataQualityErrorMessage(error) })
      if (error.response?.status === 409) client.invalidateQueries({ queryKey: ['data-quality', version, storeId] })
    } finally { if (controller.current === request) controller.current = null; if (current()) setPending(false) }
  }
  return { intent, pending, review, clear, confirm }
}
