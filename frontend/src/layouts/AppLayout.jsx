import { Activity, ArrowUpRight, Box, ChevronRight, CircleHelp, Code2, GitBranch, LayoutGrid, Network, Sprout } from 'lucide-react'
import { NavLink, Outlet, useLocation } from 'react-router-dom'

const navigation = [
  { to: '/foundation', name: 'Overview', icon: LayoutGrid },
  { to: '/connectivity', name: 'System connectivity', icon: Activity },
  { to: '/architecture', name: 'Architecture', icon: Network },
]

export default function AppLayout() {
  const { pathname } = useLocation()
  const current = navigation.find((item) => item.to === pathname)?.name || 'Page not found'
  const docsUrl = import.meta.env.VITE_API_DOCS_URL || 'http://localhost:8000/docs'
  return (
    <div className="min-h-screen bg-[#f7f8f5] text-stone-700 lg:pl-[236px]">
      <a href="#main-content" className="sr-only z-50 rounded-lg bg-white p-3 focus:not-sr-only focus:fixed focus:left-4 focus:top-4">Skip to content</a>
      <aside className="border-b border-stone-200 bg-white lg:fixed lg:inset-y-0 lg:left-0 lg:z-20 lg:flex lg:w-[236px] lg:flex-col lg:border-r lg:border-b-0">
        <NavLink to="/" aria-label="SmartStock AI home" className="flex h-[88px] items-center gap-3 px-6 lg:px-7">
          <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-[#153d32] text-[#d5f084]">
            <Box aria-hidden="true" size={23} strokeWidth={1.7} />
          </span>
          <span className="text-[17px] font-bold tracking-[-0.6px] text-[#153d32]">
            smartstock<span className="ml-1 text-[11px] font-semibold tracking-normal text-emerald-700">AI</span>
          </span>
        </NavLink>
        <div className="px-4 lg:px-5">
          <div className="mb-6 hidden rounded-xl border border-stone-200 bg-[#fafbf8] px-3 py-3 lg:flex lg:items-center lg:gap-2.5">
            <span className="flex h-8 w-8 items-center justify-center rounded-lg border border-stone-200 bg-white">
              <Sprout aria-hidden="true" size={17} className="text-emerald-800" />
            </span>
            <div>
              <p className="text-xs font-semibold text-stone-800">Local workspace</p>
              <p className="mt-0.5 text-[10px] text-stone-500">Development environment</p>
            </div>
          </div>
          <p className="mb-3 hidden px-3 text-[9px] font-semibold uppercase tracking-[0.18em] text-stone-400 lg:block">Workspace</p>
          <nav aria-label="Main navigation" className="flex gap-1 overflow-x-auto pb-3 lg:flex-col lg:pb-0">
            {navigation.map(({ to, name, icon: Icon }) => (
              <NavLink end to={to} key={to} className={({ isActive }) => `flex shrink-0 items-center gap-2.5 rounded-lg px-3 py-2.5 text-xs font-medium transition-colors ${isActive ? 'bg-[#edf3e7] text-[#25543e]' : 'text-stone-500 hover:bg-stone-50 hover:text-stone-800'}`}>
                <Icon aria-hidden="true" size={17} strokeWidth={1.7} />
                {name}
              </NavLink>
            ))}
          </nav>
        </div>
        <div className="mt-auto hidden p-5 lg:block">
          <div className="rounded-xl border border-[#dbe4d3] bg-[#f5f8f0] p-4">
            <span className="mb-3 flex h-7 w-7 items-center justify-center rounded-lg bg-white text-emerald-800">
              <Code2 aria-hidden="true" size={16} />
            </span>
            <p className="text-xs font-semibold text-[#30523a]">Built for what comes next.</p>
            <p className="mt-2 text-[11px] leading-5 text-stone-500">A reliable foundation for smarter grocery operations.</p>
            <a href={docsUrl} target="_blank" rel="noreferrer" className="mt-3 flex items-center gap-1.5 text-[11px] font-semibold text-[#30523a]">
              Explore API docs <ArrowUpRight aria-hidden="true" size={13} />
            </a>
          </div>
          <div className="mt-5 flex items-center justify-between px-1 text-[10px] text-stone-400">
            <span className="flex items-center gap-1.5"><GitBranch aria-hidden="true" size={12} />Phase 01</span>
            <span>Foundation</span>
          </div>
        </div>
      </aside>
      <header className="flex h-[72px] items-center justify-between gap-3 border-b border-stone-200/80 bg-white px-5 md:px-9">
        <div className="flex items-center gap-2 text-xs">
          <span className="hidden text-stone-400 sm:inline">Workspace</span>
          <ChevronRight aria-hidden="true" className="hidden text-stone-300 sm:inline" size={13} />
          <span className="font-medium text-stone-700">{current}</span>
        </div>
        <div className="flex items-center gap-4">
          <span className="rounded-full border border-stone-200 bg-stone-50 px-2.5 py-1 text-[10px] font-medium capitalize text-stone-500">{import.meta.env.VITE_DEPLOYMENT_MODE || 'development'}</span>
          <a aria-label="Open FastAPI documentation" href={docsUrl} target="_blank" rel="noreferrer" className="text-stone-400 hover:text-emerald-800"><CircleHelp size={18} /></a>
          <span className="flex h-8 w-8 items-center justify-center rounded-full border border-stone-200 bg-[#f3f4ed] text-[10px] font-semibold text-[#46604b]" title="Local development workspace">SS</span>
        </div>
      </header>
      <main id="main-content" className="mx-auto max-w-[1490px] px-5 py-7 md:px-9 md:py-9">
        <Outlet />
      </main>
      <footer className="mx-auto flex max-w-[1490px] flex-wrap items-center justify-between gap-3 px-5 pb-7 pt-2 text-[10px] text-stone-400 md:px-9">
        <span>SmartStock AI · Grocery operations, thoughtfully connected.</span>
        <span>Phase 01 / Project foundation</span>
      </footer>
    </div>
  )
}
