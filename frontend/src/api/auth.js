import { z } from 'zod'
import { apiClient } from './client'

const userSchema = z.object({ id: z.number(), full_name: z.string(), email: z.string(), is_active: z.boolean() })
const storeSchema = z.object({ id: z.number(), code: z.string(), name: z.string(), address: z.string().nullable(), phone: z.string().nullable(), timezone: z.string(), is_active: z.boolean() })
const identitySchema = z.object({ user: userSchema, store: storeSchema, role: z.enum(['ADMIN', 'CASHIER']) })
const sessionSchema = identitySchema.extend({ access_token: z.string().min(1), token_type: z.literal('bearer'), expires_in: z.number().positive(), expires_at: z.string().refine((value) => Number.isFinite(Date.parse(value)) && Date.parse(value) > Date.now()) })

export async function login(credentials, signal) {
  const { data } = await apiClient.post('/api/auth/login', credentials, { signal })
  return sessionSchema.parse(data)
}

export async function fetchIdentity(signal) {
  const { data } = await apiClient.get('/api/auth/me', { requiresAuth: true, signal })
  return identitySchema.parse(data)
}

export function authErrorMessage(error, action = 'request') {
  const status = error.response?.status
  if (status === 401) return action === 'login' ? 'Unable to sign in. Check your email, password, and store code.' : 'Your session has expired. Please sign in again.'
  if (status === 403) return 'Access denied. Your account does not have permission to perform this action.'
  if (status === 409) return 'This account could not be created. Check the email address or contact your administrator.'
  if (status === 422) return 'Please check the form fields and try again.'
  if (status === 429) return 'Too many attempts. Please wait a moment and try again.'
  if (error.message === 'SESSION_EXPIRED') return 'Your session has expired. Please sign in again.'
  if (status >= 500) return 'The service is temporarily unavailable. Please try again shortly.'
  if (error.code === 'ECONNABORTED' || error.code === 'ETIMEDOUT') return 'The request timed out. Please try again.'
  if (error instanceof z.ZodError) return 'The service returned an unexpected response. Please try again.'
  return 'Unable to reach the service. Check your connection and try again.'
}
