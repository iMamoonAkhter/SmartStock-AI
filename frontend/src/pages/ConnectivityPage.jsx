import SystemConnectivity from '../features/system/SystemConnectivity'

export default function ConnectivityPage() {
  return (
    <>
      <div className="mb-8">
        <p className="mb-2 text-[10px] font-semibold uppercase tracking-[0.17em] text-[#6b8258]">Development environment</p>
        <h1 className="text-[28px] font-semibold tracking-tight text-stone-900">Connection details</h1>
        <p className="mt-2 text-sm text-stone-500">Check each service before building your next feature.</p>
      </div>
      <SystemConnectivity detailed />
    </>
  )
}
