// Internal result classes of the protection layer (docs/rate-limiting.md,
// "Result classification"). None of them is a provider failure: the health
// monitor and the failover engine never see them, so no limit can cause a
// switch to a weaker CAPTCHA.
export const RATE_LIMITED = 'RATE_LIMITED'
export const CONCURRENCY_LIMITED = 'CONCURRENCY_LIMITED'
export const RESOURCE_BUDGET_EXHAUSTED = 'RESOURCE_BUDGET_EXHAUSTED'
export const QUEUE_FULL = 'QUEUE_FULL'
export const LOCAL_OVERLOAD = 'LOCAL_OVERLOAD'
export const CANCELLED = 'CANCELLED'
// Classes of the provider layer, listed for completeness: only
// PROVIDER_UNAVAILABLE, confirmed by the health monitor's own probes, may
// lead to authorized failover.
export const PROVIDER_UNAVAILABLE = 'PROVIDER_UNAVAILABLE'
export const CONFIG_ERROR = 'CONFIG_ERROR'
export const UNKNOWN_ERROR = 'UNKNOWN_ERROR'

export const protectionOutcomes = Object.freeze([RATE_LIMITED, CONCURRENCY_LIMITED, RESOURCE_BUDGET_EXHAUSTED, QUEUE_FULL, LOCAL_OVERLOAD, CANCELLED])

// Rejection reasons counted by the statistics (and shown in the console).
export const rejectionReasons = Object.freeze([
  'ip',
  'session',
  'account',
  'global',
  'provider',
  'concurrency',
  'render-budget',
  'queue',
  'overload',
  'login-backoff',
  'ip-ban'
])

// The HTTP answer for a rejection: 429 for limits, 503 for genuine capacity
// exhaustion. Retry-After is whole seconds, at least 1.
export function httpAnswer(outcome, retryMs) {
  const retryAfter = Math.max(1, Math.min(3600, Math.ceil((Number.isFinite(retryMs) ? retryMs : 60_000) / 1000)))
  if (outcome === QUEUE_FULL || outcome === LOCAL_OVERLOAD) return { status: 503, error: 'server-busy', retryAfter }
  return { status: 429, error: 'rate-limited', retryAfter }
}
