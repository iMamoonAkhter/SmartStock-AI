import { scaled } from '../inventory/decimal'

export function assessmentInputs(values) {
  const errors = {}
  const integer = (name, minimum) => {
    const value = values[name].trim()
    if (!value) return null
    if (!/^\d+$/.test(value) || !Number.isSafeInteger(Number(value)) || Number(value) < minimum || Number(value) > 7) { errors[name] = `Use a whole number from ${minimum} to 7, or leave unknown.`; return null }
    return Number(value)
  }
  const decimal = (name, positive) => {
    const value = values[name].trim()
    if (!value) return null
    const exact = scaled(value, 3)
    if (exact === null || exact > 99999999999999n || (positive && exact === 0n)) { errors[name] = positive ? 'Use a positive unit increment with up to three decimals, or leave unknown.' : 'Use a nonnegative quantity with up to three decimals, or leave unknown.'; return null }
    return value
  }
  const lead = integer('lead_time_days', 0)
  const review = integer('review_period_days', 1)
  const safety = decimal('safety_stock', false)
  const step = decimal('unit_step', true)
  if (lead !== null && review !== null && lead + review > 7) errors.review_period_days = 'Lead time plus review period must fit the validated seven-day forecast.'
  return { errors, payload: { lead_time_days: lead, review_period_days: review, safety_stock: safety, unit_step: step, full_day_planning_acknowledged: Boolean(values.full_day_planning_acknowledged) } }
}
