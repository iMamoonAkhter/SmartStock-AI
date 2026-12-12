import { create } from 'zustand'
import { useAuthStore } from './useAuthStore'

// Memory only, scoped to one verified login/store. An uncertain request keeps
// its exact payload/key when its page is revisited; it is never silently rebuilt.
export const useInventoryIntents = create((set) => ({
  intents: {},
  put: (scope, intent) => set((state) => ({ intents: { ...state.intents, [scope]: intent } })),
  clear: (scope) => set((state) => ({ intents: scope ? Object.fromEntries(Object.entries(state.intents).filter(([key]) => key !== scope)) : {} })),
}))
useAuthStore.subscribe((next, previous) => {
  if (!next.token || next.sessionVersion !== previous.sessionVersion || next.store?.id !== previous.store?.id || next.role !== 'ADMIN') useInventoryIntents.getState().clear()
})
