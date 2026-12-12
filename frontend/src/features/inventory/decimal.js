// Scale decimal strings with BigInt: money never passes through Number/parseFloat.
export function scaled(value, places) {
  if (typeof value !== 'string' || !new RegExp(`^\\d+(?:\\.\\d{1,${places}})?$`).test(value.trim())) return null
  const [whole, fraction = ''] = value.trim().split('.')
  return BigInt(whole) * 10n ** BigInt(places) + BigInt(fraction.padEnd(places, '0'))
}
export function fromScaled(value, places) {
  const scale = 10n ** BigInt(places)
  return `${value / scale}.${(value % scale).toString().padStart(places, '0')}`
}
export function lineCost(quantity, cost) {
  const units = scaled(quantity, 3)
  const cents = scaled(cost, 2)
  if (units === null || cents === null) return null
  // ROUND_HALF_UP per receipt line, matching the authoritative Decimal service.
  return fromScaled((units * cents + 500n) / 1000n, 2)
}
export function receiptCost(items) {
  let cents = 0n
  for (const item of items) {
    const line = lineCost(item.quantity_received, item.purchase_cost)
    if (line === null) return null
    cents += scaled(line, 2)
  }
  return fromScaled(cents, 2)
}
export function quantity(value) {
  if (typeof value !== 'string' || !/^-?\d+(?:\.\d+)?$/.test(value)) return 'Unavailable'
  return value.replace(/(\.\d*?[1-9])0+$|\.0+$/, '$1')
}
