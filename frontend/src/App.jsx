import AppRoutes from './routes/AppRoutes'
import SessionBoundary from './features/auth/SessionBoundary'
import { Toaster } from 'sonner'
import PosCacheBoundary from './features/pos/PosCacheBoundary'

export default function App() {
  return <SessionBoundary><PosCacheBoundary /><AppRoutes /><Toaster position="top-right" richColors closeButton /></SessionBoundary>
}
