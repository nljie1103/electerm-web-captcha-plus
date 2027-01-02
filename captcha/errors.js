// A provider that could not answer at all (network, timeout, 5xx, a stopped
// runtime), as opposed to a verification it answered with "no". Only the
// health monitor's own probes may turn this into a confirmed outage; for a
// login request it is still a failure (fail closed).
export class ProviderUnavailable extends Error {
  constructor(provider, code = 'unavailable') {
    super(provider + ' unavailable')
    this.name = 'ProviderUnavailable'
    this.provider = provider
    this.code = code
  }
}

// The code an adapter's verify() reports to its caller (diagnose) when the
// provider gave no answer: the proof is still refused, but the visitor
// is not told that the answer was wrong.
export const UNAVAILABLE = 'captcha-unavailable'
// The provider answered, and why it refused is documented: its rate limit,
// this server's credentials, or a proof that is too old or already used.
export const RATE_LIMITED = 'captcha-rate-limited'
export const MISCONFIGURED = 'captcha-config'
export const EXPIRED = 'captcha-expired'
// The provider lets everybody through during an incident of its own and says
// so: nobody was verified (GeeTest v4, reason "bypass status").
export const BYPASSED = 'captcha-bypassed'

/**
 * The answer of a siteverify API (Cloudflare, hCaptcha), or null when there is
 * none. Cloudflare sends the reason it cannot verify a request, such as a
 * secret it does not know (invalid-input-secret), with HTTP 400 in the body of
 * an ordinary answer. Any other body with such a status says nothing.
 */
export async function siteverifyAnswer(response) {
  if (response.ok) return response.json()
  if (response.status !== 400) return null
  try {
    const answer = await response.json()
    const codes = answer?.['error-codes']
    return answer?.success === false && Array.isArray(codes) && codes.length && codes.every(code => typeof code === 'string') ? answer : null
  } catch { return null }
}

// What a probe sees in an HTTP answer from a verification API.
export function probeHttp(response) {
  if (response.status === 429) return { result: 'rate-limited', code: 'http-429' }
  if (response.status >= 500) return { result: 'unavailable', code: 'http-' + response.status }
  return null
}

export function probeError(e) {
  // Something answered, but not the service in its documented form (a filter in
  // the network, for example): no evidence of anything.
  if (e instanceof SyntaxError) return { result: 'inconclusive', code: 'unexpected-answer' }
  return { result: 'unavailable', code: e?.name === 'TimeoutError' || e?.name === 'AbortError' ? 'timeout' : 'network' }
}

/** How a request without an answer ended (captcha/outcomes.js). */
export function noAnswer(e) {
  if (e instanceof SyntaxError) return 'unexpected'
  return ['TimeoutError', 'AbortError'].includes(e?.name) || e?.code === 'ETIMEDOUT' ? 'timeout' : 'network'
}

export const probeSignal = signal => signal ? AbortSignal.any([signal, AbortSignal.timeout(8000)]) : AbortSignal.timeout(8000)
