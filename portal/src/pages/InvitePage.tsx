import { useState } from 'react'
import { Link, useLocation } from 'react-router-dom'

import { userFacingApiError } from '../api/errors'
import { startInvitationLogin } from '../api/organizations'
import { MicrosoftLogo, ShieldLockIcon } from './LoginPage'
import './LoginPage.css'

export function InvitePage() {
  const location = useLocation()
  const token = new URLSearchParams(location.hash.slice(1)).get('token') ?? ''
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)

  async function accept() {
    setBusy(true)
    setError(null)
    try {
      await startInvitationLogin(token)
    } catch (err) {
      setError(userFacingApiError(err, 'Could not accept this invitation.'))
      setBusy(false)
    }
  }

  return (
    <div className='login-page'>
      <div className='login-card'>
        <h1 className='login-title'>Ergonosis Portal</h1>
        <ShieldLockIcon />
        <p className='login-subtitle'>Accept your invitation with your organization Microsoft account.</p>
        {(!token || error) && (
          <p className='login-error' role='alert'>
            {error ?? 'This invitation link is incomplete. Open the link from your invitation email.'}
          </p>
        )}
        {token && (
          <button type='button' className='login-ms-button' disabled={busy} onClick={() => void accept()}>
            <MicrosoftLogo />
            <span>{busy ? 'Redirecting…' : 'Accept invitation with Microsoft'}</span>
          </button>
        )}
        <p className='login-footer'>
          <Link to='/login'>Already a member? Sign in</Link>
        </p>
      </div>
    </div>
  )
}
