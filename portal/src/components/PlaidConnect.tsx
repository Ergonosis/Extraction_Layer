import { useCallback, useEffect, useRef, useState } from 'react'
import { type PlaidLinkOnSuccess, usePlaidLink } from 'react-plaid-link'

import { userFacingApiError } from '../api/errors'
import type { Integration, PlaidCard } from '../api/integrations'
import { plaidCancel, plaidConnect, plaidDisconnect, plaidExchange, plaidExport, plaidStatus } from '../api/plaid'
import { useToast } from '../context/ToastContext'
import { ConfirmDialog } from './ConfirmDialog'

type Props = { integration: Integration; onUpdated: (next: Integration) => void }

/** An open Link flow. cardId is null when adding a new card. */
type LinkFlow = { token: string; cardId: string | null }

const CARD_STATUS_LABELS: Record<string, string> = {
  connected: 'Connected',
  reauth_required: 'Reauth required',
  error: 'Error',
}

function cardName(card: PlaidCard): string {
  return card.institution_name || 'Bank connection'
}

function shortSummary(summary: string): string {
  const accounts = summary.split(', ')
  if (accounts.length <= 3) return summary
  return `${accounts.slice(0, 2).join(', ')} and ${accounts.length - 2} more`
}

/**
 * Keeps usePlaidLink mounted for one link_token. Does NOT auto-open — React StrictMode remounts destroy handlers, which
 * races auto-open and leaves the UI stuck. Opening from a click is reliable.
 */
function PlaidLinkControls({
  token,
  onSuccess,
  onExit,
  disabled,
}: {
  token: string
  onSuccess: PlaidLinkOnSuccess
  onExit: () => void
  disabled: boolean
}) {
  const { open, ready, error } = usePlaidLink({ token, onSuccess, onExit })

  return (
    <>
      <button type='button' className='btn-primary' disabled={disabled || !ready} onClick={() => open()}>
        {!ready ? 'Loading Plaid…' : 'Continue to Plaid'}
      </button>
      {error && (
        <p className='plaid-connect-error'>
          Could not load Plaid Link. Check network access to cdn.plaid.com and try again.
        </p>
      )}
    </>
  )
}

