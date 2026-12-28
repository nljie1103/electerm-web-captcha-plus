// Shared administrator/member login state rules. Server verification remains authoritative.
export function canRefreshVerification({ loading, busy, retrySeconds, loadFailed, failed, challenge }) {
  return !loading && !busy && retrySeconds === 0 && (loadFailed || failed || !challenge)
}
export function mfaExpiresAt(expiresInMs, now = Date.now()) {
  const ttl = Number.isFinite(expiresInMs) ? Math.max(0, Math.min(300000, expiresInMs)) : 300000
  return now + ttl
}
export function loginServiceError(code) {
  const messages = {
    'email-unavailable': 'emailUnavailable',
    'audit-unavailable': 'auditUnavailable',
    'extension-unavailable': 'extensionUnavailable',
    // The rate limiting engine's bounded queue is full or the server is
    // overloaded (limits/outcomes.js).
    'server-busy': 'serverBusy'
  }
  return Object.hasOwn(messages, code) ? messages[code] : 'serviceUnavailable'
}
