import { z } from 'zod'
import { apiClient } from './client'

const count = z.number().int().nonnegative()
const id = z.number().int().positive()
const nullableDate = z.string().nullable()
const values = z.record(z.string(), z.unknown())
const columns = z.record(z.string(), z.string())
export const importSchema = z.object({ id, store_id: id, import_type: z.enum(['products', 'suppliers', 'sales']), original_filename: z.string(), file_checksum: z.string(), status: z.enum(['UPLOADED', 'VALIDATING', 'READY', 'IMPORTING', 'COMPLETED', 'FAILED', 'CANCELLED']), source_system: z.string(), total_rows: count, valid_rows: count, invalid_rows: count, duplicate_rows: count, unresolved_rows: count, create_rows: count, update_rows: count, skipped_rows: count, imported_rows: count, created_at: z.string(), confirmed_at: nullableDate, completed_at: nullableDate, error_summary: z.string().nullable(), revision: count, columns: z.array(z.string()), mapping: columns, existing_policy: z.enum(['skip', 'update', 'reject']), allow_partial: z.boolean(), approved_categories: z.array(z.string()), product_mappings: z.record(z.string(), id), rejected_rows: z.array(id), date_format: z.enum(['ISO', 'DMY']), duplicate_of: id.nullable(), partial: z.boolean(), warnings: z.array(z.string()).default([]) })
const issue = z.object({ field: z.string(), code: z.string(), message: z.string() })
const row = z.object({ row_number: id, original: values, normalized: values, status: z.enum(['valid', 'invalid', 'duplicate', 'unresolved', 'rejected']), action: z.enum(['create', 'update', 'skip', 'reject']), errors: z.array(issue), unresolved_category: z.string().nullable(), unresolved_product: z.string().nullable() })
const paginated = (item) => z.object({ items: z.array(item), page: id, page_size: id, total: count, total_pages: count })
const config = (signal) => ({ signal, requiresAuth: true, timeout: 120_000 })

export async function fetchImportLimits(signal) {
  const { data } = await apiClient.get('/api/imports/limits', config(signal))
  return z.object({ max_bytes: id, max_rows: id, max_columns: id, max_cell_characters: id, formats: z.array(z.string()), date_formats: z.array(z.string()), fields: z.record(z.string(), z.object({ required: z.array(z.string()), optional: z.array(z.string()) })) }).parse(data)
}
export async function uploadImport({ file, import_type, source_system }, signal) {
  const body = new FormData()
  body.append('file', file)
  body.append('import_type', import_type)
  body.append('source_system', source_system)
  const { data } = await apiClient.post('/api/imports/upload', body, config(signal))
  return importSchema.parse(data)
}
export async function fetchImports(params, signal) {
  const { data } = await apiClient.get('/api/imports', { ...config(signal), params })
  return paginated(importSchema).parse(data)
}
export async function fetchImport(importId, signal) {
  const { data } = await apiClient.get(`/api/imports/${importId}`, config(signal))
  return importSchema.parse(data)
}
export async function fetchImportPreview(importId, params, signal) {
  const { data } = await apiClient.get(`/api/imports/${importId}/preview`, { ...config(signal), params })
  return paginated(row).extend({ import: importSchema }).parse(data)
}
export async function fetchImportErrors(importId, params, signal) {
  const { data } = await apiClient.get(`/api/imports/${importId}/errors`, { ...config(signal), params })
  return paginated(issue.extend({ row_number: id })).parse(data)
}
export async function fetchMappingTemplates(importType, signal) {
  const { data } = await apiClient.get('/api/imports/mapping-templates', { ...config(signal), params: { import_type: importType, page_size: 100 } })
  return paginated(z.object({ id, name: z.string(), import_type: z.string(), columns, date_format: z.string() })).parse(data)
}
export async function writeImport(action, importId, payload, signal) {
  const { data } = await apiClient.post(`/api/imports/${importId}/${action}`, payload, config(signal))
  return importSchema.parse(data)
}
export async function fetchImportTemplate(importType, signal) {
  const { data } = await apiClient.get(`/api/imports/templates/${importType}`, { ...config(signal), responseType: 'blob' })
  return data
}
export async function fetchImportSummary(signal) {
  const { data } = await apiClient.get('/api/imports/summary', config(signal))
  return z.object({ total_completed_imports: count, last_import_at: nullableDate, historical_sales_records: count, failed_imports: count }).parse(data)
}
export async function fetchHistoricalSummary(signal) {
  const decimal = z.string().regex(/^\d+(?:\.\d+)?$/)
  const { data } = await apiClient.get('/api/historical-sales/summary', config(signal))
  return z.object({ records: count, units_sold: decimal, total_sales: decimal, daily: z.array(z.object({ date: z.string(), units_sold: decimal, total_sales: decimal, records: count })) }).parse(data)
}
export function importErrorMessage(error) {
  const status = error.response?.status
  if (status === 401 || error.message === 'SESSION_EXPIRED') return 'Your session has expired. Please sign in again.'
  if (status === 403) return 'Access denied. Data imports require an administrator in the current store.'
  if (status === 404) return 'This import is unavailable in your store.'
  if (status === 409) return 'The saved preview changed or conflicts with current records. Refresh and review this import before confirming again.'
  if (status === 413) return 'The upload exceeds the configured file size or row limit. Split the file into smaller imports.'
  if (status === 415) return 'Unsupported file content. Use a UTF-8 comma-delimited CSV or a plain XLSX workbook.'
  if (status === 422 || status === 400) return 'The file or mapping was rejected. Check required columns, UTF-8 CSV formatting, and the upload limits. Stock and store identity columns are not accepted.'
  if (error instanceof z.ZodError) return 'The service returned an unexpected response. Refresh this import to check its saved status before retrying.'
  if (status >= 500) return 'The service could not confirm the result. Refresh this import or retry the same request safely.'
  return 'The request could not be confirmed. Check your connection and retry the same request.'
}
