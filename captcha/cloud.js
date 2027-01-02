import { createHmac } from 'node:crypto'
import { isIP } from 'node:net'
import { BYPASSED, EXPIRED, MISCONFIGURED, noAnswer, RATE_LIMITED, UNAVAILABLE } from './errors.js'
import { parseHostnames } from './hostnames.js'
import { geetestValidate, reachability, tencentHosts } from './reachability.js'
import { vendorAgent, vendorRequest } from './vendor-http.js'

const nonempty = (value, max = 4096) => typeof value === 'string' && value.length > 0 && value.length <= max && !Array.from(value).some(char => char.charCodeAt(0) <= 32 || char.charCodeAt(0) === 127)
const objectProof = proof => proof && typeof proof === 'object' && !Array.isArray(proof)
export function validateTencentConfig(config) {
  const { TENCENT_APP_ID: id, TENCENT_APP_SECRET: appSecret, TENCENT_SECRET_ID: secretId, TENCENT_SECRET_KEY: secretKey } = config
  if (typeof id !== 'string' || id.length > 15 || !id || /[^0-9]/.test(id) || !Number.isSafeInteger(Number(id)) || +id < 1
    || ![appSecret, secretId, secretKey].every(value => nonempty(value, 256))) throw new TypeError('Invalid Tencent CAPTCHA configuration')
  const region = config.TENCENT_REGION ?? 'cn'
  if (!['cn', 'intl'].includes(region)) throw new TypeError('Invalid Tencent CAPTCHA region')
  parseHostnames(config.TENCENT_HOSTNAME)
  return { id, appSecret, secretId, secretKey, region }
}
// Why a vendor refused, where its documentation says so. Anything else stays
// "not verified": an unknown code is never given a meaning. None of these is
// an outage.
// https://docs.geetest.com/BehaviorVerification/apirefer/api/errorcode/server
const geetestReasons = {
  50003: EXPIRED,
  50305: EXPIRED,
  50308: EXPIRED,
  50101: MISCONFIGURED,
  50102: MISCONFIGURED,
  50103: MISCONFIGURED,
  50104: MISCONFIGURED,
  50105: MISCONFIGURED
}
// A refusal (result "fail") names its reason in words.
const geetestRefusals = { 'pass_token expire': EXPIRED, 'pass_token used': EXPIRED }
// https://www.tencentcloud.com/document/api/1159/50367 (CaptchaCode): ticket
// expired, ticket reused, appid-ticket mismatch, appid-secretkey mismatch.
const tencentReasons = { 8: EXPIRED, 9: EXPIRED, 16: MISCONFIGURED, 100: MISCONFIGURED }
// What the last one is filed under (captcha/outcomes.js).
const outcomeOf = { [EXPIRED]: 'expired', [MISCONFIGURED]: 'config' }
const reasonOf = (reasons, code) => Object.hasOwn(reasons, code) ? reasons[code] : null
const geetestFields = ['lot_number', 'captcha_output', 'pass_token', 'gen_time']

// Server-side adapters only; login challenge binding and request limits are
// required at the caller. Do not activate a provider from frontend success alone.
export function createGeeTest(config, request = vendorRequest) {
  const { GEETEST_ID: id, GEETEST_KEY: key } = config
  if (!nonempty(id, 128) || /[^a-zA-Z0-9_-]/.test(id) || !nonempty(key, 256)) throw new TypeError('Invalid GeeTest configuration')
  parseHostnames(config.GEETEST_HOSTNAME)
  return Object.freeze({
    publicConfig: { provider: 'geetest', captchaId: id },
    warm: () => request.warm?.('https://gcaptcha4.geetest.com'),
    probe: reachability('geetest', request),
    async verify(proof, _peerIp, _challengeId, diagnose = () => {}, { observe = () => {} } = {}) {
      if (!objectProof(proof) || Object.keys(proof).length !== geetestFields.length || !geetestFields.every(field => Object.hasOwn(proof, field) && nonempty(proof[field]))
        || !/^\d{1,16}$/.test(proof.gen_time)) return false
      const url = new URL(geetestValidate)
      url.searchParams.set('captcha_id', id)
      const body = new URLSearchParams(geetestFields.map(field => [field, proof[field]]))
      body.set('sign_token', createHmac('sha256', key).update(proof.lot_number).digest('hex'))
      try {
        const response = await request(url, {
          method: 'POST',
          body,
          redirect: 'error',
          signal: AbortSignal.timeout(8000)
        })
        if (!response.ok) {
          // 410: this server's network may not use the service. That is neither
          // an outage nor GeeTest letting visitors through.
          const [code, outcome] = response.status === 429 ? [RATE_LIMITED, 'rate-limited'] : response.status >= 500 ? [UNAVAILABLE, 'service-error'] : response.status === 410 ? [MISCONFIGURED, 'config'] : [null, 'unexpected']
          if (code) diagnose(code)
          observe(outcome)
          return false
        }
        const result = await response.json()
        if (result?.status === 'success' && result.result === 'success') {
          // During an incident of its own GeeTest lets everybody through and says
          // so here. Nobody was verified, so this is no pass.
          if (/bypass/i.test(String(result.reason ?? ''))) {
            diagnose(BYPASSED)
            observe('bypass')
            return false
          }
          observe('verified')
          return true
        }
        if (!['success', 'error'].includes(result?.status)) {
          observe('unexpected')
          return false
        }
        const reason = result.status === 'success' ? reasonOf(geetestRefusals, String(result.reason)) : reasonOf(geetestReasons, String(result.code ?? '').replace(/^-/, ''))
        if (reason) diagnose(reason)
        observe(outcomeOf[reason] || 'refused')
        return false
      } catch (e) {
        diagnose(UNAVAILABLE)
        observe(noAnswer(e))
        return false
      }
    }
  })
}

