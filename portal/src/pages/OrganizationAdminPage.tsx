import { Navigate } from 'react-router-dom'

import { AdminTabs } from '../components/AdminTabs'
import { CrmTokenSetup } from '../components/CrmTokenSetup'
import { OrganizationBilling } from '../components/OrganizationBilling'
import { useAuth } from '../context/AuthContext'
import '../components/AdminTabs.css'

export function OrganizationAdminPage() {
  const { user } = useAuth()
  if (!user || (!user.is_org_admin && !user.is_platform_admin)) {
    return <Navigate to='/connections' replace />
  }

  return (
    <div className='admin-page'>
      <header className='admin-page-header'>
        <h1>Organization Admin</h1>
        <p>{`Manage CRM access and billing for ${user.organization.name}.`}</p>
      </header>
      <AdminTabs
        key={user.organization.id}
        label='Organization administration'
        tabs={[
          { id: 'crm', label: 'CRM token setup', content: () => <CrmTokenSetup /> },
          { id: 'billing', label: 'Payment & billing', content: () => <OrganizationBilling /> },
        ]}
      />
    </div>
  )
}
