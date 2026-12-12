import { describe, expect, it } from 'vitest'
import { adjustmentSchema, receivingSchema } from './validation'
import { lineCost, quantity, receiptCost } from './decimal'
import { inventoryErrorMessage, isDefinitiveInventoryRejection } from '../../api/inventory'

const line = { product_id: '31', quantity_received: '2.5', purchase_cost: '255.25', batch_number: ' MILK-A ', expiry_date: '2026-11-20' }
const receipt = { supplier_id: '21', supplier_invoice_number: ' INV-1 ', items: [line] }
const adjustment = { product_id: '31', movement_type: 'DAMAGE', quantity: '5', reason: ' Broken packaging ', batch_id: '41', batch_number: '', expiry_date: '', reference_note: '', correction_of_movement_id: '' }

describe('inventory decimal arithmetic', () => {
  it('calculates per-line half-up cost and sums rounded cents without floating point', () => {
    expect(lineCost('0.005', '1.00')).toBe('0.01')
    expect(lineCost('0.004', '1.00')).toBe('0.00')
    expect(receiptCost([{ quantity_received: '0.005', purchase_cost: '1.00' }, { quantity_received: '0.005', purchase_cost: '1.00' }])).toBe('0.02')
    expect(lineCost('99999999999.999', '9999999999.99')).toBe('999999999998990000000.00')
    expect(lineCost('0.1', '0.10')).toBe('0.01')
  })
  it('does not fabricate a cost for incomplete or invalid fields', () => {
    expect(lineCost('', '10')).toBeNull()
    expect(receiptCost([{ quantity_received: '5', purchase_cost: '' }])).toBeNull()
    expect(lineCost('1e3', '20')).toBeNull()
    expect(lineCost('1', '-5')).toBeNull()
    expect(quantity('12.340')).toBe('12.34')
    expect(quantity('-5.000')).toBe('-5')
    expect(quantity(undefined)).toBe('Unavailable')
  })
})
describe('receiving validation', () => {
  it('normalizes exact decimal strings and references without adding store IDs', () => {
    expect(receivingSchema.parse(receipt)).toEqual({ supplier_id: 21, supplier_invoice_number: 'INV-1', items: [{ product_id: 31, quantity_received: '2.500', purchase_cost: '255.25', batch_number: 'MILK-A', expiry_date: '2026-11-20' }] })
  })
  it.each(['0', '-1', '1.0001', '1e3', 'Infinity', '100000000000', ''])('rejects quantity %s', (value) => {
    expect(receivingSchema.safeParse({ ...receipt, items: [{ ...line, quantity_received: value }] }).success).toBe(false)
  })
  it.each(['-1', '1.001', '10000000000', 'NaN', ''])('rejects purchase cost %s', (value) => {
    expect(receivingSchema.safeParse({ ...receipt, items: [{ ...line, purchase_cost: value }] }).success).toBe(false)
  })
  it('requires supplier/product, validates calendar dates, and supports no-expiry products', () => {
    expect(receivingSchema.safeParse({ ...receipt, supplier_id: '' }).success).toBe(false)
    expect(receivingSchema.safeParse({ ...receipt, items: [{ ...line, product_id: '' }] }).success).toBe(false)
    expect(receivingSchema.safeParse({ ...receipt, items: [{ ...line, expiry_date: '2026-02-30' }] }).success).toBe(false)
    expect(receivingSchema.safeParse({ ...receipt, items: [{ ...line, expiry_date: '0000-01-01' }] }).success).toBe(false)
    expect(receivingSchema.parse({ ...receipt, items: [{ ...line, expiry_date: '', batch_number: '' }] }).items[0]).toMatchObject({ expiry_date: null, batch_number: null })
  })
  it('allows the same product in different batches but rejects duplicate product/batch/expiry lines', () => {
    expect(receivingSchema.safeParse({ ...receipt, items: [line, { ...line }] }).success).toBe(false)
    expect(receivingSchema.safeParse({ ...receipt, items: [line, { ...line, batch_number: 'MILK-B' }] }).success).toBe(true)
    expect(receivingSchema.safeParse({ ...receipt, items: [] }).success).toBe(false)
  })
})
describe('adjustment validation and safe errors', () => {
  it('turns a positive entered quantity into a signed batch deduction', () => {
    expect(adjustmentSchema.parse(adjustment)).toEqual({ product_id: 31, movement_type: 'DAMAGE', quantity_change: '-5.000', reason: 'Broken packaging', batch_id: 41, batch_number: null, expiry_date: null, reference_note: null, correction_of_movement_id: null })
  })
  it('creates a positive adjustment batch without a supplier or receipt cost', () => {
    const result = adjustmentSchema.parse({ ...adjustment, movement_type: 'ADJUSTMENT_IN', batch_number: ' FOUND-1 ', expiry_date: '2026-12-01', correction_of_movement_id: '51' })
    expect(result).toMatchObject({ quantity_change: '5.000', batch_id: null, batch_number: 'FOUND-1', expiry_date: '2026-12-01', correction_of_movement_id: 51 })
    expect(result).not.toHaveProperty('purchase_cost')
    expect(result).not.toHaveProperty('supplier_id')
  })
  it('requires a nonzero quantity and a single-line reason, allowing multiline reference notes', () => {
    expect(adjustmentSchema.safeParse({ ...adjustment, quantity: '0' }).success).toBe(false)
    expect(adjustmentSchema.safeParse({ ...adjustment, reason: 'xx' }).success).toBe(false)
    expect(adjustmentSchema.safeParse({ ...adjustment, reason: 'Damage\nsecond line' }).success).toBe(false)
    expect(adjustmentSchema.parse({ ...adjustment, reference_note: 'Count sheet\nRow 3' }).reference_note).toBe('Count sheet\nRow 3')
  })
  it('distinguishes a definitive insufficient-stock rejection from an ambiguous key conflict', () => {
    const insufficient = { response: { status: 409, data: { detail: 'Insufficient eligible physical stock for this operation.' } } }
    expect(isDefinitiveInventoryRejection(insufficient)).toBe(true)
    expect(inventoryErrorMessage(insufficient)).toContain('No stock was changed')
    expect(isDefinitiveInventoryRejection({ response: { status: 409, data: { detail: 'different request' } } })).toBe(false)
    expect(isDefinitiveInventoryRejection({ response: { status: 503 } })).toBe(false)
    expect(isDefinitiveInventoryRejection({ response: { status: 408 } })).toBe(false)
    expect(isDefinitiveInventoryRejection({ response: { status: 422 } })).toBe(true)
    expect(inventoryErrorMessage({ response: { status: 500, data: { detail: 'private database password' } } })).not.toContain('password')
  })
})
