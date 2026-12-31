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

export type CrmSetup = { connections: CrmStatus[]; providers: { provider: string; provider_label: string }[] }

export type OrganizationUser = { id: number; email: string; display_name: string; is_org_admin: boolean }

export async function fetchCrmPermissions(): Promise<boolean> {
  const { data } = await api.get<{ can_manage: boolean }>('/api/crm/permissions')
  return data.can_manage
}

export async function fetchCrmSetup(organizationId?: number): Promise<CrmSetup> {
  const url = organizationId === undefined ? '/api/crm/setup' : `/api/admin/crm/orgs/${organizationId}`
  const { data } = await api.get<CrmSetup>(url)
  return data
}

function credentialsUrl(provider: string, organizationId?: number): string {
  const encoded = encodeURIComponent(provider)
  return organizationId === undefined ?
      `/api/crm/${encoded}/credentials`
    : `/api/admin/crm/orgs/${organizationId}/${encoded}/credentials`
}

export async function saveCrmToken(provider: string, token: string, organizationId?: number): Promise<void> {
  await api.put(credentialsUrl(provider, organizationId), { access_token: token }, { timeout: 30000 })
}

export async function removeCrmToken(provider: string, organizationId?: number): Promise<void> {
  await api.delete(credentialsUrl(provider, organizationId))
}

export async function fetchAdminOrganizations(): Promise<{ organization_id: number; name: string }[]> {
  const { data } = await api.get<{ organizations: { organization_id: number; name: string }[] }>('/api/admin/crm/orgs')
  return data.organizations
}

export async function fetchOrganizationUsers(organizationId: number): Promise<OrganizationUser[]> {
  const { data } = await api.get<{ users: OrganizationUser[] }>(`/api/admin/crm/orgs/${organizationId}/users`)
  return data.users
}

export async function setOrganizationAdmin(
  organizationId: number,
  userId: number,
  isOrgAdmin: boolean,
): Promise<OrganizationUser> {
  const { data } = await api.put<OrganizationUser>(`/api/admin/crm/orgs/${organizationId}/users/${userId}/admin`, {
    is_org_admin: isOrgAdmin,
  })
  return data
}

export async function pullCrmContacts(provider: string): Promise<CrmPullResult> {
  const { data } = await api.post<CrmPullResult>('/api/crm/pull', { provider }, { timeout: 65000 })
  return data
}
