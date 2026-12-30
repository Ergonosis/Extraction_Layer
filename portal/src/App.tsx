import { BrowserRouter, Navigate, Route, Routes, useLocation } from 'react-router-dom'

import { AuthGuard } from './components/AuthGuard'
import { DevAuthBanner } from './components/DevAuthBanner'
import { AuthProvider } from './context/AuthContext'
import { ToastProvider } from './context/ToastContext'
import { AppLayout } from './layouts/AppLayout'
import { ConnectionsPage } from './pages/ConnectionsPage'
import { ErgonosisAdminPage } from './pages/ErgonosisAdminPage'
import { FileUploadPage } from './pages/FileUploadPage'
import { InvitePage } from './pages/InvitePage'
import { LoginPage } from './pages/LoginPage'
import { OrganizationAdminPage } from './pages/OrganizationAdminPage'
import './App.css'

function BillingRedirect({ to }: { to: string }) {
  const location = useLocation()
  const params = new URLSearchParams(location.search)
  params.set('tab', 'billing')
  return <Navigate to={{ pathname: to, search: `?${params.toString()}`, hash: location.hash }} replace />
}

function App() {
  return (
    <AuthProvider>
      <ToastProvider>
        <div className='app-frame'>
          <DevAuthBanner />
          <div className='app-frame-body'>
            <BrowserRouter>
              <Routes>
                <Route path='/login' element={<LoginPage />} />
                <Route path='/invite' element={<InvitePage />} />
                <Route
                  element={
                    <AuthGuard>
                      <AppLayout />
                    </AuthGuard>
                  }
                >
                  <Route path='/connections' element={<ConnectionsPage />} />
                  <Route path='/file-upload' element={<FileUploadPage />} />
                  <Route path='/organization-admin' element={<OrganizationAdminPage />} />
                  <Route path='/admin' element={<ErgonosisAdminPage />} />
                  <Route path='/billing' element={<BillingRedirect to='/organization-admin' />} />
                  <Route path='/admin/billing' element={<BillingRedirect to='/admin' />} />
                </Route>
                <Route path='/' element={<Navigate to='/connections' replace />} />
                <Route path='*' element={<Navigate to='/connections' replace />} />
              </Routes>
            </BrowserRouter>
          </div>
        </div>
      </ToastProvider>
    </AuthProvider>
  )
}

export default App
