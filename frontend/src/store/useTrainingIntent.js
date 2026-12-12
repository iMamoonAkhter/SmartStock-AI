import { create } from 'zustand'
import { useAuthStore } from './useAuthStore'

// An uncertain queued request retains its immutable key and snapshot in memory.
export const useTrainingIntent = create((set) => ({ intent: null, put: (intent) => set({ intent }), clear: () => set({ intent: null }) }))
useAuthStore.subscribe((next, previous) => {
  if (!next.token || next.sessionVersion !== previous.sessionVersion || next.store?.id !== previous.store?.id || next.role !== 'ADMIN') useTrainingIntent.getState().clear()
})
