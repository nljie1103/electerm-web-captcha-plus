// CAPTCHA tests from the console (settings/routes/tests.js): what each stage
// may claim, and that a test can do nothing but test.
import assert from 'node:assert/strict'
import test from 'node:test'
import { setTimeout as pause } from 'node:timers/promises'
import { fixture, password, temporary } from './console-host.js'

const api = '/captcha-settings/api'
const requestId = 'a'.repeat(32)
const keys = { TURNSTILE_SITE_KEY: 'fixture-site-key', TURNSTILE_SECRET_KEY: 'fixture-secret-key', TURNSTILE_HOSTNAME: 'fixture.example', GEETEST_ID: 'fixture-geetest', GEETEST_KEY: 'fixture-geetest-key' }

async function open(t, vendorRequest, env = {}) {
  const f = await fixture(t, await temporary(t), { vendorRequest, characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }) }, { ...keys, ...env })
  const admin = f.browser()
  await admin.login()
  await admin.unlock()
  const post = async (path, body) => {
    const response = await admin.req(api + path, body)
    return { status: response.status, body: await response.json().catch(() => null), headers: response.headers }
  }
  const status = async () => (await (await admin.req(api + '/test/status?requestId=' + requestId)).json())
  const start = async (provider) => {
    const started = await post('/test/start', { provider, requestId })
    const part = started.body.challenges?.[0]
    const action = (body, more = {}) => post('/test/action', { captchaId: started.body.id, revision: started.body.revision, requestId, ...body, ...more })
    return { ...started, part, action, verify: (proof, partId = part.id) => action({ action: 'verify', part: part.type, partId, proof }) }
  }
  return { f, admin, post, status, start }
}
const json = body => new Response(JSON.stringify(body))
// Cloudflare as it answers: an unknown token is invalid; a good one names
// the hostname and what the widget was given.
const cloudflare = (hostname = 'fixture.example') => async (url, options) => {
  const token = options.body.get('response')
  if (!token.startsWith('good:')) return json({ 'success': false, 'error-codes': ['invalid-input-response'] })
  return json({ success: true, hostname, action: 'login', cdata: token.slice(5) })
}

test('each stage is reported for what it is; only the server\'s own checks end in success', async (t) => {
  const { status, start, f } = await open(t, cloudflare())
  const run = await start('turnstile')
  assert.equal(run.status, 200)
  assert.equal(run.body.revision, 0)
  await pause(20)
  let now = await status()
  assert.deepEqual([now.configuration, now.complete, now.active], ['passed', 'waiting', true])
  assert.deepEqual(now.parts, [{ key: 'turnstile', provider: 'turnstile', connectivity: 'passed', widget: 'waiting', challenge: 'waiting', verification: 'waiting' }])
  assert.equal((await run.action({ action: 'report', part: 'turnstile', state: 'ready' })).status, 200)
  now = await status()
  assert.deepEqual([now.parts[0].widget, now.parts[0].verification, now.complete], ['passed', 'waiting', 'waiting'], 'a widget is not a verification')
  // The page cannot report more than that.
  for (const body of [{ action: 'report', part: 'turnstile', state: 'verified' }, { action: 'report', part: 'turnstile', state: 'failed', code: '<script>' }, { action: 'report', part: 'hcaptcha', state: 'ready' }, { action: 'complete' }, { action: 'save' }, { action: 'verify' }]) {
    const refused = await run.action(body)
    assert.ok([400, 409].includes(refused.status), JSON.stringify(body))
  }
  const wrong = await run.verify({ token: 'made-up' })
  assert.deepEqual([wrong.status, wrong.body.error], [422, 'turnstile-rejected'])
  now = await status()
  assert.deepEqual([now.parts[0].challenge, now.parts[0].verification, now.parts[0].verificationCode, now.complete], ['passed', 'failed', 'turnstile-rejected', 'waiting'])
  const { body: { part } } = await run.action({ action: 'retry', retryPart: 'turnstile' })
  assert.deepEqual((await status()).parts[0].verification, 'waiting')
  const done = await run.verify({ token: 'good:' + part.id }, part.id)
  assert.equal(done.status, 200)
  now = await status()
  assert.deepEqual([now.parts[0].verification, now.complete], ['passed', 'waiting'], 'the receipt is still to be used')
  assert.equal((await run.action({ action: 'finish', captchaReceipt: 'b'.repeat(64) })).status, 401)
  // The test's receipt is no sign-in.
  assert.equal((await f.req('/api/login', { password, captchaId: run.body.id, captchaReceipt: done.body.receipt }, { cookie: '' })).headers.get('set-cookie')?.includes(done.body.receipt) ?? false, false)
  const finished = await run.action({ action: 'finish', captchaReceipt: done.body.receipt })
  assert.deepEqual([finished.status, finished.body], [200, { verified: true, revision: 0 }])
  now = await status()
  assert.deepEqual([now.complete, now.active], ['passed', false])
  assert.equal((await run.action({ action: 'finish', captchaReceipt: done.body.receipt })).status, 410, 'once')
})

