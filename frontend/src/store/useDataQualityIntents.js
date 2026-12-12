import { create } from 'zustand'
import { useAuthStore } from './useAuthStore'

// A review is one frozen, memory-only intent. Uncertain writes retain their
// exact key/body across page navigation; no evidence or token enters storage.
export const useDataQualityIntents = create((set) => ({
  intents: {},
  put: (scope, intent) => set((state) => ({ intents: { ...state.intents, [scope]: structuredClone(intent) } })),
  clear: (scope) => set((state) => ({ intents: scope ? Object.fromEntries(Object.entries(state.intents).filter(([key]) => key !== scope)) : {} })),
}))

useAuthStore.subscribe((next, previous) => {
  if (!next.token || next.sessionVersion !== previous.sessionVersion || next.store?.id !== previous.store?.id || next.role !== 'ADMIN') useDataQualityIntents.getState().clear()
})
