import { describe, expect, it } from 'vitest'
import { assessmentInputs } from './validation'

const values = { lead_time_days: '', review_period_days: '', safety_stock: '', unit_step: '', full_day_planning_acknowledged: false }
describe('explicit coverage assumptions', () => {
  it('keeps every absent assumption unknown without inventing stock or a unit step', () => {
    expect(assessmentInputs(values)).toEqual({ errors: {}, payload: { lead_time_days: null, review_period_days: null, safety_stock: null, unit_step: null, full_day_planning_acknowledged: false } })
  })
  it('preserves exact fractional kilogram increments and an explicitly zero safety quantity', () => {
    expect(assessmentInputs({ ...values, lead_time_days: '0', review_period_days: '7', safety_stock: '0.000', unit_step: '0.125', full_day_planning_acknowledged: true })).toEqual({ errors: {}, payload: { lead_time_days: 0, review_period_days: 7, safety_stock: '0.000', unit_step: '0.125', full_day_planning_acknowledged: true } })
  })
  it.each([['lead_time_days', '-1'], ['lead_time_days', '0.5'], ['review_period_days', '0'], ['review_period_days', '8'], ['review_period_days', 'NaN'], ['safety_stock', '-0.001'], ['safety_stock', '0.0001'], ['safety_stock', '1e2'], ['unit_step', '0'], ['unit_step', 'Infinity'], ['unit_step', '0.0001']])('rejects invalid %s value %s', (name, value) => {
    expect(assessmentInputs({ ...values, [name]: value }).errors[name]).toBeTruthy()
  })
  it('refuses lead plus review extending beyond the evaluated seven days', () => {
    expect(assessmentInputs({ ...values, lead_time_days: '4', review_period_days: '4' }).errors.review_period_days).toMatch(/seven-day/)
  })
})
