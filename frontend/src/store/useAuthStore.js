import { create } from 'zustand'

// Deliberately memory only: a full browser reload requires signing in again.
export const useAuthStore = create((set, get) => ({
  token: null,
  user: null,
  store: null,
  role: null,
  expiresAt: null,
  sessionVersion: 0,
  notice: null,
  setSession: (session) => set({
    token: session.access_token,
    user: session.user,
    store: session.store,
    role: session.role,
    expiresAt: Date.parse(session.expires_at),
    sessionVersion: get().sessionVersion + 1,
    notice: null,
  }),
  updateIdentity: (token, identity) => {
    if (get().token === token) set(identity)
  },
  clearSession: (notice = null, expectedToken = get().token) => {
    // A delayed failure from an old request must never log out a newer session.
    if (get().token !== expectedToken) return
    set({ token: null, user: null, store: null, role: null, expiresAt: null, notice })
  },
}))
