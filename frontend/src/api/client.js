import axios from 'axios'
import { useAuthStore } from '../store/useAuthStore'

// Relative requests use Vite's proxy during local development.
export const apiClient = axios.create({
  baseURL: '/',
  timeout: 5000,
  headers: { Accept: 'application/json' },
})

// Install once at module initialization; never persist or log bearer tokens.
apiClient.interceptors.request.use((config) => {
  if (config.requiresAuth) {
    const { token, expiresAt, clearSession, sessionVersion } = useAuthStore.getState()
    if (!token || !expiresAt || expiresAt <= Date.now()) {
      if (token) clearSession('Your session has expired. Please sign in again.', token)
      return Promise.reject(new Error('SESSION_EXPIRED'))
    }
    config.headers.set('Authorization', `Bearer ${token}`)
    config._sessionToken = token
    config._sessionVersion = sessionVersion
  }
  return config
})

apiClient.interceptors.response.use((response) => response, (error) => {
  if (error.response?.status === 401 && error.config?.requiresAuth && error.config._sessionVersion === useAuthStore.getState().sessionVersion) {
    useAuthStore.getState().clearSession('Your session has expired. Please sign in again.', error.config._sessionToken)
  }
  return Promise.reject(error)
})
