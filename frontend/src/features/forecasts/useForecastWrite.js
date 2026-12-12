import { useEffect, useRef, useState } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { forecastErrorMessage, submitForecastOperation } from '../../api/forecasts'
import { useAuthStore } from '../../store/useAuthStore'
import { useForecastIntents } from '../../store/useForecastIntents'

export default function useForecastWrite(kind, storeId, onSuccess) {
  const sessionVersion = useAuthStore((state) => state.sessionVersion)
  const scope = `${sessionVersion}:${storeId}:${kind}`
  const intent = useForecastIntents((state) => state.intents[scope])
  const client = useQueryClient()
  const mounted = useRef(false)
  const controller = useRef(null)
  const [pending, setPending] = useState(false)
  const [error, setError] = useState(null)
  useEffect(() => { mounted.current = true; return () => { mounted.current = false; controller.current?.abort() } }, [])
  function review(operation, targetId, values, labels = {}) {
    const auth = useAuthStore.getState()
    if (!auth.token || auth.role !== 'ADMIN' || auth.store?.id !== storeId || auth.sessionVersion !== sessionVersion || controller.current || intent) return
    const payload = structuredClone({ ...values, request_key: crypto.randomUUID() })
    useForecastIntents.getState().put(scope, { operation, targetId, payload, labels, status: 'review' })
    setError(null)
  }
  function clear() { if (!controller.current && intent?.status === 'review') useForecastIntents.getState().clear(scope) }
  async function confirm() {
    const saved = useForecastIntents.getState().intents[scope]
    const auth = useAuthStore.getState()
    if (!saved || controller.current || !auth.token || auth.role !== 'ADMIN' || auth.store?.id !== storeId || auth.sessionVersion !== sessionVersion) return
    const request = new AbortController(); controller.current = request
    const current = () => { const next = useAuthStore.getState(); return mounted.current && !request.signal.aborted && next.token === auth.token && next.sessionVersion === sessionVersion && next.store?.id === storeId && next.role === 'ADMIN' }
    setPending(true); setError(null)
    useForecastIntents.getState().put(scope, { ...saved, status: 'submitted' })
    try {
      const result = await submitForecastOperation(saved.operation, saved.targetId, saved.payload, request.signal)
      if (!current()) return
      useForecastIntents.getState().clear(scope)
      for (const key of ['ml', 'forecasts', 'reorder']) client.invalidateQueries({ queryKey: [key, sessionVersion, storeId] })
      setPending(false)
      onSuccess?.(result)
    } catch (failure) {
      if (!current()) return
      const message = forecastErrorMessage(failure)
      // A definite server rejection did not complete this intended operation.
      // Uncertain transport/5xx/schema failures keep the reviewed UUID/payload.
      if ([400, 401, 403, 404, 409, 422].includes(failure.response?.status)) useForecastIntents.getState().clear(scope)
      else useForecastIntents.getState().put(scope, { ...saved, status: 'uncertain' })
      setError(message); setPending(false)
    } finally { if (controller.current === request) controller.current = null }
  }
  return { intent, pending, error, review, clear, confirm }
}
