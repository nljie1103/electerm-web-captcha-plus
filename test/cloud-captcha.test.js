import { test } from 'node:test'
import assert from 'node:assert/strict'
import { createGeeTest, createTencent } from '../captcha/cloud.js'

const geeConfig = { GEETEST_ID: 'demo-id', GEETEST_KEY: 'fake-test-key' }
const proof = { lot_number: 'lot', captcha_output: 'output', pass_token: 'token', gen_time: '123456' }
test('GeeTest uses fixed HTTPS endpoint and server-only signing', async () => {
  const adapter = createGeeTest(geeConfig, async (url, options) => {
    assert.equal(url.origin, 'https://gcaptcha4.geetest.com')
    assert.equal(url.searchParams.get('captcha_id'), 'demo-id')
    assert.equal(options.method, 'POST')
    assert.equal(options.redirect, 'error')
    assert.match(options.body.get('sign_token'), /^[a-f0-9]{64}$/)
    assert.equal(options.body.has('captcha_key'), false)
    return { ok: true, json: async () => ({ status: 'success', result: 'success' }) }
  })
  assert.deepEqual(adapter.publicConfig, { provider: 'geetest', captchaId: 'demo-id' })
  assert.equal(await adapter.verify(proof), true)
  assert.equal(await adapter.verify({ ...proof, gen_time: 'bad' }), false)
})
test('GeeTest network errors, malformed response and failed result reject', async () => {
  for (const request of [
    async () => { throw new Error('timeout') },
    async () => ({ ok: false }),
    async () => ({ ok: true, json: async () => ({ result: 'success' }) }),
    async () => ({ ok: true, json: async () => ({ status: 'success', result: 'fail' }) })
  ]) assert.equal(await createGeeTest(geeConfig, request).verify(proof), false)
})
const tc = { TENCENT_APP_ID: '123', TENCENT_APP_SECRET: 'test-app', TENCENT_SECRET_ID: 'test-id', TENCENT_SECRET_KEY: 'test-key' }
test('Tencent adapter calls documented official SDK method and rejects fallback tickets', async () => {
  let calls = 0
  const adapter = await createTencent(tc, {
    DescribeCaptchaResult: async (args) => {
      calls++
      assert.equal(args.CaptchaType, 9)
      assert.equal(args.CaptchaAppId, 123)
      assert.equal(args.UserIp, '192.0.2.1')
      return { CaptchaCode: 1, EvilLevel: 0 }
    }
  })
  assert.deepEqual(adapter.publicConfig, { provider: 'tencent', captchaAppId: '123', tencentRegion: 'cn' })
  assert.equal(await adapter.verify({ ticket: 'demo-ticket', randstr: 'abc' }, '192.0.2.1'), true)
  assert.equal(await adapter.verify({ ticket: 'trerror-demo', randstr: 'abc' }, '192.0.2.1'), false)
  assert.equal(await adapter.verify({ ticket: 'demo-ticket', randstr: 'abc' }, 'invalid'), false)
  assert.equal(calls, 1)
})
test('Tencent denies API errors, failure codes and risky responses', async () => {
  for (const handler of [
    async () => { throw new Error('network') },
    async () => ({ CaptchaCode: 21 }),
    async () => ({ CaptchaCode: 1, EvilLevel: 100 }),
    async () => ({ CaptchaCode: '1' })
  ]) {
    const adapter = await createTencent(tc, { DescribeCaptchaResult: handler })
    assert.equal(await adapter.verify({ ticket: 'demo-ticket', randstr: 'abc' }, '192.0.2.1'), false)
  }
})
test('actual Tencent SDK can initialize without network access', async () => {
  const adapter = await createTencent(tc)
  assert.equal(adapter.publicConfig.captchaAppId, '123')
})

test('Tencent and GeeTest reject malformed IDs and hidden control characters before any request', async () => {
  for (const id of ['0', '123\n', 'abc', '1234567890123456']) {
    await assert.rejects(createTencent({ ...tc, TENCENT_APP_ID: id }), /Invalid Tencent/)
  }
  await assert.rejects(createTencent({ ...tc, TENCENT_SECRET_KEY: 'bad\nkey' }), /Invalid Tencent/)
  assert.throws(() => createGeeTest({ ...geeConfig, GEETEST_ID: '<script>' }), /Invalid GeeTest/)
  const gee = createGeeTest(geeConfig, async () => {
    throw new Error('should never call')
  })
  assert.equal(await gee.verify({ ...proof, extra: 'ignored' }), false)
  assert.equal(await gee.verify({ ...proof, gen_time: '123\n' }), false)
  const adapter = await createTencent(tc, { DescribeCaptchaResult: async () => ({ CaptchaCode: 1 }) })
  assert.equal(await adapter.verify({ ticket: 'ticket', randstr: 'abc\n' }, '192.0.2.1'), false)
  assert.equal(await adapter.verify({ ticket: 'ticket', randstr: 'abc', extra: true }, '192.0.2.1'), false)
})

