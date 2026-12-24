import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createRecaptcha } from '../captcha/recaptcha.js'
import { createLoginMfa } from '../login/engine.js'
import { parseCaptchaTypes } from '../captcha/types.js'
import { functionalLimits } from './limits-env.js'

const config = {
  RECAPTCHA_PROJECT_ID: 'fixture-project',
  RECAPTCHA_SITE_KEY: 'fixture-public-recaptcha-key',
  RECAPTCHA_API_KEY: 'fixture-private-api-key',
  RECAPTCHA_HOSTNAME: 'login.example.com'
}
const valid = { tokenProperties: { valid: true, hostname: config.RECAPTCHA_HOSTNAME, action: 'LOGIN' }, riskAnalysis: { score: 0.7 } }
const response = value => ({ ok: true, json: async () => value })

test('reCAPTCHA uses official assessments with private header and expected site/action', async () => {
  let called = 0
  const provider = createRecaptcha(config, async (url, options) => {
    called++
    assert.equal(url, 'https://recaptchaenterprise.googleapis.com/v1/projects/fixture-project/assessments')
    assert.equal(options.headers['x-goog-api-key'], config.RECAPTCHA_API_KEY)
    assert.equal(options.method, 'POST')
    assert.equal(options.redirect, 'error')
    assert.deepEqual(JSON.parse(options.body), { event: { token: 'fixture', siteKey: config.RECAPTCHA_SITE_KEY, userIpAddress: '192.0.2.1' } })
    return response(valid)
  })
  assert.deepEqual(provider.publicConfig, { provider: 'recaptcha', sitekey: config.RECAPTCHA_SITE_KEY })
  assert.equal(await provider.verify({ token: 'fixture', score: 1 }, '192.0.2.1'), false)
  assert.equal(await provider.verify({ token: 'fixture' }, '192.0.2.1'), true)
  assert.equal(called, 1)
  const checkbox = createRecaptcha(config, async () => response({ ...valid, tokenProperties: { valid: true, hostname: config.RECAPTCHA_HOSTNAME } }))
  assert.equal(await checkbox.verify({ token: 'fixture' }), true)
})

test('reCAPTCHA rejects invalid token, hostname, action, low/missing score, quota and network errors', async () => {
  const cases = [
    { ...valid, tokenProperties: { ...valid.tokenProperties, valid: false } },
    { ...valid, tokenProperties: { ...valid.tokenProperties, hostname: 'other.example' } },
    { ...valid, tokenProperties: { ...valid.tokenProperties, action: 'REGISTER' } },
    { ...valid, riskAnalysis: { score: 0.3 } },
    { ...valid, riskAnalysis: { score: '0.9' } },
    { ...valid, riskAnalysis: { score: 2 } },
    { tokenProperties: valid.tokenProperties }
  ]
  for (const result of cases) {
    assert.equal(await createRecaptcha(config, async () => response(result)).verify({ token: 'fixture' }), false)
  }
  assert.equal(await createRecaptcha(config, async () => ({ ok: false, status: 429 })).verify({ token: 'fixture' }), false)
  assert.equal(await createRecaptcha(config, async () => {
    throw Error('offline')
  }).verify({ token: 'fixture' }), false)
  assert.equal(await createRecaptcha({ ...config, RECAPTCHA_MIN_SCORE: '0.9' }, async () => response(valid)).verify({ token: 'fixture' }), false)
})

test('reCAPTCHA startup validation and new combined policy', () => {
  for (const patch of [{ RECAPTCHA_PROJECT_ID: '../x' }, { RECAPTCHA_HOSTNAME: 'https://login.example.com' }, { RECAPTCHA_MIN_SCORE: '0' }, { RECAPTCHA_API_KEY: '' }, { RECAPTCHA_SITE_KEY: '6LeIxAcTAAAAAJcZVRqyHh71UMIEGNQ_MXjiZKhI' }]) {
    assert.throws(() => createRecaptcha({ ...config, ...patch }), /Invalid reCAPTCHA/)
  }
  assert.throws(() => createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'recaptcha' }), /Invalid reCAPTCHA/)
  assert.deepEqual(parseCaptchaTypes('image,altcha,tianai,tencent,geetest,turnstile,hcaptcha,recaptcha'), ['image', 'altcha', 'tianai', 'tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'])
})

test('reCAPTCHA challenge is bound to login and consumed once', async () => {
  const provider = createRecaptcha(config, async () => response(valid))
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'recaptcha' }, { cloudProvider: provider })
  const req = body => ({ body, socket: { remoteAddress: '127.0.0.1' }, headers: { origin: 'https://login.example.com' } })
  const generate = async () => {
    let challenge
    await mfa.challenge(req({}), { json(value) {
      challenge = value
    } })
    return challenge
  }
  const c = await generate()
  assert.equal(c.type, 'recaptcha')
  assert.equal(c.sitekey, config.RECAPTCHA_SITE_KEY)
  const body = { captchaId: c.id, captchaAnswer: { token: 'fixture' } }
  assert.equal(await mfa.verifyCaptcha(req(body), Date.now()), true)
  assert.equal(await mfa.verifyCaptcha(req(body), Date.now()), false)
  const second = await generate()
  assert.equal(await mfa.verifyCaptcha(req({ ...body, captchaId: second.id }), Date.now()), false)
})

test('explicit checkbox supports absent action and default threshold but rejects invalid scoring', async () => {
  for (const patch of [{}, { RECAPTCHA_MIN_SCORE: '' }, { RECAPTCHA_MIN_SCORE: '0.5' }]) {
    for (const score of [0.49, 0.5, 0.51]) {
      const reasons = []
      const provider = createRecaptcha({ ...config, ...patch }, async () => response({ tokenProperties: { valid: true, hostname: config.RECAPTCHA_HOSTNAME }, riskAnalysis: { score } }))
      assert.equal(await provider.verify({ token: 'fixture' }, undefined, undefined, code => reasons.push(code)), score >= 0.5)
      assert.deepEqual(reasons, score >= 0.5 ? [] : ['recaptcha-risk-score-rejected'])
    }
  }
  for (const status of [403, 429, 503]) {
    const reasons = []
    const provider = createRecaptcha(config, async () => ({ ok: false, status }))
    assert.equal(await provider.verify({ token: 'fixture' }, undefined, undefined, code => reasons.push(code)), false)
    assert.equal(reasons[0], status === 403 ? 'recaptcha-configuration' : status === 429 ? 'recaptcha-rate-limited' : 'recaptcha-service-unavailable')
  }
})
