import { useEffect } from 'react'
import { useQueryClient } from '@tanstack/react-query'
import { useAuthStore } from '../../store/useAuthStore'
import { invalidatePosViews } from './cache'

export default function PosCacheBoundary() {
  const client = useQueryClient()
  const version = useAuthStore((state) => state.sessionVersion)
  const storeId = useAuthStore((state) => state.store?.id)
  useEffect(() => {
    if (!storeId || typeof BroadcastChannel !== 'function') return
    const channel = new BroadcastChannel('smartstock-pos-stock')
    channel.onmessage = ({ data }) => {
      const auth = useAuthStore.getState()
      if (data?.type === 'stock-changed' && data.storeId === storeId && auth.token && auth.sessionVersion === version && auth.store?.id === storeId) invalidatePosViews(client, version, storeId)
    }
    return () => channel.close()
  }, [client, version, storeId])
  return null
}
