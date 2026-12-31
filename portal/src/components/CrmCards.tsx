import { type ReactNode, useCallback, useEffect, useRef, useState } from 'react'
import { Link } from 'react-router-dom'

import {
  type CrmPullResult,
  type CrmPullRun,
  type CrmStatus,
  fetchCrmPulls,
  fetchCrmStatus,
  pullCrmContacts,
} from '../api/crm'
import { userFacingApiError } from '../api/errors'
import { useAuth } from '../context/AuthContext'
import { useToast } from '../context/ToastContext'
import './IntegrationCard.css'
import './CrmCards.css'

const STATUS_LABELS: Record<CrmStatus['status'], string> = {
  connected: 'Connected',
  disabled: 'Disabled',
  reauth_required: 'Reauth required',
  error: 'Error',
}

const RUN_LABELS: Record<CrmPullRun['status'], string> = {
  running: 'Running',
  succeeded: 'Succeeded',
  failed: 'Failed',
}

function contactLabel(count: number): string {
  return `${count} ${count === 1 ? 'contact' : 'contacts'}`
}

function CrmCard({
  crm,
  onChanged,
  setupLink,
}: {
  crm: CrmStatus
  onChanged: () => Promise<void>
  setupLink: ReactNode
}) {
  const { pushToast } = useToast()
  const [pulling, setPulling] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [result, setResult] = useState<CrmPullResult | null>(null)
  const [history, setHistory] = useState<CrmPullRun[] | null>(null)
  const [historyError, setHistoryError] = useState<string | null>(null)
  const inFlight = useRef(false)

  const loadHistory = useCallback(async () => {
    try {
      setHistory(await fetchCrmPulls(crm.provider))
      setHistoryError(null)
    } catch (err) {
      setHistoryError(userFacingApiError(err, 'Could not load CRM pull history.'))
    }
  }, [crm.provider])

  useEffect(() => {
    void Promise.resolve().then(loadHistory)
  }, [loadHistory])

  function releasePullLock() {
    inFlight.current = false
  }

  async function handlePull() {
    if (inFlight.current || crm.status === 'disabled') return
    inFlight.current = true
    setPulling(true)
    setError(null)
    setResult(null)
    try {
      setResult(await pullCrmContacts(crm.provider))
    } catch (err) {
      const message = userFacingApiError(err, 'Could not pull CRM contacts.')
      setError(message)
      pushToast({ kind: 'error', message })
    } finally {
      await Promise.all([onChanged(), loadHistory()])
      releasePullLock()
      setPulling(false)
    }
  }

  const shownError = error ?? (result ? null : crm.last_pull_error)

  return (
    <article className='integration-card' aria-label={`${crm.provider_label} CRM`}>
      <header className='integration-card-header'>
        <h2>{crm.provider_label}</h2>
        <span className={`status-badge status-${crm.status === 'disabled' ? 'not_connected' : crm.status}`}>
          {STATUS_LABELS[crm.status] ?? crm.status}
        </span>
      </header>
      <div className='integration-card-body'>
        {crm.external_account_name && (
          <p>
            Account: <strong>{crm.external_account_name}</strong>
          </p>
        )}
        <p>{crm.credentials_configured ? 'Token configured' : 'Token missing'}</p>
        {result ?
          <p role='status'>
            Pulled {contactLabel(result.contact_count)} on {new Date(result.pulled_at).toLocaleString()}.
          </p>
        : <p className='integration-muted'>
            {crm.last_pulled_at ?
              `${contactLabel(crm.contact_count)} saved. Last pull ${new Date(crm.last_pulled_at).toLocaleString()}.`
            : 'No contacts pulled yet.'}
          </p>
        }
        {shownError && (
          <p className='crm-error' role='alert'>
            {shownError}
          </p>
        )}
      </div>
      <div className='integration-card-actions'>
        <button
          type='button'
          className='btn-primary'
          disabled={pulling || crm.status === 'disabled'}
          onClick={() => void handlePull()}
        >
          {pulling ? 'Pulling contacts…' : `Pull ${crm.provider_label} contacts`}
        </button>
      </div>
      {setupLink}
      <section className='crm-history' aria-label={`${crm.provider_label} pull history`}>
        <h3>Recent pulls</h3>
        {historyError && <p className='crm-error'>{historyError}</p>}
        {!historyError && history === null && <p className='integration-muted'>Loading history…</p>}
        {history?.length === 0 && <p className='integration-muted'>No pull history yet.</p>}
        {history && history.length > 0 && (
          <ul>
            {history.map(run => (
              <li key={run.id}>
                <div className='crm-history-row'>
                  <span>{new Date(run.started_at).toLocaleString()}</span>
                  <strong>{RUN_LABELS[run.status]}</strong>
                </div>
                <div className='integration-muted'>
                  {run.triggered_by}
                  {run.status === 'succeeded' && run.contact_count !== null && ` · ${contactLabel(run.contact_count)}`}
                </div>
                {run.error_message && <div className='crm-error'>{run.error_message}</div>}
              </li>
            ))}
          </ul>
        )}
      </section>
    </article>
  )
}

export function CrmCards() {
  const { user } = useAuth()
  const canManage = Boolean(user?.is_org_admin || user?.is_platform_admin)
  const setupLink =
    canManage ?
      <div className='integration-card-actions'>
        <Link to='/organization-admin?tab=integrations&integration=crm'>Manage CRM token</Link>
      </div>
    : null
  const [crms, setCrms] = useState<CrmStatus[] | null>(null)
  const [error, setError] = useState<string | null>(null)

  const load = useCallback(async () => {
    try {
      setCrms(await fetchCrmStatus())
      setError(null)
    } catch (err) {
      setError(userFacingApiError(err, 'Could not load CRM connections.'))
    }
  }, [])

  useEffect(() => {
    void Promise.resolve().then(load)
  }, [load])

  function retry() {
    setError(null)
    void load()
  }

  if (crms === null) {
    return error ?
        <div>
          <p className='connections-error' role='alert'>
            {error}
          </p>
          <div className='integration-card-actions'>
            <button type='button' className='btn-secondary' onClick={retry}>
              Try again
            </button>
          </div>
        </div>
      : <p className='connections-loading' role='status'>
          Loading CRM connections…
        </p>
  }

  return (
    <>
      {error && (
        <p className='connections-error' role='alert'>
          {error}
        </p>
      )}
      {crms.length === 0 ?
        <article className='integration-card' aria-label='CRM'>
          <header className='integration-card-header'>
            <h2>CRM</h2>
            <span className='status-badge status-not_connected'>Not configured</span>
          </header>
          <div className='integration-card-body'>
            <p className='integration-muted'>CRM is not configured for your organization.</p>
          </div>
          {setupLink}
        </article>
      : crms.map(crm => <CrmCard key={crm.provider} crm={crm} onChanged={load} setupLink={setupLink} />)}
    </>
  )
}