test('a failure is put down to the stage it happened in', async (t) => {
  const { status, start } = await open(t, cloudflare())
  const run = await start('turnstile')
  const failed = { action: 'report', part: 'turnstile', state: 'failed', code: 'turnstile-sdk-timeout' }
  const stage = async () => {
    const [{ widget, widgetCode, challenge, challengeCode, verification }] = (await status()).parts
    return [widget, widgetCode, challenge, challengeCode, verification]
  }
  await run.action(failed)
  assert.deepEqual(await stage(), ['failed', 'turnstile-sdk-timeout', 'waiting', undefined, 'waiting'], 'never shown')
  await run.action({ action: 'retry', retryPart: 'turnstile' })
  await run.action({ action: 'report', part: 'turnstile', state: 'ready' })
  await run.action({ ...failed, code: 'turnstile-challenge' })
  assert.deepEqual(await stage(), ['passed', undefined, 'failed', 'turnstile-challenge', 'waiting'], 'shown, but not completed')
  const { body: { part } } = await run.action({ action: 'retry', retryPart: 'turnstile' })
  assert.deepEqual(await stage(), ['waiting', undefined, 'waiting', undefined, 'waiting'])
  await run.action({ action: 'report', part: 'turnstile', state: 'ready' })
  assert.equal((await run.verify({ token: 'made-up' }, part.id)).status, 422)
  await run.action(failed)
  assert.deepEqual(await stage(), ['passed', undefined, 'passed', undefined, 'failed'], 'the vendor refused the token')
})

test('a test neither uses nor leaves anything for the sign-in', async (t) => {
  const vendor = cloudflare()
  const { f, post, start } = await open(t, vendor)
  assert.equal((await post('/save', { revision: 0, patch: { CAPTCHA_TYPE: 'turnstile' } })).status, 200)
  const run = await start('turnstile')
  const token = 'good:' + run.part.id
  const { body: { receipt } } = await run.verify({ token })
  assert.match(receipt, /^[a-f0-9]{64}$/)
  const guest = f.browser()
  const attempt = await guest.req('/api/login', { password, captchaId: run.body.id, captchaReceipt: receipt })
  assert.equal(attempt.status, 401)
  assert.equal(attempt.headers.get('set-cookie'), null)
  // A token used in a test is used, also for the login page.
  const asked = await guest.req('/api/login/challenge', { browser: true })
  const cookie = asked.headers.get('set-cookie').split(';')[0]
  const page = await asked.json()
  assert.notEqual(page.id, run.body.id)
  const again = await guest.req('/api/login/challenge', { action: 'verify', captchaId: page.id, part: 'turnstile', partId: page.challenges[0].id, proof: { token } }, { cookie })
  assert.equal(again.status, 422)
})

test('credentials the vendor rejects, an unreachable vendor and a wrong hostname are told apart', async (t) => {
  const run = async (vendorRequest) => {
    const { start, status } = await open(t, vendorRequest)
    const started = await start('turnstile')
    await pause(20)
    const { connectivity, connectivityCode } = (await status()).parts[0]
    const result = await started.verify({ token: 'good:' + started.part.id })
    const [part] = (await status()).parts
    return [connectivity, connectivityCode, result.status, part.verification, part.verificationCode, (await status()).complete]
  }
  assert.deepEqual(await run(async () => json({ 'success': false, 'error-codes': ['invalid-input-secret'] })), ['failed', 'credentials-rejected', 422, 'failed', 'turnstile-config', 'waiting'])
  assert.deepEqual(await run(async () => {
    throw new Error('offline')
  }), ['failed', 'network', 422, 'failed', 'turnstile-service-unavailable', 'waiting'])
  assert.deepEqual(await run(cloudflare('other.example')), ['passed', undefined, 422, 'failed', 'turnstile-hostname', 'waiting'])
})

test('a missing configuration, an unlisted hostname and a policy change end a test before it proves anything', async (t) => {
  const { post, start, status } = await open(t, cloudflare(), { TURNSTILE_HOSTNAME: 'login.example' })
  assert.deepEqual([(await start('hcaptcha')).status, (await start('')).body.error], [400, 'test-no-provider'])
  const unlisted = await start('turnstile')
  assert.deepEqual([unlisted.status, unlisted.body.error], [403, 'hostname-not-authorized'])
  assert.equal((await status()).error, 'test-expired', 'nothing to show')
  assert.equal((await post('/save', { revision: 0, patch: { TURNSTILE_HOSTNAME: 'fixture.example' } })).status, 200)
  const run = await start('turnstile')
  assert.equal(run.status, 200)
  assert.equal((await post('/save', { revision: 1, patch: { CAPTCHA_VALIDITY_SECONDS: '90' } })).status, 200)
  assert.equal((await run.verify({ token: 'good:' + run.part.id })).status, 410)
  assert.equal((await post('/test/start', { provider: 'turnstile', requestId, revision: 1 })).status, 409)
})

test('GeeTest and Tencent document no credential check: reachable is all that is claimed', async (t) => {
  const asked = []
  const { start, status } = await open(t, async (url, options) => {
    asked.push([String(url), options.method])
    return String(url).includes('/validate') ? json({ status: 'success', result: 'success' }) : json({})
  })
  const run = await start('geetest')
  await pause(20)
  assert.deepEqual(asked, [['https://gcaptcha4.geetest.com/', 'GET']], 'no request with a made-up proof')
  const [part] = (await status()).parts
  assert.deepEqual([part.connectivity, part.verification], ['passed', 'waiting'])
  assert.equal((await run.verify({ lot_number: 'lot', captcha_output: 'out', pass_token: 'pass', gen_time: '1' })).status, 200)
  assert.equal((await status()).parts[0].verification, 'passed')
})
