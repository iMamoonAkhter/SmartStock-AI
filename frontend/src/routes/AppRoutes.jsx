import { lazy, Suspense } from 'react'
import { Link, Navigate, Route, Routes, useLocation } from 'react-router-dom'
import AppLayout from '../layouts/AppLayout'
import AuthenticatedLayout from '../layouts/AuthenticatedLayout'
import ProtectedRoute, { AdminRoute } from '../features/auth/ProtectedRoute'
import { useAuthStore } from '../store/useAuthStore'
import ArchitecturePage from '../pages/ArchitecturePage'
import ConnectivityPage from '../pages/ConnectivityPage'
import OverviewPage from '../pages/OverviewPage'
import DashboardPage from '../pages/DashboardPage'
import ProfilePage from '../pages/ProfilePage'
// Shared catalog lists and queued run review stay immediately available;
// their edit forms and completed-result charts load separately when needed.
import CatalogPage from '../pages/CatalogPage'
import MlRunsPage from '../pages/MlRunsPage'
const UsersPage = lazy(() => import('../pages/UsersPage'))
const LoginPage = lazy(() => import('../pages/LoginPage'))
const InventoryPage = lazy(() => import('../pages/InventoryPage'))
const ReceiveStockPage = lazy(() => import('../pages/ReceiveStockPage'))
const StockAdjustmentPage = lazy(() => import('../pages/StockAdjustmentPage'))
const ImportsPage = lazy(() => import('../pages/ImportsPage'))
const ImportDetailPage = lazy(() => import('../pages/ImportDetailPage'))
const MlPage = lazy(() => import('../pages/MlPage'))
const MlModelsPage = lazy(() => import('../pages/MlModelsPage'))
const ForecastsPage = lazy(() => import('../pages/ForecastsPage'))
const ForecastDetailPage = lazy(() => import('../pages/ForecastDetailPage'))
const ReorderPage = lazy(() => import('../pages/ReorderPage'))
const PosPage = lazy(() => import('../pages/PosPage'))
const PosSalesPage = lazy(() => import('../pages/PosSalesPage'))
const PosReceiptPage = lazy(() => import('../pages/PosReceiptPage'))
const PosSummaryPage = lazy(() => import('../pages/PosSummaryPage'))
const DataQualityPage = lazy(() => import('../pages/DataQualityPage'))
const ReviewedDatasetsPage = lazy(() => import('../pages/ReviewedDatasetsPage'))

function InventoryRoute({ children }) { return <Suspense fallback={<p role="status" className="py-10 text-sm text-stone-500">Loading inventory workspace...</p>}>{children}</Suspense> }

