import { type SubmitEvent, useEffect, useId, useState } from 'react'

import { type CrmSetup, fetchCrmSetup, removeCrmToken, saveCrmToken } from '../api/crm'
import { userFacingApiError } from '../api/errors'
import './IntegrationCard.css'
import './AdminTabs.css'

const STATUS_LABELS = {
  connected: 'Connected',
  disabled: 'Disabled',
  reauth_required: 'Reauth required',
  error: 'Error',
}

function CrmTokenForm({
  provider,
  label,
  setup,
  organizationId,
  onChanged,
}: {
  provider: string
  label: string
  setup: CrmSetup
  organizationId?: number
  onChanged: () => Promise<void>
}) {
  const id = useId()
  const [token, setToken] = useState('')
  const [busy, setBusy] = useState(false)
  const [confirmRemove, setConfirmRemove] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [message, setMessage] = useState<string | null>(null)
  const crm = setup.connections.find(item => item.provider === provider)

  async function save(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault()
    if (busy || !token.trim()) return
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      await saveCrmToken(provider, token.trim(), organizationId)
      setToken('')
      setMessage(`${label} token saved.`)
      await onChanged()
    } catch (err) {
      setError(userFacingApiError(err, 'Could not save the CRM token.'))
    } finally {
      setBusy(false)
    }
  }

  async function remove() {
    setBusy(true)
    setError(null)
    setMessage(null)
    try {
      await removeCrmToken(provider, organizationId)
      setToken('')
      setConfirmRemove(false)
      setMessage(`${label} token removed.`)
      await onChanged()
    } catch (err) {
      setError(userFacingApiError(err, 'Could not remove the CRM token.'))
    } finally {
      setBusy(false)
    }
  }

  return (
    <section className='admin-panel' aria-label={`${label} setup`}>
      <h2>{label}</h2>
      <p>
        {crm ?
          <>
            Status: <strong>{STATUS_LABELS[crm.status]}</strong> ·{' '}
            {crm.credentials_configured ? 'Token configured' : 'Token missing'}
          </>
        : 'Not configured'}
      </p>
      {crm?.external_account_name && (
        <p>
          Account: <strong>{crm.external_account_name}</strong>
        </p>
      )}
      {crm?.last_pull_error && <p className='admin-panel-error'>{crm.last_pull_error}</p>}
      <form onSubmit={event => void save(event)}>
        <label htmlFor={id}>{crm?.credentials_configured ? 'Replacement access token' : 'Access token'}</label>
        <input
          id={id}
          type='password'
          autoComplete='new-password'
          value={token}
          maxLength={4096}
          disabled={busy}
          onChange={event => setToken(event.target.value)}
          required
        />
        <p className='admin-panel-muted'>The token is verified with {label} and stored encrypted.</p>
        <div className='admin-panel-actions'>
          <button type='submit' className='btn-primary' disabled={busy || !token.trim()}>
            {busy ?
              'Saving…'
            : crm?.credentials_configured ?
              'Replace token'
            : 'Save token'}
          </button>
          {token && (
            <button
              type='button'
              className='btn-secondary'
              disabled={busy}
              onClick={() => {
                setToken('')
                setError(null)
              }}
            >
              Cancel
            </button>
          )}
          {crm?.credentials_configured && !confirmRemove && (
            <button type='button' className='btn-secondary' disabled={busy} onClick={() => setConfirmRemove(true)}>
              Remove token
            </button>
          )}
        </div>
      </form>
      {confirmRemove && (
        <div className='admin-confirm'>
          <p>Remove this token? Saved contacts and pull history will be kept.</p>
          <div className='admin-panel-actions'>
            <button type='button' className='btn-primary' disabled={busy} onClick={() => void remove()}>
              Confirm removal
            </button>
            <button type='button' className='btn-secondary' disabled={busy} onClick={() => setConfirmRemove(false)}>
              Keep token
            </button>
          </div>
        </div>
      )}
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
    </section>
  )
}

export function CrmTokenSetup({ organizationId }: { organizationId?: number }) {
  const selectId = useId()
  const [setup, setSetup] = useState<CrmSetup | null>(null)
  const [chosen, setChosen] = useState<string | null>(null)
  const [error, setError] = useState<string | null>(null)
  const [attempt, setAttempt] = useState(0)

  function retry() {
    setError(null)
    setAttempt(count => count + 1)
  }

  async function load() {
    try {
      setSetup(await fetchCrmSetup(organizationId))
      setError(null)
    } catch (err) {
      setError(userFacingApiError(err, 'Could not load CRM setup.'))
    }
  }

  useEffect(() => {
    let cancelled = false
    void (async () => {
      try {
        const data = await fetchCrmSetup(organizationId)
        if (!cancelled) setSetup(data)
      } catch (err) {
        if (!cancelled) setError(userFacingApiError(err, 'Could not load CRM setup.'))
      }
    })()
    return () => {
      cancelled = true
    }
  }, [organizationId, attempt])

  if (!setup) {
    return error ?
        <div>
          <p className='admin-panel-error' role='alert'>
            {error}
          </p>
          <div className='integration-card-actions'>
            <button type='button' className='btn-secondary' onClick={retry}>
              Try again
            </button>
          </div>
        </div>
      : <p role='status'>Loading CRM setup…</p>
  }

  const provider =
    setup.providers.find(item => item.provider === chosen)
    ?? setup.providers.find(item => setup.connections.some(crm => crm.provider === item.provider))
    ?? setup.providers[0]

  return (
    <div className='admin-panel-stack'>
      {error && (
        <p className='admin-panel-error' role='alert'>
          {error}
        </p>
      )}
      <section className='admin-panel admin-select-panel' aria-label='CRM selection'>
        <label htmlFor={selectId}>CRM</label>
        <select id={selectId} value={provider?.provider ?? ''} onChange={event => setChosen(event.target.value)}>
          {setup.providers.map(item => (
            <option key={item.provider} value={item.provider}>
              {item.provider_label}
            </option>
          ))}
        </select>
      </section>
      {provider ?
        <CrmTokenForm
          key={`${organizationId ?? 'own'}-${provider.provider}`}
          provider={provider.provider}
          label={provider.provider_label}
          setup={setup}
          organizationId={organizationId}
          onChanged={load}
        />
      : <p className='admin-panel-muted'>No CRM providers are available.</p>}
    </div>
  )
}
