import { useIdentity } from '../features/auth/ProtectedRoute'
import { useAuthStore } from '../store/useAuthStore'
import { DataQualityHeader } from '../features/data-quality/DataQualityShared'
import SourceWorkspace from '../features/data-quality/SourceWorkspace'
import DayWorkspace from '../features/data-quality/DayWorkspace'
import OverlapWorkspace from '../features/data-quality/OverlapWorkspace'
import PreviewWorkspace from '../features/data-quality/PreviewWorkspace'
import QualityOverview from '../features/data-quality/QualityOverview'
import { localStoreDate, shiftDate } from '../features/data-quality/validation'

const titles = { overview: 'Sales data quality', sources: 'Sales source registry', days: 'Verified daily source coverage', overlaps: 'Imported / POS overlap review', 'training-preview': 'Read-only training readiness preview' }
export default function DataQualityPage({ kind = 'overview' }) {
  const { store } = useIdentity()
  const version = useAuthStore((state) => state.sessionVersion)
  const today = localStoreDate(store.timezone)
  const props = { store, version, today, initialRange: { date_from: shiftDate(today, -6), date_to: today } }
  return <><DataQualityHeader title={titles[kind]} store={store} />{kind === 'sources' ? <SourceWorkspace {...props} /> : kind === 'days' ? <DayWorkspace {...props} /> : kind === 'overlaps' ? <OverlapWorkspace {...props} /> : kind === 'training-preview' ? <PreviewWorkspace {...props} /> : <QualityOverview {...props} />}</>
}
