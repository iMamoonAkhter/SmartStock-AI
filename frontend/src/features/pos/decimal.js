import { z } from 'zod'
import { fromScaled, lineCost, scaled } from '../inventory/decimal'
import { formatPKR } from '../catalog/format'

export const posQuantity = z.string().trim().regex(/^\d{1,11}(?:\.\d{1,3})?$/, 'Use a positive quantity with up to three decimal places.').refine((value) => (scaled(value, 3) ?? 0n) > 0n, 'Quantity must be greater than zero.').transform((value) => fromScaled(scaled(value, 3), 3))
export const posMoney = z.string().trim().regex(/^\d{1,10}(?:\.\d{1,2})?$/, 'Use a nonnegative cash amount with up to two decimal places and ten integer digits.').transform((value) => fromScaled(scaled(value, 2), 2))
export function scanText(value) { return typeof value === 'string' && value.length <= 100 && [...value].every((character) => character >= ' ' && character <= '~') ? value.trim() : null }
export function searchText(value) { return typeof value === 'string' && value.length <= 200 && [...value].every((character) => character.codePointAt(0) >= 32 && character.codePointAt(0) !== 127) ? value.trim() : null }
export function cartTotal(items) {
  let total = 0n
  for (const item of items) {
    if (!posQuantity.safeParse(item.quantity).success) return null
    const line = lineCost(item.quantity, item.selling_price)
    if (line === null) return null
    total += scaled(line, 2)
  }
  return total > 999999999999n ? null : fromScaled(total, 2)
}
export function cashChange(cash, total) {
  const parsed = posMoney.safeParse(cash)
  const due = scaled(total, 2)
  if (!parsed.success || due === null) return null
  const received = scaled(parsed.data, 2)
  return received < due ? null : fromScaled(received - due, 2)
}
export function signedMoney(value) { return typeof value === 'string' && value.startsWith('-') ? `-${formatPKR(value.slice(1))}` : formatPKR(value) }
export function returnRefund(item, requested) {
  const amount = posQuantity.safeParse(requested)
  if (!amount.success) return null
  const original = scaled(item.quantity, 3)
  const cumulative = scaled(item.returned_quantity, 3) + scaled(amount.data, 3)
  if (!original || cumulative > original) return null
  // Cumulative proportional cents conserve the original rounded line total.
  const numerator = scaled(item.line_total, 2) * cumulative
  const rounded = (2n * numerator + original) / (2n * original)
  return fromScaled(rounded - scaled(item.refunded_amount, 2), 2)
}
