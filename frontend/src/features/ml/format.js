export function mlNumber(value, digits = 3) { return value === null || value === undefined ? 'Undefined' : Number(value).toLocaleString(undefined, { maximumFractionDigits: digits }) }
export function mlDate(value) { if (!value) return 'Not recorded'; const parsed = new Date(value); return Number.isNaN(parsed.valueOf()) ? value : parsed.toLocaleString() }
