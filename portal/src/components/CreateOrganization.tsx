import { type SubmitEvent, useId, useState } from 'react'

import { userFacingApiError } from '../api/errors'
import { type CreatedOrganization, createOrganization } from '../api/organizations'
import { InvitationDelivery } from './InvitationDelivery'
import './IntegrationCard.css'
import './AdminTabs.css'

const EMPTY = { name: '', ms_tenant_id: '', admin_email: '' }

export function CreateOrganization({ onCreated }: { onCreated: (created: CreatedOrganization) => void }) {
  const id = useId()
  const [open, setOpen] = useState(false)
  const [form, setForm] = useState(EMPTY)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [created, setCreated] = useState<CreatedOrganization | null>(null)

  function close() {
    setOpen(false)
    setForm(EMPTY)
    setError(null)
  }

  async function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy) return
    setBusy(true)
    setError(null)
    try {
      const result = await createOrganization(form)
      setCreated(result)
      close()
      onCreated(result)
    } catch (err) {
      setError(userFacingApiError(err, 'Could not create the organization.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className='admin-create-org'>
      {!open && (
        <button
          type='button'
          className='btn-primary admin-create-org-toggle'
          onClick={() => {
            setCreated(null)
            setOpen(true)
          }}
        >
          Create organization
        </button>
      )}
      {created && (
        <section className='admin-panel' aria-label='Organization created'>
          <p className='admin-panel-success' role='status'>
            {`${created.organization.name} was created.`}
          </p>
          <InvitationDelivery invitation={created.invitation} />
        </section>
      )}
      {open && (
        <section className='admin-panel' aria-label='Create organization'>
          <h2>Create organization</h2>
          <form onSubmit={event => void submit(event)}>
            <label htmlFor={`${id}-name`}>Organization name</label>
            <input
              id={`${id}-name`}
              value={form.name}
              maxLength={255}
              disabled={busy}
              onChange={event => setForm(prev => ({ ...prev, name: event.target.value }))}
              required
            />
            <label htmlFor={`${id}-tenant`}>Microsoft tenant ID</label>
            <input
              id={`${id}-tenant`}
              value={form.ms_tenant_id}
              placeholder='00000000-0000-0000-0000-000000000000'
              disabled={busy}
              onChange={event => setForm(prev => ({ ...prev, ms_tenant_id: event.target.value }))}
              required
            />
            <label htmlFor={`${id}-email`}>Organization admin email</label>
            <input
              id={`${id}-email`}
              type='email'
              value={form.admin_email}
              maxLength={320}
              disabled={busy}
              onChange={event => setForm(prev => ({ ...prev, admin_email: event.target.value }))}
              required
            />
            <div className='admin-panel-actions'>
              <button type='submit' className='btn-primary' disabled={busy}>
                {busy ? 'Creating…' : 'Create and invite admin'}
              </button>
              <button type='button' className='btn-secondary' disabled={busy} onClick={close}>
                Cancel
              </button>
            </div>
          </form>
          {error && (
            <p className='admin-panel-error' role='alert'>
              {error}
            </p>
          )}
        </section>
      )}
    </div>
  )
}
