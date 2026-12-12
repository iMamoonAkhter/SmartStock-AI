import { describe, expect, it } from 'vitest'
import { mappingPayload, mappingSchema, uploadSchema } from './validation'

const limits = { max_bytes: 1024 }
const file = (name, content = 'name\nExample') => new File([content], name)
const base = { columns: { name: 'Product Name', sku: 'Code', category: 'Department', selling_price: 'Price' }, existing_policy: 'skip', allow_partial: false, approved_categories: [], product_mappings: {}, rejected_rows: [], date_format: 'ISO', template_name: '' }
describe('import input validation', () => {
  it.each(['products.csv', 'SUPPLIERS.CSV', 'sales.xlsx'])('accepts nonempty supported file %s', (name) => { expect(uploadSchema(limits).safeParse({ file: file(name), source_system: 'store.pos-1' }).success).toBe(true) })
  it.each(['sales.exe', 'sales.xlsm', 'sales.csv.exe', 'sales.xls'])('rejects unsupported filename %s', (name) => { expect(uploadSchema(limits).safeParse({ file: file(name), source_system: 'store_export' }).success).toBe(false) })
  it('rejects missing, empty and oversized uploads', () => {
    for (const selected of [undefined, file('empty.csv', ''), file('large.csv', 'x'.repeat(1025))]) expect(uploadSchema(limits).safeParse({ file: selected, source_system: 'store_export' }).success).toBe(false)
  })
  it('validates a stable source identifier', () => {
    expect(uploadSchema(limits).safeParse({ file: file('data.csv'), source_system: 'my export/path' }).success).toBe(false)
    expect(uploadSchema(limits).safeParse({ file: file('data.csv'), source_system: 's'.repeat(64) }).success).toBe(true)
    expect(uploadSchema(limits).safeParse({ file: file('data.csv'), source_system: 's'.repeat(65) }).success).toBe(false)
  })
  it('requires every required mapping without guessing source aliases', () => {
    const schema = mappingSchema('products', { required: ['sku', 'name', 'category', 'selling_price'] })
    expect(schema.safeParse(base).success).toBe(true)
    expect(schema.safeParse({ ...base, columns: { ...base.columns, category: '' } }).success).toBe(false)
  })
  it('requires an explicit sales identifier and rejects a reused source header', () => {
    const schema = mappingSchema('sales', { required: ['date', 'quantity', 'unit_price'] })
    const sale = { ...base, columns: { date: 'Date', quantity: 'Qty', unit_price: 'Price' } }
    expect(schema.safeParse(sale).success).toBe(false)
    expect(schema.safeParse({ ...sale, columns: { ...sale.columns, sku: 'Code' } }).success).toBe(true)
    expect(schema.safeParse({ ...sale, columns: { ...sale.columns, sku: 'Date' } }).success).toBe(false)
  })
  it('serializes only selected mappings and explicit current-store product IDs', () => {
    expect(mappingPayload({ ...base, columns: { sku: 'Code', barcode: '' }, template_name: '', allow_partial: true, product_mappings: { 2: '31', 3: '' }, rejected_rows: ['4'] }, 'sales')).toEqual({ ...base, columns: { sku: 'Code' }, template_name: null, allow_partial: false, product_mappings: { 2: 31 }, rejected_rows: [4] })
  })
})
