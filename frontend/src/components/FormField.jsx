import { useState } from 'react'
import { Eye, EyeOff } from 'lucide-react'

export function FormField({ label, id, error, hint, registration, ...props }) {
  return <div><label htmlFor={id} className="mb-2 block text-sm font-medium text-stone-700">{label}</label><input id={id} {...registration} {...props} aria-invalid={!!error} aria-describedby={error ? `${id}-error` : hint ? `${id}-hint` : undefined} className="form-input" />{hint && <p id={`${id}-hint`} className="mt-2 text-xs leading-5 text-stone-500">{hint}</p>}{error && <p role="alert" id={`${id}-error`} className="mt-2 text-xs text-red-700">{error.message}</p>}</div>
}

export function PasswordField({ label = 'Password', id = 'password', error, hint, registration, autoComplete = 'current-password', disabled = false }) {
  const [visible, setVisible] = useState(false)
  return <div><label htmlFor={id} className="mb-2 block text-sm font-medium text-stone-700">{label}</label><div className="relative"><input id={id} {...registration} type={visible ? 'text' : 'password'} autoComplete={autoComplete} disabled={disabled} aria-invalid={!!error} aria-describedby={error ? `${id}-error` : hint ? `${id}-hint` : undefined} className="form-input pr-12" /><button type="button" aria-label={visible ? 'Hide password' : 'Show password'} aria-pressed={visible} onClick={() => setVisible((value) => !value)} className="absolute inset-y-0 right-0 flex w-12 items-center justify-center rounded-r-lg text-stone-400 hover:text-emerald-800">{visible ? <EyeOff size={18} aria-hidden="true" /> : <Eye size={18} aria-hidden="true" />}</button></div>{hint && <p id={`${id}-hint`} className="mt-2 text-xs leading-5 text-stone-500">{hint}</p>}{error && <p role="alert" id={`${id}-error`} className="mt-2 text-xs text-red-700">{error.message}</p>}</div>
}
