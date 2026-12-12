import { describe, expect, it } from 'vitest'
import { cartTotal, cashChange, posMoney, posQuantity, returnRefund, scanText, searchText, signedMoney } from './decimal'

describe('exact POS decimal and scan boundaries', () => {
  it('sums rounded fractional line cents without binary floating point', () => {
    expect(cartTotal([{ quantity: '0.125', selling_price: '0.12' }, { quantity: '3.000', selling_price: '0.10' }])).toBe('0.32')
    expect(cashChange('1.00', '0.32')).toBe('0.68')
  })
  it('retains maximum exact cents and rejects receipt overflow', () => {
    expect(cartTotal([{ quantity: '1.000', selling_price: '9999999999.99' }])).toBe('9999999999.99')
    expect(cartTotal([{ quantity: '2.000', selling_price: '9999999999.99' }])).toBeNull()
    expect(cashChange('9999999999.99', '9999999999.98')).toBe('0.01')
  })
  it.each(['0', '-1', '0.0001', 'NaN', 'Infinity', '1e3', 1.25, '', '100000000000'])('rejects invalid sale quantity %s', (value) => expect(posQuantity.safeParse(value).success).toBe(false))
  it.each(['-1', '0.001', '1e2', 'Infinity', 'NaN', '10000000000.00', 2.25, ''])('rejects invalid cash %s', (value) => expect(posMoney.safeParse(value).success).toBe(false))
  it('normalizes exact strings and blocks insufficient tender', () => {
    expect(posQuantity.parse(' 0001.25 ')).toBe('1.250')
    expect(posMoney.parse('0002.5')).toBe('2.50')
    expect(cashChange('1.99', '2.00')).toBeNull()
    expect(cartTotal([{ quantity: '0', selling_price: '2.00' }])).toBeNull()
  })
  it('treats scans as bounded printable text preserving leading zeros', () => {
    expect(scanText(' 001234567890 ')).toBe('001234567890')
    expect(scanText('')).toBe('')
    expect(scanText('A'.repeat(101))).toBeNull()
    expect(scanText('bad\nscan')).toBeNull()
    expect(scanText('bad\u0000scan')).toBeNull()
  })
  it('conserves rounded original cents across successive fractional refunds', () => {
    const original = { quantity: '3.000', returned_quantity: '0.000', line_total: '0.10', refunded_amount: '0.00' }
    expect(returnRefund(original, '1.000')).toBe('0.03')
    expect(returnRefund({ ...original, returned_quantity: '1.000', refunded_amount: '0.03' }, '1.000')).toBe('0.04')
    expect(returnRefund({ ...original, returned_quantity: '2.000', refunded_amount: '0.07' }, '1.000')).toBe('0.03')
    expect(returnRefund(original, '3.001')).toBeNull()
  })
  it('formats negative event-day net cash without converting cents to Number', () => expect(signedMoney('-9007199254.33')).toContain('-'))
  it('allows Unicode names in manual search while rejecting control characters', () => {
    expect(searchText('چاول')).toBe('چاول')
    expect(searchText('Café beans')).toBe('Café beans')
    expect(searchText('bad\nname')).toBeNull()
    expect(searchText('A'.repeat(201))).toBeNull()
  })
})