test('Tencent international configuration is explicit, validated and public without credentials', async () => {
  const adapter = await createTencent({ ...tc, TENCENT_REGION: 'intl' })
  assert.deepEqual(adapter.publicConfig, { provider: 'tencent', captchaAppId: '123', tencentRegion: 'intl' })
  for (const region of ['', 'global', 'https://example.test']) {
    await assert.rejects(createTencent({ ...tc, TENCENT_REGION: region }), /Invalid Tencent CAPTCHA region/)
  }
})

test('Tencent SDK sends ticket verification to the endpoint matching the configured site', async () => {
  const { default: sdk } = await import('tencentcloud-sdk-nodejs-captcha')
  const proto = sdk.captcha.v20190722.Client.prototype
  const original = proto.DescribeCaptchaResult
  const endpoints = []
  proto.DescribeCaptchaResult = async function (args) {
    endpoints.push(this.endpoint)
    assert.equal(args.CaptchaAppId, 123)
    assert.equal(args.CaptchaType, 9)
    return { CaptchaCode: 1, EvilLevel: 0 }
  }
  try {
    for (const region of ['cn', 'intl']) {
      const adapter = await createTencent({ ...tc, TENCENT_REGION: region })
      assert.equal(await adapter.verify({ ticket: 'fixture', randstr: 'fixture' }, '192.0.2.10'), true)
    }
    assert.deepEqual(endpoints, ['captcha.tencentcloudapi.com', 'captcha.intl.tencentcloudapi.com'])
  } finally {
    proto.DescribeCaptchaResult = original
  }
})

test('GeeTest and Tencent: wrong keys and used tokens are named as documented, anything else is only refused', async () => {
  const told = async (adapter, given) => {
    const reasons = []
    assert.equal(await adapter.verify(given, '192.0.2.1', undefined, reason => reasons.push(reason)), false)
    return reasons
  }
  const gee = body => told(createGeeTest(geeConfig, async () => new Response(JSON.stringify(body))), proof)
  for (const code of ['-50101', '-50102', '-50103', '-50104', '-50105', '50103']) assert.deepEqual(await gee({ status: 'error', code }), ['captcha-config'], code)
  for (const code of ['-50003', '-50305', '-50308']) assert.deepEqual(await gee({ status: 'error', code }), ['captcha-expired'], code)
  for (const body of [{ status: 'error', code: '-50005' }, { status: 'error', code: 'constructor' }, { status: 'success', result: 'fail', reason: 'pass_token error' }, {}, null]) assert.deepEqual(await gee(body), [], JSON.stringify(body))
  const ticket = { ticket: 'demo-ticket', randstr: 'abc' }
  const ten = async handler => told(await createTencent(tc, { DescribeCaptchaResult: handler }), ticket)
  for (const [CaptchaCode, reasons] of [[8, ['captcha-expired']], [9, ['captcha-expired']], [16, ['captcha-config']], [100, ['captcha-config']], [7, []], [15, []], [21, []], [undefined, []]]) assert.deepEqual(await ten(async () => ({ CaptchaCode })), reasons, String(CaptchaCode))
  const failed = (code, requestId = 'fixture-request') => async () => {
    throw Object.assign(new Error('fixture'), { code, requestId })
  }
  for (const code of ['AuthFailure', 'AuthFailure.SecretIdNotFound', 'AuthFailure.SignatureFailure', 'UnauthorizedOperation.Unauthorized']) assert.deepEqual(await ten(failed(code)), ['captcha-config'], code)
  for (const code of ['InternalError', 'RequestLimitExceeded', 'AuthFailureElsewhere', undefined]) assert.deepEqual(await ten(failed(code)), [], String(code))
  assert.deepEqual(await ten(failed('ECONNRESET', '')), ['captcha-unavailable'])
})
