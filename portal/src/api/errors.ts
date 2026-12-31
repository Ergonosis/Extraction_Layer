import { isAxiosError } from 'axios'

/** Short, user-safe copy for common API failure statuses. Never expose stack traces. */
const STATUS_MESSAGES: Record<number, string> = {
  400: 'That request was invalid. Check your input and try again.',
  401: 'Your session expired. Sign in again to continue.',
  403: 'You do not have permission to do that.',
  404: 'That action is not available. Refresh the page or restart the API.',
  429: 'Too many requests. Wait a moment and try again.',
  500: 'Something went wrong on the server. Try again later.',
  502: 'The service is temporarily unavailable. Try again later.',
  503: 'This integration is not configured or temporarily unavailable.',
}

function isSafeApiMessage(value: unknown): value is string {
  if (typeof value !== 'string') return false
  const trimmed = value.trim().replace(/^Request\s+req_[A-Za-z0-9]+:\s*/i, '')
  if (!trimmed || trimmed.length > 240) return false
  if (/traceback|exception|stack|sqlalchemy|psycopg|fernet|secret|token=/i.test(trimmed)) {
    return false
  }
  return true
}

function sanitizeApiMessage(value: string): string {
  return value.trim().replace(/^Request\s+req_[A-Za-z0-9]+:\s*/i, '')
}

/**
 * Map Axios / network failures to user-facing copy. Prefer short safe API `error`/`detail` strings when present;
 * otherwise fall back to fixed status messages.
 */
export function userFacingApiError(err: unknown, fallback: string): string {
  if (!isAxiosError(err)) return fallback

  if (!err.response) {
    return err.code === 'ETIMEDOUT' ?
        'The server took too long to respond. Try again.'
      : 'Could not reach the server. Check your connection and try again.'
  }

  const status = err.response.status
  const body = err.response.data as { error?: unknown; detail?: unknown } | undefined
  const apiDetail = body?.detail
  const apiError = body?.error

  if (isSafeApiMessage(apiDetail)) {
    return sanitizeApiMessage(apiDetail)
  }
  if (isSafeApiMessage(apiError)) {
    return sanitizeApiMessage(apiError)
  }

  return STATUS_MESSAGES[status] ?? fallback
}
