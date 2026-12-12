import { create } from 'zustand'
import { useAuthStore } from './useAuthStore'

// Memory only. An uncertain response retains the exact reviewed payload/key.
export const useForecastIntents = create((set) => ({ intents: {}, put: (scope, intent) => set((state) => ({ intents: { ...state.intents, [scope]: intent } })), clear: (scope) => set((state) => ({ intents: Object.fromEntries(Object.entries(state.intents).filter(([key]) => key !== scope)) })), clearAll: () => set({ intents: {} }) }))
useAuthStore.subscribe((next, previous) => {
  if (!next.token || next.sessionVersion !== previous.sessionVersion || next.store?.id !== previous.store?.id || next.role !== 'ADMIN') useForecastIntents.getState().clearAll()
})
