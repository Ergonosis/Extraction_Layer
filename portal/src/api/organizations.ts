import { api, clearCsrfToken, ensureCsrfToken } from './client'

export type InvitationRole = 'member' | 'org_admin'

export type Invitation = {
  id: number
  email: string
  role: InvitationRole
  status: 'pending' | 'accepted' | 'revoked' | 'expired'
  delivery_status: 'pending' | 'sent' | 'captured' | 'failed'
  created_at: string
  expires_at: string
  dev_invitation_link?: string
}

export type Member = {
  id: number
  email: string
  display_name: string
  is_org_admin: boolean
  last_login: string | null
}

export type Members = { users: Member[]; invitations: Invitation[] }

export type CreatedOrganization = {
  organization: { organization_id: number; name: string; ms_tenant_id: string }
  invitation: Invitation
}

const EMAIL_TIMEOUT = { timeout: 30000 }

function base(organizationId?: number): string {
  return organizationId === undefined ? '/api/organization' : `/api/admin/organizations/${organizationId}`
}

export async function createOrganization(body: {
  name: string
  ms_tenant_id: string
  admin_email: string
}): Promise<CreatedOrganization> {
  const { data } = await api.post<CreatedOrganization>('/api/admin/organizations', body, EMAIL_TIMEOUT)
  return data
}

export async function fetchMembers(organizationId?: number): Promise<Members> {
  const { data } = await api.get<Members>(`${base(organizationId)}/members`)
  return data
}

export async function inviteMember(email: string, role: InvitationRole, organizationId?: number): Promise<Invitation> {
  const { data } = await api.post<Invitation>(`${base(organizationId)}/invitations`, { email, role }, EMAIL_TIMEOUT)
  return data
}

export async function resendInvitation(id: number, organizationId?: number): Promise<Invitation> {
  const { data } = await api.post<Invitation>(`${base(organizationId)}/invitations/${id}/resend`, {}, EMAIL_TIMEOUT)
  return data
}

export async function revokeInvitation(id: number, organizationId?: number): Promise<void> {
  await api.delete(`${base(organizationId)}/invitations/${id}`)
}

export async function removeMember(id: number, organizationId?: number): Promise<void> {
  await api.delete(`${base(organizationId)}/members/${id}`)
}

export async function startInvitationLogin(token: string): Promise<void> {
  clearCsrfToken()
  await ensureCsrfToken(api, true)
  const { data } = await api.post<{ authorization_url: string }>('/api/auth/invitation', { token })
  window.location.assign(data.authorization_url)
}
