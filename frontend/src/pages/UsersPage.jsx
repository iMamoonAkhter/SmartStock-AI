import { useState } from 'react'
import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { useQuery, useQueryClient } from '@tanstack/react-query'
import { LoaderCircle, Plus, UserRoundPlus, UsersRound } from 'lucide-react'
import { authErrorMessage } from '../api/auth'
import { createCashier, fetchUsers } from '../api/users'
import { FormField, PasswordField } from '../components/FormField'
import { AccessDenied, useIdentity } from '../features/auth/ProtectedRoute'
import { cashierSchema } from '../features/auth/validation'

export default function UsersPage() {
  const { store } = useIdentity()
  const [offset, setOffset] = useState(0)
  const [creating, setCreating] = useState(false)
  const [success, setSuccess] = useState(null)
  const [creation, setCreation] = useState({ pending: false, error: null })
  const client = useQueryClient()
  const users = useQuery({ queryKey: ['users', store.id, offset], queryFn: ({ signal }) => fetchUsers({ signal, offset }), retry: false })
  const { register, handleSubmit, reset, formState: { errors } } = useForm({ resolver: zodResolver(cashierSchema), defaultValues: { full_name: '', email: '', password: '' } })
  // Keep passwords out of the React Query mutation cache and stored error objects.
  async function submit(values) {
    setCreation({ pending: true, error: null })
    setSuccess(null)
    try {
      await createCashier(values)
      reset()
      setCreating(false)
      setSuccess('Cashier account created for this store.')
      setCreation({ pending: false, error: null })
      client.invalidateQueries({ queryKey: ['users', store.id] })
    } catch (error) { setCreation({ pending: false, error: authErrorMessage(error) }) }
  }
  function toggleForm() { reset(); setCreation({ pending: false, error: null }); setSuccess(null); setCreating((value) => !value) }
  if (users.error?.response?.status === 403) return <AccessDenied />
  return <><p className="eyebrow">Store administration</p><div className="mb-8 mt-3 flex flex-wrap items-end justify-between gap-4"><div><h1 className="page-title">Your store team</h1><p className="mt-3 text-sm text-stone-500">Manage account access for {store.name}.</p></div><button type="button" className="primary-button" onClick={toggleForm} disabled={creation.pending}><Plus size={16} aria-hidden="true" />{creating ? 'Close form' : 'Add cashier'}</button></div>
  {success && <p role="status" className="mb-6 rounded-xl border border-[#dce6d4] bg-[#eff4e9] p-4 text-sm text-[#3b5c35]">{success}</p>}
  {creating && <section className="mb-8 rounded-2xl border border-stone-200/80 bg-white p-6 md:p-7" aria-labelledby="create-heading"><div className="mb-6 flex items-start gap-3"><span className="rounded-xl bg-[#f1f5ec] p-2.5 text-[#668057]"><UserRoundPlus size={20} aria-hidden="true" /></span><div><h2 id="create-heading" className="text-base font-semibold text-stone-900">Create a cashier account</h2><p className="mt-2 text-xs leading-6 text-stone-500">This account receives cashier access to the current store. Share its credentials securely with the account owner.</p></div></div>{creation.error && <p role="alert" className="mb-5 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{creation.error}</p>}<form noValidate onSubmit={handleSubmit(submit)}><div className="grid gap-5 md:grid-cols-2"><FormField id="cashier-name" label="Full name" autoComplete="name" registration={register('full_name')} error={errors.full_name} disabled={creation.pending} /><FormField id="cashier-email" label="Email address" type="email" autoComplete="email" registration={register('email')} error={errors.email} disabled={creation.pending} /><div className="md:col-span-2"><PasswordField id="cashier-password" autoComplete="new-password" registration={register('password')} error={errors.password} disabled={creation.pending} hint="Use 12–128 characters, including uppercase and lowercase letters, a number, and a special character." /></div></div><div className="mt-6 flex flex-wrap items-center gap-4"><button type="submit" className="primary-button" disabled={creation.pending}>{creation.pending && <LoaderCircle size={16} className="animate-spin" aria-hidden="true" />}{creation.pending ? 'Creating account…' : 'Create cashier'}</button><button type="button" disabled={creation.pending} onClick={toggleForm} className="text-xs font-medium text-stone-500 hover:text-stone-800">Cancel</button></div></form></section>}
  <section className="overflow-hidden rounded-2xl border border-stone-200/80 bg-white" aria-labelledby="users-heading"><div className="flex items-center justify-between gap-3 border-b border-stone-100 px-6 py-5"><h2 id="users-heading" className="text-sm font-semibold text-stone-900">Store members</h2>{users.isSuccess && <span className="rounded-full bg-stone-50 px-2.5 py-1 text-[10px] text-stone-500">{users.data.total} {users.data.total === 1 ? 'member' : 'members'}</span>}</div>
  {users.isPending ? <p role="status" className="flex items-center justify-center gap-2 py-14 text-sm text-stone-500"><LoaderCircle size={17} className="animate-spin" aria-hidden="true" />Loading store users…</p> : users.isError ? <div className="p-6"><p role="alert" className="text-sm text-red-800">{authErrorMessage(users.error)}</p><button type="button" className="mt-4 text-xs font-semibold text-emerald-800 hover:underline" onClick={() => users.refetch()}>Try again</button></div> : !users.data.items.length ? <div className="px-6 py-14 text-center"><UsersRound size={28} className="mx-auto mb-4 text-stone-400" aria-hidden="true" /><p className="text-sm font-medium text-stone-700">No store users to display</p></div> : <><div className="overflow-x-auto"><table className="w-full min-w-[580px] text-left"><thead className="bg-[#fafbf8] text-[10px] uppercase tracking-wider text-stone-500"><tr>{['Name', 'Role', 'Access', 'Last sign in'].map((heading) => <th key={heading} scope="col" className="px-6 py-3.5 font-medium">{heading}</th>)}</tr></thead><tbody className="divide-y divide-stone-100">{users.data.items.map((member) => <tr key={member.id}><td className="px-6 py-5"><p className="text-xs font-semibold text-stone-800">{member.full_name}</p><p className="mt-1.5 text-[11px] text-stone-500">{member.email}</p></td><td className="px-6 py-5 text-[10px] font-semibold text-[#4c6b46]">{member.role}</td><td className="px-6 py-5"><span className={`rounded-full px-2.5 py-1 text-[10px] ${member.is_active && member.membership_is_active ? 'bg-[#eff4e9] text-[#4c6b46]' : 'bg-stone-100 text-stone-500'}`}>{member.is_active && member.membership_is_active ? 'Active' : 'Inactive'}</span></td><td className="px-6 py-5 text-[11px] text-stone-500">{member.last_login_at ? new Intl.DateTimeFormat(undefined, { dateStyle: 'medium', timeStyle: 'short', timeZone: store.timezone }).format(new Date(member.last_login_at)) : 'Not yet signed in'}</td></tr>)}</tbody></table></div><div className="flex items-center justify-between gap-3 border-t border-stone-100 px-6 py-4 text-xs text-stone-500"><span>Showing {offset + 1}–{offset + users.data.items.length} of {users.data.total}</span><div className="flex gap-3"><button type="button" disabled={!offset || users.isFetching} onClick={() => setOffset((value) => Math.max(0, value - 20))} className="rounded-lg border border-stone-200 px-3 py-2 disabled:cursor-default disabled:opacity-40">Previous</button><button type="button" disabled={offset + users.data.items.length >= users.data.total || users.isFetching} onClick={() => setOffset((value) => value + 20)} className="rounded-lg border border-stone-200 px-3 py-2 disabled:cursor-default disabled:opacity-40">Next</button></div></div></>}
  </section></>
}
