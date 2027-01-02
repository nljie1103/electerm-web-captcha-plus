import { randomUUID } from 'node:crypto'
import { isIP } from 'node:net'
import { RATE_LIMITED, noAnswer, probeError, probeHttp, probeSignal, siteverifyAnswer } from './errors.js'
import { validHostnames } from './hostnames.js'
import { vendorRequest } from './vendor-http.js'

const siteverify = 'https://challenges.cloudflare.com/turnstile/v0/siteverify'

const action = 'login'
const validKey = key => typeof key === 'string' && key.length >= 10 && key.length <= 256 && !/[^A-Za-z0-9_-]/.test(key)

export function createTurnstile(env, request = vendorRequest) {
  const sitekey = env.TURNSTILE_SITE_KEY
  const secret = env.TURNSTILE_SECRET_KEY
  const hostnames = validHostnames(env.TURNSTILE_HOSTNAME)
  // Official dummy keys deliberately do not enforce real hostname/action/cdata.
  // Never allow them to be configured as live login protection.
  if (!validKey(sitekey) || !validKey(secret) || !hostnames.length
    || /^[123]x0{10,}/.test(sitekey) || /^[123]x0{10,}/.test(secret)) throw new TypeError('Invalid Turnstile configuration')
  return Object.freeze({
    publicConfig: Object.freeze({ provider: 'turnstile', sitekey, action }),
    warm: () => request.warm?.(siteverify),
    // Health: siteverify with a token that cannot be valid. A reachable,
    // correctly configured service answers invalid-input-response.
    async probe({ signal } = {}) {
      try {
        const response = await request(siteverify, {
          method: 'POST',
          body: new URLSearchParams({ secret, response: 'health-probe-invalid' }),
          redirect: 'error',
          signal: probeSignal(signal)
        })
        const http = probeHttp(response)
        if (http) return http
        const answer = await siteverifyAnswer(response)
        if (!answer) return { result: 'inconclusive', code: response.ok ? 'unexpected-answer' : 'http-' + response.status }
        const errors = answer['error-codes'] || []
        if (errors.includes('invalid-input-secret') || errors.includes('missing-input-secret')) return { result: 'config', code: 'secret' }
        if (errors.includes('internal-error')) return { result: 'unavailable', code: 'internal-error' }
        return errors.includes('invalid-input-response') ? { result: 'ok' } : { result: 'inconclusive', code: 'unexpected-answer' }
      } catch (e) { return probeError(e) }
    },
    // hostname: where the visitor is signing in. The token must have been
    // issued on exactly that hostname, and it must be one of the configured.
    async verify(proof, peerIp, challengeId, diagnose = () => {}, { hostname, confirm, observe = () => {} } = {}) {
      const reject = (category, reason, outcome = 'refused') => {
        // Fixed categories only. Never log a token, secret, raw response or IP.
        console.warn('[Turnstile] assessment rejected:', reason)
        diagnose(category)
        observe(outcome)
        return false
      }
      if (!proof || typeof proof !== 'object' || Array.isArray(proof)
        || Object.keys(proof).length !== 1 || !Object.hasOwn(proof, 'token')
        || typeof proof.token !== 'string' || !proof.token || proof.token.length > 2048
        || !/^[a-f0-9]{64}$/.test(challengeId || '')) return reject('turnstile-rejected', 'invalid-proof')
      try {
        // With this key Cloudflare answers a repeated request for the same
        // token with the first request's verdict ("idempotency_key").
        const body = new URLSearchParams({ secret, response: proof.token, idempotency_key: randomUUID() })
        if (isIP(peerIp)) body.set('remoteip', peerIp)
        const response = await request(siteverify, {
          method: 'POST',
          body,
          redirect: 'error',
          idempotent: true,
          signal: AbortSignal.timeout(8000)
        })
        if (response.status === 429) return reject(RATE_LIMITED, 'siteverify-rate-limited', 'rate-limited')
        const result = await siteverifyAnswer(response)
        if (!result && !response.ok) return reject('turnstile-service-unavailable', 'siteverify-http', response.status >= 500 ? 'service-error' : 'unexpected')
        if (result?.success !== true) {
          const errors = Array.isArray(result?.['error-codes']) ? result['error-codes'] : []
          if (errors.includes('timeout-or-duplicate')) return reject('turnstile-expired', 'timeout-or-duplicate', 'expired')
          if (errors.includes('invalid-input-secret') || errors.includes('missing-input-secret')) return reject('turnstile-config', 'secret-config', 'config')
          if (errors.includes('internal-error')) return reject('turnstile-service-unavailable', 'internal-error', 'service-error')
          return reject('turnstile-rejected', 'siteverify-denied')
        }
        if (!hostnames.includes(result.hostname) || (hostname !== undefined && result.hostname !== hostname)) return reject('turnstile-hostname', 'hostname-mismatch', 'hostname')
        if (result.action !== action || result.cdata !== challengeId) return reject('turnstile-rejected', 'binding-mismatch')
        confirm?.(result.hostname)
        observe('verified')
        return true
      } catch (e) { return reject('turnstile-service-unavailable', 'network-or-response', noAnswer(e)) }
    }
  })
}
