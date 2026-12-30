import { type SubmitEvent, useEffect, useId, useState } from 'react'

import { userFacingApiError } from '../api/errors'
import {
  fetchMembers,
  type Invitation,
  type InvitationRole,
  inviteMember,
  type Members,
  removeMember,
  resendInvitation,
  revokeInvitation,
} from '../api/organizations'
import { useAuth } from '../context/AuthContext'
import { InvitationDelivery } from './InvitationDelivery'
import './IntegrationCard.css'
import './AdminTabs.css'

const DELIVERY_LABELS: Record<Invitation['delivery_status'], string> = {
  pending: 'Sending',
  sent: 'Email sent',
  captured: 'Captured locally',
  failed: 'Email failed',
}

export function OrganizationUsers({ organizationId }: { organizationId?: number }) {
  const { user: currentUser } = useAuth()
  const emailId = useId()
  const roleId = useId()
  const platform = organizationId !== undefined
  const [members, setMembers] = useState<Members | null>(null)
  const [email, setEmail] = useState('')
  const [role, setRole] = useState<InvitationRole>('member')
  const [busy, setBusy] = useState(false)
  const [confirmId, setConfirmId] = useState<number | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const [delivered, setDelivered] = useState<Invitation | null>(null)

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const data = await fetchMembers(organizationId)
        if (!cancelled) setMembers(data)
      } catch (err) {
        if (!cancelled) setError(userFacingApiError(err, 'Could not load organization users.'))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [organizationId])

  async function run(action: () => Promise<void>, fallback: string) {
    setBusy(true)
    setError(null)
    setMessage(null)
    setDelivered(null)
    try {
      await action()
      setMembers(await fetchMembers(organizationId))
    } catch (err) {
      setError(userFacingApiError(err, fallback))
    } finally {
      setBusy(false)
    }
  }

  function invite(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !email.trim()) return
    void run(async () => {
      setDelivered(await inviteMember(email.trim(), platform ? role : 'member', organizationId))
      setEmail('')
      setRole('member')
    }, 'Could not send the invitation.')
  }

  return (
    <div className='admin-panel-stack'>
      <section className='admin-panel' aria-label='Invite user'>
        <h2>Invite user</h2>
        <p className='admin-panel-muted'>
          {platform ?
            'Invite a member or organization admin from this organization’s Microsoft tenant.'
          : 'Invite a member from your organization’s Microsoft tenant.'}
        </p>
        <form onSubmit={invite}>
          <label htmlFor={emailId}>Email address</label>
          <input
            id={emailId}
            type='email'
            value={email}
            maxLength={320}
            disabled={busy}
            onChange={event => setEmail(event.target.value)}
            required
          />
          {platform && (
            <>
              <label htmlFor={roleId}>Role</label>
              <select
                id={roleId}
                value={role}
                disabled={busy}
                onChange={event => setRole(event.target.value as InvitationRole)}
              >
                <option value='member'>Member</option>
                <option value='org_admin'>Organization admin</option>
              </select>
            </>
          )}
          <div className='admin-panel-actions'>
            <button type='submit' className='btn-primary' disabled={busy || !email.trim()}>
              Send invitation
            </button>
          </div>
        </form>
        {error && (
          <p className='admin-panel-error' role='alert'>
            {error}
          </p>
        )}
        {message && (
          <p className='admin-panel-success' role='status'>
            {message}
          </p>
        )}
        {delivered && <InvitationDelivery invitation={delivered} />}
      </section>

      <section className='admin-panel' aria-label='Organization users'>
        <h2>Users</h2>
        {!members && !error && <p role='status'>Loading users…</p>}
        {members && (
          <>
            {members.users.length === 0 ?
              <p className='admin-panel-muted'>No users have joined this organization yet.</p>
            : <ul className='admin-user-list'>
                {members.users.map(user => {
                  const removable = user.id !== currentUser?.id && (platform || !user.is_org_admin)
                  return (
                    <li key={user.id}>
                      <div>
                        <strong>{user.display_name}</strong>
                        <div className='admin-panel-muted'>{user.email}</div>
                        <div className='admin-panel-muted'>{user.is_org_admin ? 'Organization admin' : 'Member'}</div>
                      </div>
                      {removable && confirmId !== user.id && (
                        <button
                          type='button'
                          className='btn-secondary'
                          disabled={busy}
                          onClick={() => setConfirmId(user.id)}
                        >
                          Remove user
                        </button>
                      )}
                      {confirmId === user.id && (
                        <div className='admin-confirm'>
                          <p>{`Remove ${user.display_name}? Their access and personal connections will be removed.`}</p>
                          <div className='admin-panel-actions'>
                            <button
                              type='button'
                              className='btn-primary'
                              disabled={busy}
                              onClick={() =>
                                void run(async () => {
                                  await removeMember(user.id, organizationId)
                                  setConfirmId(null)
                                  setMessage(`${user.display_name} was removed.`)
                                }, 'Could not remove the user.')
                              }
                            >
                              Confirm removal
                            </button>
                            <button
                              type='button'
                              className='btn-secondary'
                              disabled={busy}
                              onClick={() => setConfirmId(null)}
                            >
                              Keep user
                            </button>
                          </div>
                        </div>
                      )}
                    </li>
                  )
                })}
              </ul>
            }
            <h3>Pending invitations</h3>
            {members.invitations.length === 0 ?
              <p className='admin-panel-muted'>No pending invitations.</p>
            : <ul className='admin-user-list'>
                {members.invitations.map(invitation => (
                  <li key={invitation.id}>
                    <div>
                      <strong>{invitation.email}</strong>
                      <div className='admin-panel-muted'>
                        {invitation.role === 'org_admin' ? 'Organization admin' : 'Member'} ·{' '}
                        {DELIVERY_LABELS[invitation.delivery_status]}
                      </div>
                      <div className='admin-panel-muted'>
                        Expires {new Date(invitation.expires_at).toLocaleDateString()}
                      </div>
                    </div>
                    {(platform || invitation.role === 'member') && (
                      <div className='admin-panel-actions'>
                        <button
                          type='button'
                          className='btn-secondary'
                          disabled={busy}
                          onClick={() =>
                            void run(async () => {
                              setDelivered(await resendInvitation(invitation.id, organizationId))
                            }, 'Could not resend the invitation.')
                          }
                        >
                          Resend
                        </button>
                        <button
                          type='button'
                          className='btn-secondary'
                          disabled={busy}
                          onClick={() =>
                            void run(async () => {
                              await revokeInvitation(invitation.id, organizationId)
                              setMessage(`Invitation for ${invitation.email} was revoked.`)
                            }, 'Could not revoke the invitation.')
                          }
                        >
                          Revoke
                        </button>
                      </div>
                    )}
                  </li>
                ))}
              </ul>
            }
          </>
        )}
      </section>
    </div>
  )
}
