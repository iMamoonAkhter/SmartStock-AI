import { describe, expect, it } from 'vitest'
import { catalogErrorMessage } from '../../api/catalog'
import { formatPKR } from './format'
import { categorySchema, productSchema, supplierSchema } from './validation'

const product = { name: 'Milk', sku: 'milk', barcode: '0001', category_id: '1', description: '', purchase_price: '250', selling_price: '280.01', minimum_stock: '10', unit: 'pcs', is_active: true }
describe('exact decimal catalog validation', () => {
  it.each(['-1', '1.234', '1e2', 'NaN', 'Infinity', '1,000', '10000000000.00', '.2', '1.', ''])('rejects invalid money %j', (value) => {
    expect(productSchema.safeParse({ ...product, purchase_price: value }).success).toBe(false)
  })
  it('normalizes money and minimum stock as exact strings and preserves barcode zeros', () => {
    expect(productSchema.parse({ ...product, purchase_price: '9999999999.99', minimum_stock: '99999999999.999' })).toMatchObject({ purchase_price: '9999999999.99', selling_price: '280.01', minimum_stock: '99999999999.999', barcode: '0001', category_id: 1, sku: 'MILK', description: null })
    expect(productSchema.parse({ ...product, purchase_price: '000250.1', minimum_stock: '0.1' })).toMatchObject({ purchase_price: '250.10', minimum_stock: '0.100' })
  })
  it.each(['-1', '1.0001', '100000000000', '1e3'])('rejects invalid minimum stock %j', (value) => {
    expect(productSchema.safeParse({ ...product, minimum_stock: value }).success).toBe(false)
  })
  it('formats the largest valid PKR value without floating point arithmetic', () => {
    expect(formatPKR('9999999999.99')).toMatch(/9,999,999,999\.99/)
    expect(formatPKR('0.01')).toMatch(/0\.01/)
    expect(formatPKR('invalid')).toBe('—')
  })
  it('trims required names and clears blank optional contact fields', () => {
    expect(categorySchema.parse({ name: ' Dairy ', description: '  ', is_active: true })).toEqual({ name: 'Dairy', description: null, is_active: true })
    expect(supplierSchema.parse({ name: ' Fresh ', phone: '', email: ' ', address: '', is_active: false })).toEqual({ name: 'Fresh', phone: null, email: null, address: null, is_active: false })
  })
  it.each(['+92 300 1234567', '0300-1234567', '+1 (415) 555-0123', '+44 20 1234 5678'])('accepts Pakistan and international phone %s', (phone) => {
    expect(supplierSchema.safeParse({ name: 'Supplier', phone, email: '', address: '', is_active: true }).success).toBe(true)
  })
  it('does not render raw server exceptions for constraint failures', () => {
    expect(catalogErrorMessage({ response: { status: 409, data: { detail: 'mysql://private-password traceback products_sku' } } })).toBe('This SKU is already used in your store. Choose a different SKU.')
    expect(catalogErrorMessage({ response: { status: 500, data: { detail: 'password traceback' } } })).not.toMatch(/password|traceback/)
  })
})
