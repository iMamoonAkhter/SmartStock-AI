import { describe, expect, it } from 'vitest'
import { cashierSchema } from './validation'

describe('cashier credential validation', () => {
  const values = { full_name: 'Store Cashier', email: 'cashier@example.test' }
  it.each(['Longpassword1 ', 'longpassword1!', 'LONGPASSWORD1!', 'Longpassword!!', 'Short1!', 'ValidPassword1!\n'])('rejects a password that fails the shared server policy', (password) => {
    expect(cashierSchema.safeParse({ ...values, password }).success).toBe(false)
  })
  it('accepts the documented password requirements', () => {
    expect(cashierSchema.safeParse({ ...values, password: 'Valid Password1!' }).success).toBe(true)
  })
})
