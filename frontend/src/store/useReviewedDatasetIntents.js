import { create } from 'zustand'
import { useAuthStore } from './useAuthStore'

// Memory only. One unresolved intent per operation/store prevents a second
// uncertain assessment, approval or evaluation from acquiring a fresh key.
export const useReviewedDatasetIntents = create((set) => ({
  intents: {},
  put: (scope, intent) => set((state) => ({ intents: { ...state.intents, [scope]: structuredClone(intent) } })),
  clear: (scope) => set((state) => ({ intents: scope ? Object.fromEntries(Object.entries(state.intents).filter(([key]) => key !== scope)) : {} })),
}))
useAuthStore.subscribe((next, previous) => {
  if (!next.token || next.sessionVersion !== previous.sessionVersion || next.store?.id !== previous.store?.id || next.role !== 'ADMIN') useReviewedDatasetIntents.getState().clear()
})