// The SDK sends its requests through the shared agent, unless the host sends
// them through the proxy it already honours (http_proxy).
export async function createTencent(config, suppliedClient, request = vendorRequest) {
  const { id, appSecret, secretId, secretKey, region } = validateTencentConfig(config)
  const direct = !suppliedClient && !process.env.http_proxy && !vendorRequest.proxied()
  const client = suppliedClient || await (async () => {
    const { default: sdk } = await import('tencentcloud-sdk-nodejs-captcha')
    return new sdk.captcha.v20190722.Client({
      credential: { secretId, secretKey },
      region: '',
      profile: { httpProfile: { endpoint: tencentHosts[region], protocol: 'https:', reqTimeout: 8, ...(direct ? { agent: vendorAgent } : {}) } }
    })
  })()
  return Object.freeze({
    publicConfig: { provider: 'tencent', captchaAppId: id, tencentRegion: region },
    warm: () => direct && vendorRequest.warm('https://' + tencentHosts[region]),
    probe: reachability('tencent', request, region),
    async verify(proof, peerIp, _challengeId, diagnose = () => {}, { observe = () => {} } = {}) {
      if (!objectProof(proof) || Object.keys(proof).length !== 2 || !Object.hasOwn(proof, 'ticket') || !Object.hasOwn(proof, 'randstr') || !nonempty(proof.ticket) || !nonempty(proof.randstr, 256)
        || !isIP(peerIp)) return false
      // Made by Tencent's script in the browser when it could not work, or by
      // anybody: no ticket of Tencent's servers, and no sign of an outage.
      if (proof.ticket.startsWith('trerror')) {
        observe('browser-ticket')
        return false
      }
      try {
        const result = await client.DescribeCaptchaResult({
          CaptchaType: 9,
          CaptchaAppId: Number(id),
          AppSecretKey: appSecret,
          Ticket: proof.ticket,
          Randstr: proof.randstr,
          UserIp: peerIp
        })
        if (result?.CaptchaCode === 1 && (result.EvilLevel === undefined || result.EvilLevel === 0)) {
          observe('verified')
          return true
        }
        // 21 without a failover ticket is Tencent's risk control; like every
        // code without an entry above it is a refusal, never an outage.
        const reason = reasonOf(tencentReasons, String(result?.CaptchaCode))
        if (reason) diagnose(reason)
        observe(outcomeOf[reason] || 'refused')
        return false
      } catch (error) {
        // An error the API answered with has a code of its own.
        const code = error?.requestId ? String(error.code) : null
        const [told, outcome] = code === null
          ? [UNAVAILABLE, noAnswer(error)]
          // It does not accept the SecretId or SecretKey, or the account.
          : /^(?:AuthFailure|UnauthorizedOperation)(?:\.|$)/.test(code)
            ? [MISCONFIGURED, 'config']
            : /^InternalError(?:\.|$)/.test(code)
              ? [null, 'service-error']
              : /^RequestLimitExceeded(?:\.|$)/.test(code) ? [null, 'rate-limited'] : [null, 'refused']
        if (told) diagnose(told)
        observe(outcome)
        return false
      }
    }
  })
}
