import { create } from 'zustand'

export const usePreferences = create((set) => ({
  autoRefresh: true,
  toggleAutoRefresh: () => set((state) => ({ autoRefresh: !state.autoRefresh })),
}))
