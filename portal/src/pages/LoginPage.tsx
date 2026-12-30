import { isAxiosError } from 'axios'
import { useEffect, useState } from 'react'
import { Navigate, useSearchParams } from 'react-router-dom'

import { fetchDevLoginStatus, startMicrosoftLogin } from '../api/auth'
import { useAuth } from '../context/AuthContext'
import './LoginPage.css'

const LOGIN_ERRORS: Record<string, string> = {
  organization_not_found: 'Your organization has not been set up for Ergonosis Portal. Contact Ergonosis for access.',
  not_invited: 'You need an invitation from your organization admin to sign in.',
  tenant_not_allowed: 'This Microsoft organization is not permitted to sign in.',
  invitation_invalid: 'This invitation is invalid or has expired. Ask your admin for a new invitation.',
  invitation_tenant: 'Sign in with a Microsoft account from the organization that invited you.',
  invitation_email: 'Sign in with the Microsoft account that received this invitation.',
  already_member: 'This account is already a member. Sign in with Microsoft to continue.',
}

export function MicrosoftLogo() {
  return (
    <svg className='login-ms-logo' width='21' height='21' viewBox='0 0 21 21' aria-hidden='true'>
      <rect x='1' y='1' width='9' height='9' fill='#f25022' />
      <rect x='11' y='1' width='9' height='9' fill='#7fba00' />
      <rect x='1' y='11' width='9' height='9' fill='#00a4ef' />
      <rect x='11' y='11' width='9' height='9' fill='#ffb900' />
    </svg>
  )
}

export function ShieldLockIcon() {
  return (
    <svg className='login-shield' width='72' height='72' viewBox='0 0 72 72' fill='none' aria-hidden='true'>
      <path
        d='M36 8L14 18v16c0 14.5 9.6 28 22 31.5C48.4 62 58 48.5 58 34V18L36 8z'
        stroke='#9aa3af'
        strokeWidth='2.5'
        strokeLinejoin='round'
      />
      <rect x='28' y='32' width='16' height='14' rx='2.5' stroke='#9aa3af' strokeWidth='2.5' />
      <path d='M32 32v-4a4 4 0 0 1 8 0v4' stroke='#9aa3af' strokeWidth='2.5' strokeLinecap='round' />
    </svg>
  )
}

export function LoginPage() {
  const { status, loginAsDev } = useAuth()
  const [params] = useSearchParams()
  const loginError = LOGIN_ERRORS[params.get('error') ?? '']
  const [apiDevLogin, setApiDevLogin] = useState(false)
  const [devBusy, setDevBusy] = useState(false)
  const [devError, setDevError] = useState<string | null>(null)

  useEffect(() => {
    void fetchDevLoginStatus().then(setApiDevLogin)
  }, [])

  if (status === 'loading') {
    return (
      <div className='login-page'>
        <p className='auth-loading'>Checking session…</p>
      </div>
    )
  }

  if (status === 'authenticated') {
    return <Navigate to='/connections' replace />
  }

  const onDevLogin = async () => {
    setDevBusy(true)
    setDevError(null)
    try {
      await loginAsDev()
    } catch (err) {
      if (isAxiosError(err) && !err.response) {
        setDevError('Could not reach the API. Is Flask running?')
      } else if (isAxiosError(err) && err.response?.status === 404) {
        setDevError('Dev login is disabled. Set ENABLE_DEV_LOGIN=true and restart Flask.')
      } else {
        setDevError('Dev login failed. Restart Flask with ENABLE_DEV_LOGIN=true, then try again.')
      }
    } finally {
      setDevBusy(false)
    }
  }

  return (
    <div className='login-page'>
      <div className='login-card'>
        <h1 className='login-title'>Ergonosis Portal</h1>
        <ShieldLockIcon />
        <p className='login-subtitle'>Manage your external integrations</p>
        {loginError && (
          <p className='login-error' role='alert'>
            {loginError}
          </p>
        )}
        <button type='button' className='login-ms-button' onClick={() => startMicrosoftLogin('/connections')}>
          <MicrosoftLogo />
          <span>Sign in with Microsoft</span>
        </button>
        <p className='login-footer'>Sign in with your organization account</p>

        {apiDevLogin && (
          <div className='login-dev-panel'>
            <p className='login-dev-warning'>LOCAL ONLY — disable before production</p>
            <button type='button' className='login-dev-button' disabled={devBusy} onClick={() => void onDevLogin()}>
              {devBusy ? 'Signing in…' : 'Continue as local dev user'}
            </button>
            {devError && <p className='login-dev-error'>{devError}</p>}
          </div>
        )}
      </div>
    </div>
  )
}
