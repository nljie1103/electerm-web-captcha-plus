import { isIP } from 'node:net'
import { noAnswer, probeError, probeHttp, probeSignal } from './errors.js'
import { validHostnames } from './hostnames.js'
import { vendorRequest } from './vendor-http.js'

const api = 'https://recaptchaenterprise.googleapis.com'

const action = 'LOGIN'
// What a refusal is filed under (captcha/outcomes.js).
const outcomes = { 'configuration': 'config', 'rate-limited': 'rate-limited', 'service-unavailable': 'service-error', 'token-expired': 'expired', 'hostname-mismatch': 'hostname' }
const key = value => typeof value === 'string' && value.length >= 20 && value.length <= 128 && !/[^A-Za-z0-9_-]/.test(value)
export function createRecaptcha(env, request = vendorRequest) {
  const project = env.RECAPTCHA_PROJECT_ID
  const sitekey = env.RECAPTCHA_SITE_KEY
  const apiKey = env.RECAPTCHA_API_KEY
  const hostnames = validHostnames(env.RECAPTCHA_HOSTNAME)
  const threshold = env.RECAPTCHA_MIN_SCORE || '0.5'
  if (typeof project !== 'string' || project.length < 6 || project.length > 30
    || !/^[a-z][a-z0-9-]*[a-z0-9]$/.test(project) || /[^a-z0-9-]/.test(project)
    || !key(sitekey) || sitekey === '6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI'
    || !key(apiKey) || !hostnames.length
    || typeof threshold !== 'string' || !/^(?:0\.[1-9]|1(?:\.0)?)$/.test(threshold)
    || /[^0-9.]/.test(threshold)) throw new TypeError('Invalid reCAPTCHA configuration')
  return Object.freeze({
    publicConfig: Object.freeze({ provider: 'recaptcha', sitekey }),
    warm: () => request.warm?.(api),
    // Health: an assessment of a token that cannot be valid. The service
    // answers it with tokenProperties.valid false; credential and project
    // errors are configuration. (Assessments may be billed: the monitor
    // probes commercial providers only for failover, at most every 5 min.)
    async probe({ signal } = {}) {
      try {
        const response = await request(api + '/v1/projects/' + project + '/assessments', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'x-goog-api-key': apiKey },
          body: JSON.stringify({ event: { token: 'health-probe-invalid', siteKey: sitekey } }),
          redirect: 'error',
          signal: probeSignal(signal)
        })
        const http = probeHttp(response)
        if (http) return http
        if ([401, 403, 404].includes(response.status)) return { result: 'config', code: 'http-' + response.status }
        if (!response.ok) return { result: 'inconclusive', code: 'http-' + response.status }
        const result = await response.json()
        return result?.tokenProperties?.valid === false ? { result: 'ok' } : { result: 'inconclusive', code: 'unexpected-answer' }
      } catch (e) { return probeError(e) }
    },
    async verify(proof, ip, _challengeId, diagnose = () => {}, { hostname, confirm, observe = () => {} } = {}) {
      const reject = (reason, outcome = outcomes[reason] || 'refused') => {
        console.warn('[reCAPTCHA] assessment rejected:', reason)
        diagnose('recaptcha-' + reason)
        observe(outcome)
        return false
      }
      if (!proof || typeof proof !== 'object' || Array.isArray(proof)
        || Object.keys(proof).length !== 1 || !Object.hasOwn(proof, 'token')
        || typeof proof.token !== 'string' || !proof.token || proof.token.length > 4096) return reject('token-invalid')
      const event = { token: proof.token, siteKey: sitekey }
      if (isIP(ip)) event.userIpAddress = ip
      try {
        const response = await request(api + '/v1/projects/' + project + '/assessments', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'x-goog-api-key': apiKey },
          body: JSON.stringify({ event }),
          redirect: 'error',
          signal: AbortSignal.timeout(8000)
        })
        if (!response.ok) {
          console.warn('[reCAPTCHA] assessment HTTP', response.status)
          return reject([400, 401, 403, 404].includes(response.status) ? 'configuration' : response.status === 429 ? 'rate-limited' : 'service-unavailable')
        }
        const result = await response.json()
        const score = result?.riskAnalysis?.score
        let reason
        const token = result?.tokenProperties
        // Documented invalidReason values; any other is only "invalid".
        if (token?.valid !== true) reason = ['EXPIRED', 'DUPE'].includes(token?.invalidReason) ? 'token-expired' : 'token-invalid'
        else if (!hostnames.includes(token.hostname) || (hostname !== undefined && token.hostname !== hostname)) reason = 'hostname-mismatch'
        else if (token.action !== undefined && token.action !== '' && token.action !== action) reason = 'action-mismatch'
        else if (!(typeof score === 'number' && Number.isFinite(score) && score >= Number(threshold) && score <= 1)) reason = 'risk-score-rejected'
        if (reason) return reject(reason)
        confirm?.(token.hostname)
        observe('verified')
        return true
      } catch (e) {
        console.warn('[reCAPTCHA] assessment network or response error')
        return reject('service-unavailable', noAnswer(e))
      }
    }
  })
}