export function PlaidConnect({ integration, onUpdated }: Props) {
  const { pushToast } = useToast()
  const [flow, setFlow] = useState<LinkFlow | null>(null)
  const [busy, setBusy] = useState(false)
  const [extractingId, setExtractingId] = useState<string | null>(null)
  const [confirmCard, setConfirmCard] = useState<PlaidCard | null>(null)
  const succeededRef = useRef(false)
  const clearedStuckRef = useRef(false)

  const cards = integration.cards ?? []
  const isConnecting = integration.status === 'connecting' && cards.length === 0

  const cancelFlow = useCallback(async () => {
    setFlow(null)
    setBusy(false)
    try {
      const { integration: next } = await plaidCancel()
      onUpdated(next)
    } catch {
      // Best-effort.
    }
  }, [onUpdated])

  // Clear abandoned connecting on load (no active token in this session).
  useEffect(() => {
    if (clearedStuckRef.current) return
    if (!isConnecting || flow || busy) return

    clearedStuckRef.current = true
    void (async () => {
      try {
        const { integration: next } = await plaidCancel()
        onUpdated(next)
      } catch {
        // Best-effort.
      }
    })()
  }, [busy, flow, isConnecting, onUpdated])

  const repairId = flow?.cardId ?? null

  const onSuccess = useCallback<PlaidLinkOnSuccess>(
    publicToken => {
      void (async () => {
        succeededRef.current = true
        setBusy(true)
        try {
          if (repairId) {
            // Update mode keeps the existing token; only the health needs refreshing.
            const { integration: next } = await plaidStatus()
            onUpdated(next)
            const card = next.cards?.find(c => c.card_id === repairId)
            pushToast(
              card?.status === 'connected' ?
                { kind: 'success', message: 'Plaid reconnected.' }
              : { kind: 'error', message: 'Plaid still reports a problem with this card.' },
            )
          } else {
            if (!publicToken) {
              pushToast({ kind: 'error', message: 'Plaid did not return a public token.' })
              await cancelFlow()
              return
            }
            const { integration: next } = await plaidExchange(publicToken)
            onUpdated(next)
            pushToast({ kind: 'success', message: 'Plaid connected.' })
          }
          setFlow(null)
        } catch (err) {
          pushToast({ kind: 'error', message: userFacingApiError(err, 'Could not finish Plaid connection.') })
          await cancelFlow()
        } finally {
          setBusy(false)
        }
      })()
    },
    [cancelFlow, onUpdated, pushToast, repairId],
  )

  const onLinkExit = useCallback(() => {
    if (succeededRef.current) return
    void cancelFlow()
  }, [cancelFlow])

  const beginLink = async (cardId: string | null) => {
    setBusy(true)
    succeededRef.current = false
    clearedStuckRef.current = true
    setFlow(null)
    try {
      const { link_token, integration: next } = await plaidConnect(cardId ?? undefined)
      onUpdated(next)
      setFlow({ token: link_token, cardId })
      setBusy(false)
    } catch (err) {
      pushToast({
        kind: 'error',
        message: userFacingApiError(err, cardId ? 'Could not reconnect Plaid.' : 'Could not start Plaid Link.'),
      })
      await cancelFlow()
    }
  }

  const onDisconnectConfirmed = async () => {
    if (!confirmCard) return
    setBusy(true)
    try {
      const { integration: next } = await plaidDisconnect(confirmCard.card_id)
      onUpdated(next)
      setConfirmCard(null)
      pushToast({ kind: 'success', message: 'Plaid disconnected.' })
    } catch (err) {
      pushToast({ kind: 'error', message: userFacingApiError(err, 'Could not disconnect Plaid.') })
    } finally {
      setBusy(false)
    }
  }

  const onExtract = async (cardId: string) => {
    setExtractingId(cardId)
    try {
      const { filename, export: payload } = await plaidExport({ card_id: cardId, window_days: 90 })
      const detail =
        payload && typeof payload === 'object' && Array.isArray((payload as { transactions?: unknown }).transactions) ?
          `${filename} (${(payload as { transactions: unknown[] }).transactions.length} transactions)`
        : filename
      pushToast({ kind: 'success', message: `Plaid extract ready: ${detail}` })
    } catch (err) {
      pushToast({ kind: 'error', message: userFacingApiError(err, 'Could not extract Plaid data.') })
    } finally {
      setExtractingId(null)
    }
  }

  const onCopy = async (cardId: string) => {
    try {
      await navigator.clipboard.writeText(cardId)
      pushToast({ kind: 'success', message: 'Card ID copied.' })
    } catch {
      pushToast({ kind: 'error', message: 'Could not copy the card ID. Select it to copy it manually.' })
    }
  }

  const actionsLocked = busy || extractingId !== null || flow !== null

  const flowControls = flow && (
    <div className='integration-card-actions'>
      <PlaidLinkControls
        key={flow.token}
        token={flow.token}
        onSuccess={onSuccess}
        onExit={onLinkExit}
        disabled={busy}
      />
      <button type='button' className='btn-secondary' disabled={busy} onClick={() => void cancelFlow()}>
        Cancel
      </button>
    </div>
  )

  return (
    <div className='plaid-connect'>
      {cards.length > 0 && (
        <ul className='plaid-card-list'>
          {cards.map(card => {
            const healthy = card.status === 'connected'
            const name = cardName(card)
            return (
              <li key={card.card_id} className='plaid-card' aria-label={name}>
                <div className='plaid-card-header'>
                  <strong>{name}</strong>
                  <span className={`status-badge status-${card.status}`}>
                    {CARD_STATUS_LABELS[card.status] || card.status}
                  </span>
                </div>
                {card.account_summary && (
                  <p className='plaid-card-accounts' title={card.account_summary}>
                    {shortSummary(card.account_summary)}
                  </p>
                )}
                {card.connected_at && (
                  <p className='integration-muted'>Connected {new Date(card.connected_at).toLocaleString()}</p>
                )}
                <div className='plaid-card-id'>
                  <span>Card ID</span>
                  <code title={card.card_id}>{card.card_id}</code>
                  <button
                    type='button'
                    className='plaid-card-copy'
                    aria-label={`Copy card ID for ${name}`}
                    onClick={() => void onCopy(card.card_id)}
                  >
                    Copy
                  </button>
                </div>
                {!healthy && (
                  <p className='integration-health-warn' role='status'>
                    Connection health check failed. Reconnect to restore access, or disconnect to remove stored
                    credentials.
                  </p>
                )}
                {repairId === card.card_id ?
                  flowControls
                : <div className='integration-card-actions'>
                    {healthy && (
                      <button
                        type='button'
                        className='btn-primary'
                        disabled={actionsLocked}
                        onClick={() => void onExtract(card.card_id)}
                      >
                        {extractingId === card.card_id ? 'Extracting…' : 'Extract'}
                      </button>
                    )}
                    <button
                      type='button'
                      className={healthy ? 'btn-secondary' : 'btn-primary'}
                      disabled={actionsLocked}
                      onClick={() => void beginLink(card.card_id)}
                    >
                      Reconnect
                    </button>
                    <button
                      type='button'
                      className='btn-danger'
                      disabled={actionsLocked}
                      onClick={() => setConfirmCard(card)}
                    >
                      Disconnect
                    </button>
                  </div>
                }
              </li>
            )
          })}
        </ul>
      )}

      {flow && !repairId ?
        flowControls
      : <div className='integration-card-actions'>
          <button
            type='button'
            className={cards.length > 0 ? 'btn-secondary' : 'btn-primary'}
            disabled={actionsLocked}
            onClick={() => void beginLink(null)}
          >
            {busy ?
              'Working…'
            : cards.length > 0 ?
              'Add another card'
            : isConnecting ?
              'Try again'
            : 'Connect'}
          </button>
          {isConnecting && (
            <button type='button' className='btn-secondary' disabled={actionsLocked} onClick={() => void cancelFlow()}>
              Cancel
            </button>
          )}
        </div>
      }

      <ConfirmDialog
        open={confirmCard !== null}
        title={confirmCard ? `Disconnect ${cardName(confirmCard)}?` : 'Disconnect Plaid?'}
        message='This removes this stored bank link. Your other cards stay connected. You can add it again later.'
        confirmLabel='Disconnect'
        busy={busy}
        onCancel={() => {
          if (!busy) setConfirmCard(null)
        }}
        onConfirm={() => void onDisconnectConfirmed()}
      />
    </div>
  )
}
