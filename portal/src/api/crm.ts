import { api } from './client'

export type CrmStatus = {
  provider: string
  provider_label: string
  credentials_configured: boolean
  status: 'connected' | 'disabled' | 'reauth_required' | 'error'
  external_account_name: string | null
  contact_count: number
  last_pulled_at: string | null
  last_pull_status: 'succeeded' | 'failed' | null
  last_pull_error: string | null
}

export type CrmPullRun = {
  id: number
  provider: string | null
  status: 'running' | 'succeeded' | 'failed'
  started_at: string
  finished_at: string | null
  contact_count: number | null
  error_code: string | null
  error_message: string | null
  triggered_by_user_id: number
  triggered_by: string
}

export type CrmPullResult = { provider: string; contact_count: number; pulled_at: string; pull_run_id: number }

export async function fetchCrmStatus(): Promise<CrmStatus[]> {
  const { data } = await api.get<CrmStatus[]>('/api/crm/status')
  return data
}

export async function fetchCrmPulls(provider: string): Promise<CrmPullRun[]> {
  const { data } = await api.get<{ pulls: CrmPullRun[] }>('/api/crm/pulls', {
    params: { provider, page: 1, per_page: 5 },
  })
  return data.pulls
}

export async function pullCrmContacts(provider: string): Promise<CrmPullResult> {
  const { data } = await api.post<CrmPullResult>('/api/crm/pull', { provider }, { timeout: 65000 })
  return data
}
