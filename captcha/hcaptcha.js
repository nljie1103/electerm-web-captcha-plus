import { isIP } from 'node:net'
import { EXPIRED, MISCONFIGURED, noAnswer, probeError, probeHttp, probeSignal, RATE_LIMITED, UNAVAILABLE, siteverifyAnswer } from './errors.js'
import { parseHostnames } from './hostnames.js'
import { vendorRequest } from './vendor-http.js'

const keyErrors = ['invalid-input-secret', 'missing-input-secret', 'sitekey-secret-mismatch', 'invalid-sitekey', 'not-using-dummy-passcode']
const siteverify = 'https://api.hcaptcha.com/siteverify'

export function createHCaptcha(env, request = vendorRequest) {
  const sitekey = env.HCAPTCHA_SITE_KEY
  const secret = env.HCAPTCHA_SECRET_KEY
  if (typeof sitekey !== 'string' || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(sitekey)
    || /^[123]0000000-ffff-ffff-ffff-00000000000[123]$/.test(sitekey)
    || typeof secret !== 'string' || secret.length < 20 || secret.length > 256
    || /[^A-Za-z0-9_-]/.test(secret) || /^(?:0x)?0+$/.test(secret)) throw new TypeError('Invalid hCaptcha configuration')
  parseHostnames(env.HCAPTCHA_HOSTNAME)
  return Object.freeze({
    publicConfig: { provider: 'hcaptcha', sitekey },
    warm: () => request.warm?.(siteverify),
    // Health: siteverify with a token that cannot be valid (documented
    // invalid-input-response); secret and site key errors are configuration.
    async probe({ signal } = {}) {
      try {
        const response = await request(siteverify, {
          method: 'POST',
          body: new URLSearchParams({ secret, response: 'health-probe-invalid', sitekey }),
          redirect: 'error',
          signal: probeSignal(signal)
        })
        const http = probeHttp(response)
        if (http) return http
        const answer = await siteverifyAnswer(response)
        if (!answer) return { result: 'inconclusive', code: response.ok ? 'unexpected-answer' : 'http-' + response.status }
        const errors = answer['error-codes'] || []
        if (errors.some(e => keyErrors.includes(e))) return { result: 'config', code: 'keys' }
        return errors.includes('invalid-input-response') ? { result: 'ok' } : { result: 'inconclusive', code: 'unexpected-answer' }
      } catch (e) { return probeError(e) }
    },
    // hCaptcha returns a hostname too, but documents it as derived from the
    // browser and not fit for authentication; which hostnames may use the
    // site key is decided by its own domain allowlist.
    async verify(proof, ip, _challengeId, diagnose = () => {}, { observe = () => {} } = {}) {
      if (!proof || typeof proof !== 'object' || Array.isArray(proof)
        || Object.keys(proof).length !== 1 || !Object.hasOwn(proof, 'token')
        || typeof proof.token !== 'string' || !proof.token || proof.token.length > 4096) return false
      try {
        const body = new URLSearchParams({ secret, response: proof.token, sitekey })
        if (isIP(ip)) body.set('remoteip', ip)
        const response = await request(siteverify, {
          method: 'POST',
          body,
          redirect: 'error',
          signal: AbortSignal.timeout(8000)
        })
        const result = await siteverifyAnswer(response)
        if (!result) {
          const [code, outcome] = response.status === 429 ? [RATE_LIMITED, 'rate-limited'] : response.status >= 500 ? [UNAVAILABLE, 'service-error'] : [null, 'unexpected']
          if (code) diagnose(code)
          observe(outcome)
          return false
        }
        if (result?.success === true) {
          observe('verified')
          return true
        }
        const errors = Array.isArray(result?.['error-codes']) ? result['error-codes'] : []
        const [code, outcome] = errors.some(e => keyErrors.includes(e))
          ? [MISCONFIGURED, 'config']
          : errors.some(e => ['expired-input-response', 'already-seen-response', 'invalid-or-already-seen-response'].includes(e)) ? [EXPIRED, 'expired'] : [null, 'refused']
        if (code) diagnose(code)
        observe(outcome)
        return false
      } catch (e) {
        diagnose(UNAVAILABLE)
        observe(noAnswer(e))
        return false
      }
    }
  })
}
