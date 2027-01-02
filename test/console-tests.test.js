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
const json = (body, status = 200) => new Response(JSON.stringify(body), { status })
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
  assert.deepEqual(now.parts, [{ key: 'turnstile', provider: 'turnstile', connectivity: 'passed', sdk: 'waiting', widget: 'waiting', challenge: 'waiting', token: 'waiting', verification: 'waiting' }])
  assert.equal((await run.action({ action: 'report', part: 'turnstile', state: 'ready' })).status, 200)
  now = await status()
  assert.deepEqual([now.parts[0].sdk, now.parts[0].widget, now.parts[0].verification, now.complete], ['passed', 'shown', 'waiting', 'waiting'], 'a widget on the page is neither known to work nor a verification')
  assert.equal((await run.action({ action: 'report', part: 'turnstile', state: 'ready', closed: true })).status, 200)
  assert.equal((await status()).parts[0].widget, 'closed', 'a frame that cannot be read is said to be one')
  // The page cannot report more than that.
  for (const body of [{ action: 'report', part: 'turnstile', state: 'verified' }, { action: 'report', part: 'turnstile', state: 'ready', closed: 'passed' }, { action: 'report', part: 'turnstile', state: 'failed', code: '<script>' }, { action: 'report', part: 'hcaptcha', state: 'ready' }, { action: 'complete' }, { action: 'save' }, { action: 'verify' }]) {
    const refused = await run.action(body)
    assert.ok([400, 409].includes(refused.status), JSON.stringify(body))
  }
  const wrong = await run.verify({ token: 'made-up' })
  assert.deepEqual([wrong.status, wrong.body.error], [422, 'turnstile-rejected'])
  now = await status()
  assert.deepEqual([now.parts[0].challenge, now.parts[0].verification, now.parts[0].verificationCode, now.complete], ['passed', 'failed', 'turnstile-rejected', 'failed'])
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

test('a failure is put down to the stage it happened in, and takes back what was assumed before', async (t) => {
  const { status, start } = await open(t, cloudflare())
  const run = await start('turnstile')
  const names = ['sdk', 'widget', 'challenge', 'token', 'verification']
  const stage = async () => {
    const { parts: [part], complete } = await status()
    const codes = names.map(name => part[name + 'Code']).filter(Boolean)
    return [names.map(name => part[name]).join(' '), codes.join(), complete]
  }
  const report = (state, code) => run.action({ action: 'report', part: 'turnstile', state, ...(code ? { code } : {}) })
  const retry = () => run.action({ action: 'retry', retryPart: 'turnstile' })
  await report('failed', 'turnstile-sdk-timeout')
  assert.deepEqual(await stage(), ['failed waiting waiting waiting waiting', 'turnstile-sdk-timeout', 'failed'])
  await retry()
  assert.deepEqual(await stage(), ['waiting waiting waiting waiting waiting', '', 'waiting'])
  await report('loaded')
  assert.deepEqual(await stage(), ['passed waiting waiting waiting waiting', '', 'waiting'])
  await report('ready')
  assert.deepEqual(await stage(), ['passed shown waiting waiting waiting', '', 'waiting'])
  // Drawn, and refused at once: not usable after all.
  await report('failed', 'turnstile-sdk-400020')
  assert.deepEqual(await stage(), ['passed failed waiting waiting waiting', 'turnstile-sdk-400020', 'failed'])
  await retry()
  await report('ready')
  // Cloudflare's own challenge was not passed: the widget is not at fault.
  await report('failed', 'turnstile-sdk-600010')
  assert.deepEqual(await stage(), ['passed shown failed waiting waiting', 'turnstile-sdk-600010', 'failed'])
  await retry()
  await report('ready')
  await report('failed', 'widget-no-answer')
  assert.deepEqual(await stage(), ['passed passed passed failed waiting', 'widget-no-answer', 'failed'])
  const { body: { part } } = await retry()
  await report('ready')
  assert.equal((await run.verify({ token: 'made-up' }, part.id)).status, 422)
  await report('failed', 'turnstile-sdk-timeout')
  assert.deepEqual(await stage(), ['passed passed passed passed failed', 'turnstile-rejected', 'failed'], 'the vendor refused the token')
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
  assert.deepEqual(await run(async () => json({ 'success': false, 'error-codes': ['invalid-input-secret'] })), ['failed', 'credentials-rejected', 422, 'failed', 'turnstile-config', 'failed'])
  assert.deepEqual(await run(async () => json({ 'success': false, 'error-codes': ['invalid-input-secret'] }, 400)), ['failed', 'credentials-rejected', 422, 'failed', 'turnstile-config', 'failed'])
  assert.deepEqual(await run(async () => {
    throw new Error('offline')
  }), ['failed', 'network', 422, 'failed', 'turnstile-service-unavailable', 'failed'])
  assert.deepEqual(await run(cloudflare('other.example')), ['passed', undefined, 422, 'failed', 'turnstile-hostname', 'failed'])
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
    asked.push([String(url), options.method, String(options.body)])
    return String(url).includes('?captcha_id=') ? json({ status: 'success', result: 'success' }) : json({ status: 'error', code: '-50002' })
  })
  const run = await start('geetest')
  await pause(20)
  assert.deepEqual(asked, [['https://gcaptcha4.geetest.com/validate', 'POST', '']], 'the verification interface itself, with no key, ID or made-up proof')
  const [part] = (await status()).parts
  assert.deepEqual([part.connectivity, part.verification], ['passed', 'waiting'])
  assert.equal((await run.verify({ lot_number: 'lot', captcha_output: 'out', pass_token: 'pass', gen_time: '1' })).status, 200)
  assert.equal((await status()).parts[0].verification, 'passed')
})

test('a server error of the vendor is not shown as reached', async (t) => {
  for (const [answer, expected] of [[() => json({}, 503), ['failed', 'http-503']], [() => json({}, 404), ['unknown', 'http-404']], [() => json({}), ['unknown', 'unexpected-answer']]]) {
    const { start, status } = await open(t, async () => answer())
    await start('geetest')
    await pause(20)
    const [part] = (await status()).parts
    assert.deepEqual([part.connectivity, part.connectivityCode], expected)
  }
})
