import { lazy, Suspense } from 'react'
import { Navigate, Route, Routes } from 'react-router-dom'
import Layout from './components/Layout'
import { Spinner } from './components/ui'
import ActionsPage from './pages/Actions'
import AuditPage from './pages/Audit'
import Dashboard from './pages/Dashboard'
import DocumentsPage from './pages/Documents'
import ProjectsPage from './pages/Projects'

// Heavy visualisation bundles are loaded on demand.
const GraphPage = lazy(() => import('./pages/Graph'))
const ViewerPage = lazy(() => import('./pages/Viewer'))
const EvaluationPage = lazy(() => import('./pages/Evaluation'))
const StudioPage = lazy(() => import('./pages/Studio'))
const ModelsPage = lazy(() => import('./pages/Models'))
const InspectPage = lazy(() => import('./pages/Inspect'))

export default function App() {
  return (
    <Layout>
      <Suspense fallback={<Spinner />}>
        <Routes>
          <Route path="/" element={<ProjectsPage />} />
          <Route path="/evaluation" element={<EvaluationPage />} />
          <Route path="/p/:pid" element={<Dashboard />} />
          <Route path="/p/:pid/documents" element={<DocumentsPage />} />
          <Route path="/p/:pid/audit" element={<AuditPage />} />
          <Route path="/p/:pid/graph" element={<GraphPage />} />
          <Route path="/p/:pid/viewer" element={<ViewerPage />} />
          <Route path="/p/:pid/actions" element={<ActionsPage />} />
          <Route path="/p/:pid/studio" element={<StudioPage />} />
          <Route path="/p/:pid/models" element={<ModelsPage />} />
          <Route path="/p/:pid/inspect" element={<InspectPage />} />
          <Route path="*" element={<Navigate to="/" replace />} />
        </Routes>
      </Suspense>
    </Layout>
  )
}
