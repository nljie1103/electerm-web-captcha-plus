import { createHmac } from 'node:crypto'
import { isIP } from 'node:net'
import { RATE_LIMITED, UNAVAILABLE } from './errors.js'
import { parseHostnames } from './hostnames.js'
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
    async verify(proof, _peerIp, _challengeId, diagnose = () => {}) {
      if (!objectProof(proof) || Object.keys(proof).length !== geetestFields.length || !geetestFields.every(field => Object.hasOwn(proof, field) && nonempty(proof[field]))
        || !/^\d{1,16}$/.test(proof.gen_time)) return false
      const url = new URL('https://gcaptcha4.geetest.com/validate')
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
          if (response.status === 429) diagnose(RATE_LIMITED)
          else if (response.status >= 500) diagnose(UNAVAILABLE)
          return false
        }
        const result = await response.json()
        return result?.status === 'success' && result.result === 'success'
      } catch {
        diagnose(UNAVAILABLE)
        return false
      }
    }
  })
}

// The SDK sends its requests through the shared agent, unless the host sends
// them through the proxy it already honours (http_proxy).
const tencentHosts = { cn: 'captcha.tencentcloudapi.com', intl: 'captcha.intl.tencentcloudapi.com' }

export async function createTencent(config, suppliedClient) {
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
    async verify(proof, peerIp, _challengeId, diagnose = () => {}) {
      if (!objectProof(proof) || Object.keys(proof).length !== 2 || !Object.hasOwn(proof, 'ticket') || !Object.hasOwn(proof, 'randstr') || !nonempty(proof.ticket) || !nonempty(proof.randstr, 256)
        || proof.ticket.startsWith('trerror') || !isIP(peerIp)) return false
      try {
        const result = await client.DescribeCaptchaResult({
          CaptchaType: 9,
          CaptchaAppId: Number(id),
          AppSecretKey: appSecret,
          Ticket: proof.ticket,
          Randstr: proof.randstr,
          UserIp: peerIp
        })
        return result?.CaptchaCode === 1 && (result.EvilLevel === undefined || result.EvilLevel === 0)
      } catch (error) {
        // An error the API answered with has a code of its own.
        if (!error?.requestId) diagnose(UNAVAILABLE)
        return false
      }
    }
  })
}