export default function AppRoutes() {
  const token = useAuthStore((state) => state.token)
  const { search } = useLocation()
  return (
    <Routes>
      <Route index element={<Navigate to={token ? '/app' : '/login'} replace />} />
      <Route path="login" element={<Suspense fallback={<p role="status" className="px-6 py-20 text-center text-sm text-stone-500">Opening your workspace…</p>}><LoginPage /></Suspense>} />
      <Route element={<ProtectedRoute />}>
        <Route path="app" element={<AuthenticatedLayout />}>
          <Route index element={<DashboardPage />} />
          <Route path="profile" element={<ProfilePage />} />
          <Route path="status" element={<ConnectivityPage />} />
          <Route path="pos" element={<Suspense fallback={<p role="status">Loading cash checkout...</p>}><PosPage /></Suspense>} />
          <Route path="pos/sales" element={<Suspense fallback={<p role="status">Loading POS receipts...</p>}><PosSalesPage /></Suspense>} />
          <Route path="pos/sales/:saleId" element={<Suspense fallback={<p role="status">Loading cash receipt...</p>}><PosReceiptPage /></Suspense>} />
          <Route path="inventory" element={<InventoryRoute><InventoryPage key={`stock${search}`} /></InventoryRoute>} />
          <Route path="inventory/batches" element={<InventoryRoute><InventoryPage key={`batches${search}`} kind="batches" /></InventoryRoute>} />
          <Route element={<AdminRoute />}>
            <Route path="data-quality" element={<Suspense fallback={<p role="status">Loading current-store data quality...</p>}><DataQualityPage /></Suspense>} />
            <Route path="data-quality/reviewed-datasets" element={<Suspense fallback={<p role="status">Loading reviewed dataset workspace...</p>}><ReviewedDatasetsPage /></Suspense>} />
            <Route path="data-quality/reviewed-datasets/:datasetId" element={<Suspense fallback={<p role="status">Loading immutable reviewed dataset...</p>}><ReviewedDatasetsPage /></Suspense>} />
            {['sources', 'days', 'overlaps', 'training-preview'].map((kind) => <Route key={`data-quality-${kind}`} path={`data-quality/${kind}`} element={<Suspense fallback={<p role="status">Loading source evidence...</p>}><DataQualityPage key={kind} kind={kind} /></Suspense>} />)}
            <Route path="pos/summary" element={<Suspense fallback={<p role="status">Loading POS summary...</p>}><PosSummaryPage /></Suspense>} />
            <Route path="forecasts" element={<Suspense fallback={<p role="status">Loading store forecasts...</p>}><ForecastsPage /></Suspense>} />
            <Route path="forecasts/:forecastId" element={<Suspense fallback={<p role="status">Loading saved forecast...</p>}><ForecastDetailPage /></Suspense>} />
            <Route path="reorder" element={<Suspense fallback={<p role="status">Loading reorder review...</p>}><ReorderPage /></Suspense>} />
            <Route path="ml" element={<Suspense fallback={<p role="status">Loading ML workspace...</p>}><MlPage /></Suspense>} />
            <Route path="ml/train" element={<Suspense fallback={<p role="status">Loading training workspace...</p>}><MlPage train /></Suspense>} />
            <Route path="ml/runs" element={<Suspense fallback={<p role="status">Loading training history...</p>}><MlRunsPage /></Suspense>} />
            <Route path="ml/runs/:runId" element={<Suspense fallback={<p role="status">Loading training run...</p>}><MlRunsPage detail /></Suspense>} />
            <Route path="ml/models" element={<Suspense fallback={<p role="status">Loading model versions...</p>}><MlModelsPage /></Suspense>} />
            <Route path="imports" element={<Suspense fallback={<p role="status">Loading data imports...</p>}><ImportsPage /></Suspense>} />
            <Route path="imports/history" element={<Suspense fallback={<p role="status">Loading import history...</p>}><ImportsPage history /></Suspense>} />
            {['products', 'suppliers', 'sales'].map((kind) => <Route key={`import-${kind}`} path={`imports/${kind}`} element={<Suspense fallback={<p role="status">Loading import workspace...</p>}><ImportsPage key={kind} kind={kind} /></Suspense>} />)}
            <Route path="imports/:importId" element={<Suspense fallback={<p role="status">Loading saved import...</p>}><ImportDetailPage /></Suspense>} />
            <Route path="inventory/receive" element={<InventoryRoute><ReceiveStockPage /></InventoryRoute>} />
            <Route path="inventory/adjustments" element={<InventoryRoute><StockAdjustmentPage /></InventoryRoute>} />
            {['receipts', 'movements', 'alerts'].map((kind) => <Route key={kind} path={`inventory/${kind}`} element={<InventoryRoute><InventoryPage key={`${kind}${search}`} kind={kind} /></InventoryRoute>} />)}
            {['products', 'categories', 'suppliers'].map((kind) => <Route key={kind} path={kind} element={<Suspense fallback={<p role="status" className="py-10 text-sm text-stone-500">Loading store catalog…</p>}><CatalogPage key={kind} kind={kind} /></Suspense>} />)}
            <Route path="users" element={<Suspense fallback={<p role="status" className="py-10 text-sm text-stone-500">Loading store users…</p>}><UsersPage /></Suspense>} />
          </Route>
        </Route>
      </Route>
      <Route element={<AppLayout />}>
        <Route path="foundation" element={<OverviewPage />} />
        <Route path="connectivity" element={<ConnectivityPage />} />
        <Route path="architecture" element={<ArchitecturePage />} />
        <Route path="*" element={(
          <div className="py-16">
            <h1 className="text-2xl font-semibold text-stone-900">Page not found</h1>
            <p className="mt-3 text-sm text-stone-500">This workspace page is unavailable.</p>
            <Link to="/" className="mt-6 inline-block text-sm font-semibold text-emerald-800 hover:underline">Return to overview</Link>
          </div>
        )} />
      </Route>
    </Routes>
  )
}
