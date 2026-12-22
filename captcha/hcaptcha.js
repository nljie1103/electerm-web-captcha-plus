import { isIP } from 'node:net'
import { probeError, probeHttp, probeSignal } from './errors.js'

export function createHCaptcha(env, request = globalThis.fetch) {
  const sitekey = env.HCAPTCHA_SITE_KEY
  const secret = env.HCAPTCHA_SECRET_KEY
  if (typeof sitekey !== 'string' || !/^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/.test(sitekey)
    || /^[123]0000000-ffff-ffff-ffff-00000000000[123]$/.test(sitekey)
    || typeof secret !== 'string' || secret.length < 20 || secret.length > 256
    || /[^A-Za-z0-9_-]/.test(secret) || /^(?:0x)?0+$/.test(secret)) throw new TypeError('Invalid hCaptcha configuration')
  return Object.freeze({
    publicConfig: { provider: 'hcaptcha', sitekey },
    // Health: siteverify with a token that cannot be valid (documented
    // invalid-input-response); secret and site key errors are configuration.
    async probe({ signal } = {}) {
      try {
        const response = await request('https://api.hcaptcha.com/siteverify', {
          method: 'POST',
          body: new URLSearchParams({ secret, response: 'health-probe-invalid', sitekey }),
          redirect: 'error',
          signal: probeSignal(signal)
        })
        const http = probeHttp(response)
        if (http) return http
        if (!response.ok) return { result: 'inconclusive', code: 'http-' + response.status }
        const errors = (await response.json())?.['error-codes'] || []
        if (errors.some(e => ['invalid-input-secret', 'missing-input-secret', 'sitekey-secret-mismatch', 'invalid-sitekey'].includes(e))) return { result: 'config', code: 'keys' }
        return errors.includes('invalid-input-response') ? { result: 'ok' } : { result: 'inconclusive', code: 'unexpected-answer' }
      } catch (e) { return probeError(e) }
    },
    async verify(proof, ip) {
      if (!proof || typeof proof !== 'object' || Array.isArray(proof)
        || Object.keys(proof).length !== 1 || !Object.hasOwn(proof, 'token')
        || typeof proof.token !== 'string' || !proof.token || proof.token.length > 4096) return false
      try {
        const body = new URLSearchParams({ secret, response: proof.token, sitekey })
        if (isIP(ip)) body.set('remoteip', ip)
        const response = await request('https://api.hcaptcha.com/siteverify', {
          method: 'POST',
          body,
          redirect: 'error',
          signal: AbortSignal.timeout(8000)
        })
        return response.ok && (await response.json())?.success === true
      } catch { return false }
    }
  })
}
