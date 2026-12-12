import { useEffect, useId, useRef } from 'react'
import { X } from 'lucide-react'

export default function Modal({ title, children, onClose, busy = false, wide = false }) {
  const ref = useRef(null)
  const close = useRef(onClose)
  const pending = useRef(busy)
  const titleId = useId()
  useEffect(() => { close.current = onClose; pending.current = busy }, [onClose, busy])
  useEffect(() => {
    const previous = document.activeElement
    const overflow = document.body.style.overflow
    document.body.style.overflow = 'hidden'
    const dialog = ref.current
    dialog.focus()
    function keydown(event) {
      if (event.key === 'Escape' && !pending.current) { event.preventDefault(); close.current() }
      if (event.key !== 'Tab') return
      const nodes = [...dialog.querySelectorAll('button:not(:disabled), input:not(:disabled), select:not(:disabled), textarea:not(:disabled), a[href], [tabindex="0"]')]
      if (!nodes.length) { event.preventDefault(); dialog.focus(); return }
      const first = nodes[0]
      const last = nodes[nodes.length - 1]
      if (event.shiftKey && (document.activeElement === first || document.activeElement === dialog)) { event.preventDefault(); last.focus() }
      else if (!event.shiftKey && (document.activeElement === last || document.activeElement === dialog)) { event.preventDefault(); first.focus() }
    }
    document.addEventListener('keydown', keydown)
    return () => { document.body.style.overflow = overflow; document.removeEventListener('keydown', keydown); if (previous?.isConnected) previous.focus() }
  }, [])
  return <div className="fixed inset-0 z-50 flex items-center justify-center overflow-y-auto bg-stone-950/40 p-3 sm:p-6" onMouseDown={(event) => { if (event.target === event.currentTarget && !busy) onClose() }}>
    <section ref={ref} tabIndex={-1} role="dialog" aria-modal="true" aria-labelledby={titleId} className={`my-auto max-h-[90dvh] w-full overflow-y-auto rounded-2xl bg-white shadow-xl outline-none ${wide ? 'max-w-3xl' : 'max-w-xl'}`}>
      <div className="flex items-center justify-between gap-5 border-b border-stone-100 px-6 py-5"><h2 id={titleId} className="text-lg font-semibold tracking-tight text-stone-900">{title}</h2><button type="button" aria-label="Close dialog" disabled={busy} onClick={onClose} className="rounded-lg p-2 text-stone-400 hover:bg-stone-100"><X size={19} aria-hidden="true" /></button></div><div className="p-6">{children}</div>
    </section>
  </div>
}
