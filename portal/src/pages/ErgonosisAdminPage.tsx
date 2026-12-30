import { useCallback, useEffect, useState } from 'react'
import { Navigate, useSearchParams } from 'react-router-dom'

import { type AdminOrgListItem, fetchAdminBillingOrgs } from '../api/adminBilling'
import { fetchAdminOrganizations } from '../api/crm'
import { userFacingApiError } from '../api/errors'
import { AdminPaymentPlan } from '../components/AdminPaymentPlan'
import { AdminTabs } from '../components/AdminTabs'
import { CreateOrganization } from '../components/CreateOrganization'
import { IntegrationsSetup } from '../components/IntegrationsSetup'
import { OrganizationAdmins } from '../components/OrganizationAdmins'
import { OrganizationUsers } from '../components/OrganizationUsers'
import { useAuth } from '../context/AuthContext'
import './AdminBillingPage.css'
import '../components/AdminTabs.css'

type OrganizationItem = { organization_id: number; name: string }

function ErgonosisAdminContent() {
  const [params, setParams] = useSearchParams()
  const [orgs, setOrgs] = useState<OrganizationItem[] | null>(null)
  const [billing, setBilling] = useState<Record<number, AdminOrgListItem>>({})
  const [error, setError] = useState<string | null>(null)
  const [search, setSearch] = useState('')

  const loadBilling = useCallback(async () => {
    try {
      const rows = await fetchAdminBillingOrgs()
      setBilling(Object.fromEntries(rows.map(row => [row.organization_id, row])))
    } catch {
      // The organization list and CRM setup remain available if billing status cannot load.
    }
  }, [])

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const rows = await fetchAdminOrganizations()
        if (!cancelled) setOrgs(rows)
      } catch (err) {
        if (!cancelled) setError(userFacingApiError(err, 'Could not load organizations.'))
      }
    })()
    void Promise.resolve().then(loadBilling)
    return () => {
      cancelled = true
    }
  }, [loadBilling])

  const requested = Number(params.get('org'))
  const selected = orgs?.find(org => org.organization_id === requested) ?? orgs?.[0]
  const visible = orgs?.filter(org => org.name.toLowerCase().includes(search.trim().toLowerCase())) ?? []

  function select(id: number) {
    const next = new URLSearchParams(params)
    next.set('org', String(id))
    setParams(next)
  }

  return (
    <div className='admin-page'>
      <header className='admin-page-header'>
        <h1>Ergonosis Admin</h1>
        <p>Manage organizations, integrations, payment plans, and users.</p>
      </header>
      <CreateOrganization
        onCreated={({ organization }) => {
          setOrgs(prev =>
            [...(prev ?? []), organization].sort(
              (a, b) => a.name.localeCompare(b.name) || a.organization_id - b.organization_id,
            ),
          )
          setSearch('')
          setParams({ org: String(organization.organization_id), tab: 'users' })
          void loadBilling()
        }}
      />
      {error && (
        <p className='admin-panel-error' role='alert'>
          {error}
        </p>
      )}
      <div className='admin-billing-layout'>
        <section className='admin-billing-list' aria-label='Organizations'>
          <h2>Organizations</h2>
          {orgs && orgs.length > 5 && (
            <input
              className='admin-org-search'
              type='search'
              aria-label='Search organizations'
              placeholder='Search organizations'
              value={search}
              onChange={event => setSearch(event.target.value)}
            />
          )}
          {!orgs && !error && <p className='admin-billing-muted'>Loading…</p>}
          {orgs?.length === 0 && <p className='admin-billing-muted'>No organizations yet.</p>}
          {orgs && orgs.length > 0 && visible.length === 0 && (
            <p className='admin-billing-muted'>No matching organizations.</p>
          )}
          <ul className='admin-org-scroll'>
            {visible.map(org => (
              <li key={org.organization_id}>
                <button
                  type='button'
                  aria-pressed={selected?.organization_id === org.organization_id}
                  className={
                    selected?.organization_id === org.organization_id ?
                      'admin-org-btn admin-org-btn-active'
                    : 'admin-org-btn'
                  }
                  onClick={() => select(org.organization_id)}
                >
                  <span className='admin-org-name'>{org.name}</span>
                  {billing[org.organization_id] && (
                    <span className='admin-org-meta'>
                      {billing[org.organization_id]?.billing_status} · {billing[org.organization_id]?.entitlement}
                    </span>
                  )}
                </button>
              </li>
            ))}
          </ul>
        </section>
        <div className='admin-selected-org'>
          {selected ?
            <>
              <h2 className='admin-org-heading'>{selected.name}</h2>
              <AdminTabs
                key={selected.organization_id}
                label='Ergonosis administration'
                tabs={[
                  {
                    id: 'integrations',
                    aliases: ['crm'],
                    label: 'Integrations',
                    content: () => <IntegrationsSetup organizationId={selected.organization_id} />,
                  },
                  {
                    id: 'billing',
                    label: 'Payment plan setup',
                    content: () => (
                      <AdminPaymentPlan
                        organizationId={selected.organization_id}
                        onChanged={() => void loadBilling()}
                      />
                    ),
                  },
                  {
                    id: 'users',
                    label: 'Users',
                    content: () => <OrganizationUsers organizationId={selected.organization_id} />,
                  },
                  {
                    id: 'admins',
                    label: 'Organization admins',
                    content: () => <OrganizationAdmins organizationId={selected.organization_id} />,
                  },
                ]}
              />
            </>
          : orgs ?
            <p className='admin-billing-muted'>Select an organization to manage its settings.</p>
          : null}
        </div>
      </div>
    </div>
  )
}

export function ErgonosisAdminPage() {
  const { user } = useAuth()
  if (!user?.is_platform_admin) return <Navigate to='/connections' replace />
  return <ErgonosisAdminContent />
}
