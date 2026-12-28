import { useEffect, useState } from 'react'

import { fetchOrganizationUsers, type OrganizationUser, setOrganizationAdmin } from '../api/crm'
import { userFacingApiError } from '../api/errors'
import { useAuth } from '../context/AuthContext'
import './IntegrationCard.css'
import './AdminTabs.css'

export function OrganizationAdmins({ organizationId }: { organizationId: number }) {
  const { user: currentUser, refresh } = useAuth()
  const [users, setUsers] = useState<OrganizationUser[] | null>(null)
  const [busyId, setBusyId] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const data = await fetchOrganizationUsers(organizationId)
        if (!cancelled) setUsers(data)
      } catch (err) {
        if (!cancelled) setError(userFacingApiError(err, 'Could not load organization users.'))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [organizationId])

  async function toggle(user: OrganizationUser) {
    setBusyId(user.id)
    setError(null)
    try {
      const updated = await setOrganizationAdmin(organizationId, user.id, !user.is_org_admin)
      setUsers(prev => prev?.map(item => (item.id === updated.id ? updated : item)) ?? null)
      if (currentUser?.id === user.id) await refresh()
    } catch (err) {
      setError(userFacingApiError(err, 'Could not change the organization admin role.'))
    } finally {
      setBusyId(null)
    }
  }

  return (
    <section className='admin-panel' aria-label='Organization admins'>
      <h2>Organization admins</h2>
      <p className='admin-panel-muted'>
        Organization admins can manage integrations, billing, and users for their organization.
      </p>
      {error && (
        <p className='admin-panel-error' role='alert'>
          {error}
        </p>
      )}
      {!users && !error && <p role='status'>Loading users…</p>}
      {users?.length === 0 && <p>No users have signed in to this organization yet.</p>}
      {users && users.length > 0 && (
        <ul className='admin-user-list'>
          {users.map(user => (
            <li key={user.id}>
              <div>
                <strong>{user.display_name}</strong>
                <div className='admin-panel-muted'>{user.email}</div>
                <div className='admin-panel-muted'>{user.is_org_admin ? 'Organization admin' : 'Member'}</div>
              </div>
              <button
                type='button'
                className={user.is_org_admin ? 'btn-secondary' : 'btn-primary'}
                disabled={busyId !== null}
                onClick={() => void toggle(user)}
              >
                {user.is_org_admin ? 'Remove admin access' : 'Make organization admin'}
              </button>
            </li>
          ))}
        </ul>
      )}
    </section>
  )
}
