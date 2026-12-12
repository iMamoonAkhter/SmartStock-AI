import { useState } from 'react'
import { quantity, scaled } from '../inventory/decimal'
import { posQuantity, returnRefund } from './decimal'
import { PosIntentReview } from './PosShared'
import usePosWrite from './usePosWrite'

export default function PosReturnForm({ sale }) {
  const [selected, setSelected] = useState(String(sale.items[0]?.id || ''))
  const [amount, setAmount] = useState('')
  const [condition, setCondition] = useState('DAMAGED')
  const [restock, setRestock] = useState(false)
  const [reason, setReason] = useState('')
  const [error, setError] = useState(null)
  const [saved, setSaved] = useState(null)
  const write = usePosWrite('return', sale.store_id, sale.id, (result) => { setSaved(result); setAmount(''); setReason(''); setRestock(false) })
  const item = sale.items.find((line) => String(line.id) === selected)
  function review(event) {
    event.preventDefault()
    const parsed = posQuantity.safeParse(amount)
    if (!item || !parsed.success || scaled(parsed.data, 3) > scaled(item.returnable_quantity, 3)) { setError('Enter a positive quantity no greater than the receipt’s remaining returnable units.'); return }
    if (reason.trim().length < 8 || reason.trim().length > 500 || /[\r\n]/.test(reason)) { setError('Give a single-line return reason with 8–500 characters.'); return }
    if (restock && condition !== 'SELLABLE') { setError('Only an explicitly SELLABLE condition can be returned to eligible original batches.'); return }
    setError(null); setSaved(null)
    write.review({ reason: reason.trim(), items: [{ sale_item_id: item.id, quantity: parsed.data, restock, condition }] }, { sale_id: sale.id, receipt_number: sale.receipt_number, product_name: item.product_name, unit: item.unit, refund_preview: returnRefund(item, parsed.data) })
  }
  const frozen = Boolean(write.intent)
  return <section className="pos-no-print mt-6 rounded-2xl border border-stone-200 bg-white p-6"><h2 className="text-base font-semibold text-stone-800">Audited return / cash refund</h2><p className="mt-3 text-xs leading-6 text-stone-500">Administrator only. Return one original line per operation. Cumulative quantity and refund value are checked under transaction locks. Financial refunds do not automatically put goods back into stock.</p>{saved && <p role="status" className="mt-4 text-sm text-emerald-800">Cash return #{saved.id} recorded. Review the refreshed receipt and handle the cash refund.</p>}<form onSubmit={review} noValidate><fieldset className="mt-5 grid gap-5 sm:grid-cols-2" disabled={frozen}><div><label htmlFor="return-item" className="filter-label">Original receipt item</label><select id="return-item" className="form-input" value={selected} onChange={(event) => setSelected(event.target.value)}>{sale.items.map((line) => <option key={line.id} value={line.id}>{line.sku} / {line.product_name} / {quantity(line.returnable_quantity)} {line.unit} remaining</option>)}</select></div><div><label htmlFor="return-quantity" className="filter-label">Quantity to return</label><input id="return-quantity" className="form-input" inputMode="decimal" value={amount} onChange={(event) => setAmount(event.target.value)} /></div><div><label htmlFor="return-condition" className="filter-label">Physical condition</label><select id="return-condition" className="form-input" value={condition} onChange={(event) => { setCondition(event.target.value); setRestock(false) }}>{[['DAMAGED', 'Damaged / no sellable restock'], ['EXPIRED', 'Expired / no sellable restock'], ['OTHER', 'Other / no sellable restock'], ['SELLABLE', 'Inspected and sellable']].map(([value, label]) => <option key={value} value={value}>{label}</option>)}</select></div><label className="flex items-start gap-3 self-end py-3 text-xs leading-6"><input type="checkbox" className="mt-1.5" checked={restock} disabled={condition !== 'SELLABLE'} onChange={(event) => setRestock(event.target.checked)} />Explicitly restock into the original eligible unexpired batches.</label><div className="sm:col-span-2"><label htmlFor="return-reason" className="filter-label">Return / no-restock reason (8–500 characters)</label><input id="return-reason" className="form-input" maxLength={500} value={reason} onChange={(event) => setReason(event.target.value)} /></div></fieldset>{error && <p role="alert" className="mt-4 text-xs text-red-700">{error}</p>}<button type="submit" className="primary-button mt-5" disabled={frozen || !item || scaled(item.returnable_quantity, 3) === 0n}>Review cash return</button></form><PosIntentReview key={write.intent?.payload.idempotency_key || 'none'} write={write} returned /></section>
}
