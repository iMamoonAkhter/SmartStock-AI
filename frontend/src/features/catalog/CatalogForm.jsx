import { zodResolver } from '@hookform/resolvers/zod'
import { useForm } from 'react-hook-form'
import { LoaderCircle } from 'lucide-react'
import { FormField } from '../../components/FormField'
import { catalogSchemas, formDefaults } from './validation'

export default function CatalogForm({ kind, record, categories, optionsPending, optionsError, retryOptions, pending, error, onSubmit, onCancel }) {
  const { register, handleSubmit, formState: { errors } } = useForm({ resolver: zodResolver(catalogSchemas[kind]), defaultValues: formDefaults(kind, record) })
  const singular = kind === 'categories' ? 'category' : kind === 'products' ? 'product' : 'supplier'
  const input = (name, label, props = {}) => <FormField key={name} id={`catalog-${name}`} label={label} registration={register(name)} error={errors[name]} {...props} />
  function area(name, label) { return <div className="sm:col-span-2"><label htmlFor={`catalog-${name}`} className="mb-2 block text-sm font-medium text-stone-700">{label}</label><textarea id={`catalog-${name}`} {...register(name)} rows={3} maxLength={2000} aria-invalid={!!errors[name]} aria-describedby={errors[name] ? `${name}-error` : undefined} className="form-input resize-y" />{errors[name] && <p id={`${name}-error`} role="alert" className="mt-2 text-xs text-red-700">{errors[name].message}</p>}</div> }
  return <form noValidate onSubmit={handleSubmit(onSubmit)}>
    <p className="mb-6 text-xs leading-6 text-stone-500">{record ? 'Update this record for your current store.' : `Add a ${singular} to your current store.`} Required fields are marked with *.</p>
    {error && <p role="alert" className="mb-5 rounded-lg border border-red-200 bg-red-50 p-3 text-sm text-red-800">{error}</p>}
    <fieldset disabled={pending} className="min-w-0"><div className="grid gap-5 sm:grid-cols-2">
      <div className={kind !== 'products' ? 'sm:col-span-2' : ''}>{input('name', `${kind === 'products' ? 'Product' : kind === 'categories' ? 'Category' : 'Supplier'} name *`, { maxLength: kind === 'products' ? 200 : 150, autoComplete: 'off' })}</div>
      {kind === 'products' && <>
        {input('sku', 'SKU *', { maxLength: 100, autoComplete: 'off', hint: 'Unique in your store. Saved in uppercase.' })}
        {input('barcode', 'Barcode', { maxLength: 100, inputMode: 'numeric', autoComplete: 'off', hint: 'Optional text. Leading zeros are preserved.' })}
        <div><label htmlFor="catalog-category_id" className="mb-2 block text-sm font-medium text-stone-700">Category *</label><select id="catalog-category_id" {...register('category_id')} className="form-input" disabled={optionsPending || !!optionsError} aria-invalid={!!errors.category_id} aria-describedby={errors.category_id ? 'category-error' : undefined}><option value="">{optionsPending ? 'Loading categories…' : 'Select a category'}</option>{record && !categories.some((category) => category.id === record.category_id) && <option value={String(record.category_id)}>{record.category_name} (inactive · current category)</option>}{categories.map((category) => <option key={category.id} value={String(category.id)}>{category.name}</option>)}</select>{errors.category_id && <p role="alert" id="category-error" className="mt-2 text-xs text-red-700">{errors.category_id.message}</p>}{optionsError ? <p role="alert" className="mt-2 text-xs text-red-700">Categories could not be loaded. <button type="button" onClick={retryOptions} className="font-semibold underline">Try again</button></p> : !optionsPending && !categories.length && <p className="mt-2 text-xs text-stone-500">Create an active category before adding a product.</p>}</div>
        {input('purchase_price', 'Purchase price (PKR) *', { inputMode: 'decimal', placeholder: '0.00' })}
        {input('selling_price', 'Selling price (PKR) *', { inputMode: 'decimal', placeholder: '0.00' })}
        {input('minimum_stock', 'Minimum stock *', { inputMode: 'decimal', hint: 'Future reorder threshold only. This does not set current stock.' })}
        {input('unit', 'Unit *', { maxLength: 32, placeholder: 'pcs, kg, liter' })}
      </>}
      {kind === 'suppliers' && <>{input('phone', 'Phone', { type: 'tel', maxLength: 32, autoComplete: 'tel', placeholder: '+92 300 1234567' })}{input('email', 'Email', { type: 'email', maxLength: 254, autoComplete: 'email' })}{area('address', 'Address')}</>}
      {kind !== 'suppliers' && area('description', 'Description')}
      <div className="sm:col-span-2"><label htmlFor="catalog-is_active" className="mb-2 block text-sm font-medium text-stone-700">Status</label><select id="catalog-is_active" className="form-input sm:max-w-64" {...register('is_active', { setValueAs: (value) => value === true || value === 'true' })}><option value="true">Active</option><option value="false">Inactive</option></select><p className="mt-2 text-xs leading-5 text-stone-500">Inactive records stay in your store history.</p></div>
    </div></fieldset>
    {kind === 'products' && <p className="mt-5 rounded-lg border border-stone-200 bg-stone-50 px-4 py-3 text-xs text-stone-500">Stock not tracked yet. Inventory transactions will be added in a future phase.</p>}
    <div className="mt-7 flex flex-wrap justify-end gap-3 border-t border-stone-100 pt-5"><button type="button" onClick={onCancel} disabled={pending} className="secondary-button">Cancel</button><button type="submit" className="primary-button" disabled={pending || (kind === 'products' && (optionsPending || !!optionsError))}>{pending && <LoaderCircle size={15} className="animate-spin" aria-hidden="true" />}{pending ? 'Saving…' : record ? 'Save changes' : `Create ${singular}`}</button></div>
  </form>
}
