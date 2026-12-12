import { z } from 'zod'

export const importTypes = { products: { title: 'Product catalog', description: 'Create or update product records without changing physical stock.' }, suppliers: { title: 'Supplier contacts', description: 'Import supplier names and contact details for your current store.' }, sales: { title: 'Historical sales', description: 'Prepare real product-level sales for future analysis. Inventory stays unchanged.' } }
export const fieldLabels = { sku: 'SKU', barcode: 'Barcode', name: 'Name', category: 'Category', selling_price: 'Selling price', purchase_price: 'Purchase price', minimum_stock: 'Minimum stock', unit: 'Unit', supplier: 'Supplier reference', description: 'Description', phone: 'Phone', email: 'Email', address: 'Address', date: 'Sale date', invoice_number: 'Invoice number', line_number: 'Invoice line number', quantity: 'Quantity', unit_price: 'Unit price', discount: 'Line discount', on_promotion: 'Promotion indicator' }
export function formatImportDate(value) { return value ? new Date(value).toLocaleString(undefined, { dateStyle: 'medium', timeStyle: 'short' }) : 'No completed import yet' }
export function uploadSchema(limits) {
  return z.object({ file: z.custom((file) => file instanceof File && file.size > 0, 'Choose a nonempty CSV or XLSX file.').refine((file) => !file || /\.(csv|xlsx)$/i.test(file.name), 'Choose a CSV or XLSX file. Executables and other formats are not accepted.').refine((file) => !file || file.size <= limits.max_bytes, 'This file exceeds the configured upload size limit.'), source_system: z.string().trim().min(1, 'Enter a source system.').max(64, 'Use at most 64 characters.').regex(/^[A-Za-z0-9][A-Za-z0-9_.-]*$/, 'Use letters, numbers, dots, underscores or hyphens.') })
}
export function mappingSchema(importType, fields) {
  return z.object({ columns: z.record(z.string(), z.string()), existing_policy: z.enum(['skip', 'update', 'reject']), allow_partial: z.boolean(), approved_categories: z.array(z.string()), product_mappings: z.record(z.string(), z.string()), rejected_rows: z.array(z.string()), date_format: z.enum(['ISO', 'DMY']), template_name: z.string().trim().max(100, 'Use at most 100 characters.') }).superRefine((data, context) => {
    for (const field of fields.required) if (!data.columns[field]) context.addIssue({ code: 'custom', path: ['columns', field], message: 'Map this required field.' })
    if (importType === 'sales' && !data.columns.sku && !data.columns.barcode) context.addIssue({ code: 'custom', path: ['columns', 'sku'], message: 'Map at least SKU or barcode.' })
    const used = Object.values(data.columns).filter(Boolean)
    if (new Set(used).size !== used.length) context.addIssue({ code: 'custom', path: ['columns'], message: 'Each source column can map to only one expected field.' })
  })
}
export function mappingPayload(values, importType) {
  return { ...values, columns: Object.fromEntries(Object.entries(values.columns).filter(([, value]) => value)), allow_partial: importType === 'sales' ? false : values.allow_partial, product_mappings: Object.fromEntries(Object.entries(values.product_mappings).filter(([, value]) => value).map(([key, value]) => [key, Number(value)])), rejected_rows: values.rejected_rows.map(Number), template_name: values.template_name || null }
}
