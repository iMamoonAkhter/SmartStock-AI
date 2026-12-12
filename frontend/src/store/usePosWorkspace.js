import { create } from 'zustand'
import { useAuthStore } from './useAuthStore'
import { fromScaled, scaled } from '../features/inventory/decimal'

// Independent tabs receive independent UUID intents. No cart, cash, JWT or
// operation payload is persisted in browser storage or broadcast to other tabs.
export const usePosWorkspace = create((set) => ({
  carts: {}, intents: {},
  add: (scope, product, quantity = '1.000') => set((state) => {
    if (state.intents[`${scope}:sale`]) return state
    const cart = state.carts[scope] || { items: [], cash: '' }
    const existing = cart.items.find((item) => item.id === product.id)
    const amount = existing ? scaled(existing.quantity, 3) : 0n
    const increment = scaled(quantity, 3)
    if (amount === null || increment === null || amount + increment > 99999999999999n) return state
    const items = existing ? cart.items.map((item) => item.id === product.id ? { ...item, ...product, quantity: fromScaled(amount + increment, 3) } : item) : [...cart.items, { ...product, quantity: fromScaled(increment, 3) }]
    if (items.length > 100) return state
    return { carts: { ...state.carts, [scope]: { ...cart, items } } }
  }),
  edit: (scope, productId, quantity) => set((state) => state.intents[`${scope}:sale`] ? state : ({ carts: { ...state.carts, [scope]: { ...(state.carts[scope] || { cash: '' }), items: (state.carts[scope]?.items || []).map((item) => item.id === productId ? { ...item, quantity } : item) } } })),
  remove: (scope, productId) => set((state) => state.intents[`${scope}:sale`] ? state : ({ carts: { ...state.carts, [scope]: { ...(state.carts[scope] || { cash: '' }), items: (state.carts[scope]?.items || []).filter((item) => item.id !== productId) } } })),
  cash: (scope, cash) => set((state) => state.intents[`${scope}:sale`] ? state : ({ carts: { ...state.carts, [scope]: { items: [], ...state.carts[scope], cash } } })),
  clearCart: (scope) => set((state) => ({ carts: Object.fromEntries(Object.entries(state.carts).filter(([key]) => key !== scope)) })),
  put: (scope, intent) => set((state) => ({ intents: { ...state.intents, [scope]: structuredClone(intent) } })),
  clearIntent: (scope) => set((state) => ({ intents: Object.fromEntries(Object.entries(state.intents).filter(([key]) => key !== scope)) })),
  clearAll: () => set({ carts: {}, intents: {} }),
}))
useAuthStore.subscribe((next, previous) => {
  if (!next.token || next.sessionVersion !== previous.sessionVersion || next.store?.id !== previous.store?.id || next.role !== previous.role) usePosWorkspace.getState().clearAll()
})
