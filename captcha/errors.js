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

// What a probe sees in an HTTP answer from a verification API.
export function probeHttp(response) {
  if (response.status === 429) return { result: 'rate-limited', code: 'http-429' }
  if (response.status >= 500) return { result: 'unavailable', code: 'http-' + response.status }
  return null
}

export function probeError(e) {
  return { result: 'unavailable', code: e?.name === 'TimeoutError' || e?.name === 'AbortError' ? 'timeout' : 'network' }
}

export const probeSignal = signal => signal ? AbortSignal.any([signal, AbortSignal.timeout(8000)]) : AbortSignal.timeout(8000)
