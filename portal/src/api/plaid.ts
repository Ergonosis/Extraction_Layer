import { api } from './client'
import type { Integration } from './integrations'

// These calls reach Plaid and Secret Manager, possibly for several cards.
const SLOW_TIMEOUT_MS = 30000

export type PlaidConnectResponse = { link_token: string; expiration?: string; integration: Integration }

export type PlaidIntegrationResponse = { integration: Integration }

/** Start linking a new card, or repair an existing one when cardId is given. */
export async function plaidConnect(cardId?: string): Promise<PlaidConnectResponse> {
  const { data } = await api.post<PlaidConnectResponse>('/api/plaid/connect', cardId ? { card_id: cardId } : undefined)
  return data
}

export async function plaidExchange(publicToken: string): Promise<PlaidIntegrationResponse> {
  const { data } = await api.post<PlaidIntegrationResponse>(
    '/api/plaid/exchange',
    { public_token: publicToken },
    { timeout: SLOW_TIMEOUT_MS },
  )
  return data
}

export async function plaidDisconnect(cardId: string): Promise<PlaidIntegrationResponse> {
  const { data } = await api.post<PlaidIntegrationResponse>('/api/plaid/disconnect', { card_id: cardId })
  return data
}

/** Abandon in-progress Link; clears stuck `connecting` without wiping credentials. */
export async function plaidCancel(): Promise<PlaidIntegrationResponse> {
  const { data } = await api.post<PlaidIntegrationResponse>('/api/plaid/cancel')
  return data
}

export async function plaidStatus(): Promise<PlaidIntegrationResponse> {
  const { data } = await api.get<PlaidIntegrationResponse>('/api/plaid/status', { timeout: SLOW_TIMEOUT_MS })
  return data
}

export type PlaidExportResponse = { filename: string; item_id: string; export: unknown; integration: Integration }

export async function plaidExport(body?: {
  card_id?: string
  window_days?: number
  start_date?: string
  end_date?: string
  account_filter?: string
}): Promise<PlaidExportResponse> {
  const { data } = await api.post<PlaidExportResponse>('/api/plaid/export', body ?? {})
  return data
}
