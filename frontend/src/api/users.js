import { z } from 'zod'
import { apiClient } from './client'

const memberSchema = z.object({ id: z.number(), full_name: z.string(), email: z.string(), is_active: z.boolean(), role: z.enum(['ADMIN', 'CASHIER']), membership_is_active: z.boolean(), created_at: z.string(), last_login_at: z.string().nullable() })
const membersSchema = z.object({ items: z.array(memberSchema), total: z.number().int().nonnegative(), limit: z.number().int().positive(), offset: z.number().int().nonnegative() })

export async function fetchUsers({ signal, offset = 0 }) {
  const { data } = await apiClient.get('/api/admin/users', { requiresAuth: true, signal, params: { limit: 20, offset } })
  return membersSchema.parse(data)
}

export async function createCashier(values) {
  const { data } = await apiClient.post('/api/admin/users', values, { requiresAuth: true })
  return memberSchema.parse(data)
}
