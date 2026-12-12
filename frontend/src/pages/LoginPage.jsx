import { useEffect, useRef, useState } from 'react'
import axios from 'axios'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { ArrowRight, Box, Leaf, LoaderCircle, ShieldCheck, Store } from 'lucide-react'
import { Link, Navigate, useLocation, useNavigate } from 'react-router-dom'
import { authErrorMessage, login } from '../api/auth'
import { FormField, PasswordField } from '../components/FormField'
import { loginSchema } from '../features/auth/validation'
import { useAuthStore } from '../store/useAuthStore'

export default function LoginPage() {
  const token = useAuthStore((state) => state.token)
  const notice = useAuthStore((state) => state.notice)
  const [error, setError] = useState(null)
  const activeAttempt = useRef(null)
  const attemptGeneration = useRef(0)
  const mounted = useRef(false)
  const navigate = useNavigate()
  const location = useLocation()
  const { register, handleSubmit, resetField, formState: { errors, isSubmitting } } = useForm({ resolver: zodResolver(loginSchema), defaultValues: { email: '', password: '', store_code: '' } })

  useEffect(() => {
    mounted.current = true
    return () => {
      mounted.current = false
      attemptGeneration.current += 1
      activeAttempt.current?.abort()
    }
  }, [])

  if (token) return <Navigate to="/app" replace />
  async function submit(values) {
    activeAttempt.current?.abort()
    const controller = new AbortController()
    activeAttempt.current = controller
    const generation = ++attemptGeneration.current
    const sessionVersion = useAuthStore.getState().sessionVersion
    const isCurrentAttempt = () => mounted.current && !controller.signal.aborted
      && generation === attemptGeneration.current
      && sessionVersion === useAuthStore.getState().sessionVersion
    setError(null)
    try {
      const session = await login(values, controller.signal)
      // Navigation, unmounting, or a newer sign-in invalidates this response,
      // even when transport cancellation arrives after the response completed.
      if (!isCurrentAttempt()) return
      resetField('password')
      useAuthStore.getState().setSession(session)
      const from = location.state?.from
      navigate(typeof from === 'string' && /^\/app(?:\/|$)/.test(from) ? from : '/app', { replace: true })
    } catch (failure) {
      if (isCurrentAttempt() && !axios.isCancel(failure)) setError(authErrorMessage(failure, 'login'))
    } finally {
      if (activeAttempt.current === controller) activeAttempt.current = null
    }
  }

  return <main className="min-h-screen bg-[#f7f8f5] lg:grid lg:grid-cols-[1fr_1.05fr]">
    <section className="relative overflow-hidden bg-[#153d32] px-7 py-8 text-white sm:px-12 lg:flex lg:min-h-screen lg:flex-col lg:px-14 lg:py-12 xl:px-20">
      <Link to="/login" aria-label="SmartStock AI home" className="relative z-10 flex w-fit items-center gap-3"><span className="flex h-11 w-11 items-center justify-center rounded-xl border border-white/15 bg-white/5 text-[#d5f084]"><Box size={25} strokeWidth={1.6} aria-hidden="true" /></span><span className="text-xl font-bold tracking-tight">smartstock <span className="text-xs font-semibold text-[#d5f084]">AI</span></span></Link>
      <div className="relative z-10 my-12 max-w-md lg:my-auto lg:py-16"><span className="inline-flex items-center gap-2 rounded-full border border-[#b8d487]/25 bg-[#b8d487]/10 px-3 py-1.5 text-[10px] font-semibold uppercase tracking-[0.16em] text-[#d5eea1]"><Leaf size={12} aria-hidden="true" />Made for your store</span><h1 className="mt-6 text-4xl font-medium leading-[1.13] tracking-[-1.5px] sm:text-5xl lg:text-[54px]">A smarter start<br />for every shelf.</h1><p className="mt-6 max-w-sm text-sm leading-7 text-[#c0d2c9]">Grocery Inventory &amp; AI Demand Forecasting</p><div className="mt-9 hidden max-w-sm items-start gap-3 rounded-xl border border-white/10 bg-white/[0.04] p-4 sm:flex"><ShieldCheck className="mt-0.5 shrink-0 text-[#c8e099]" size={21} aria-hidden="true" /><div><p className="text-xs font-medium text-[#e5efdf]">Your store. Your workspace.</p><p className="mt-1.5 text-xs leading-6 text-[#b5cabe]">Sign in with the account and store code provided by your administrator.</p></div></div></div>
      <p className="relative z-10 hidden text-[11px] text-[#9fb8a8] lg:block">Thoughtful foundations for better grocery operations.</p><div className="pointer-events-none absolute -bottom-40 -right-40 h-[560px] w-[560px] rounded-full border border-white/[0.06]" aria-hidden="true"><div className="absolute inset-14 rounded-full border border-white/[0.05]" /><div className="absolute inset-28 rounded-full border border-white/[0.05]" /></div>
    </section>
    <section className="flex items-center justify-center px-6 py-12 sm:px-12 lg:py-16"><div className="w-full max-w-[390px]"><div className="mb-8 flex h-11 w-11 items-center justify-center rounded-xl border border-[#dce6d4] bg-[#edf3e7] text-[#39633f]"><Store size={22} strokeWidth={1.7} aria-hidden="true" /></div><p className="text-[10px] font-semibold uppercase tracking-[0.18em] text-[#6b8258]">Your store workspace</p><h2 className="mt-3 text-[30px] font-semibold tracking-[-1px] text-stone-900">Welcome back.</h2><p className="mb-8 mt-3 text-sm leading-6 text-stone-500">Enter your details to continue to SmartStock AI.</p>
      {notice && <p role="status" className="mb-6 rounded-lg border border-amber-200 bg-amber-50 p-3 text-sm text-amber-900">{notice}</p>}
      {error && <p role="alert" className="mb-6 rounded-lg border border-red-200 bg-red-50 p-3 text-sm leading-6 text-red-800">{error}</p>}
      <form noValidate onSubmit={handleSubmit(submit)} className="space-y-5"><FormField id="login-email" label="Email address" type="email" autoComplete="username" placeholder="you@yourstore.com" registration={register('email')} error={errors.email} disabled={isSubmitting} /><PasswordField id="login-password" registration={register('password')} error={errors.password} disabled={isSubmitting} /><FormField id="login-store" label="Store code" autoComplete="organization" placeholder="Your store code" registration={register('store_code')} error={errors.store_code} disabled={isSubmitting} /><button type="submit" className="primary-button mt-2 w-full justify-center py-3.5" disabled={isSubmitting}>{isSubmitting ? <><LoaderCircle className="animate-spin" size={17} aria-hidden="true" />Signing in…</> : <>Sign in to workspace<ArrowRight size={16} aria-hidden="true" /></>}</button></form>
      <p className="mt-6 text-center text-xs leading-6 text-stone-500">Need access? Contact your store administrator.</p><div className="mt-9 flex items-center justify-between border-t border-stone-200 pt-6 text-[11px] text-stone-500"><span>SmartStock AI · Store access</span><Link to="/connectivity" className="font-medium text-emerald-800 hover:underline">System status</Link></div>
    </div></section>
  </main>
}
