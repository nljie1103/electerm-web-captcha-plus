// Commercial CAPTCHAs and login hostnames: a hostname that is not authorized
// is a setting, never an outage, and never a way to a weaker CAPTCHA.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createHostnameLog, hostnameState, originHostname, parseHostnames } from '../captcha/hostnames.js'
import { browserHostname, hostnameView } from '../settings/hostname-view.js'
import { createHealthMonitor, healthPolicy } from '../captcha/health.js'
import { healthProviders } from '../captcha/health-probes.js'
import { createLoginMfa } from '../login/engine.js'
import { validateSettings } from '../settings/validation.js'
import { captchaErrorText, isHostnameError } from '../ui/captcha-errors.js'
import { functionalLimits } from './limits-env.js'

const keys = {
  TURNSTILE_SITE_KEY: '0x4AAAAAAA_fixture',
  TURNSTILE_SECRET_KEY: '0x4AAAAAAA_fixture_secret',
  RECAPTCHA_PROJECT_ID: 'fixture-project',
  RECAPTCHA_SITE_KEY: 'recaptcha_fixture_site_key',
  RECAPTCHA_API_KEY: 'recaptcha_fixture_api_key',
  HCAPTCHA_SITE_KEY: '11111111-2222-3333-4444-555555555555',
  HCAPTCHA_SECRET_KEY: 'hcaptcha_fixture_secret_key'
}
const json = (value, status = 200) => new Response(JSON.stringify(value), { status })
const good = 'login.example.com'
const other = 'other.example.com'

// One deployment behind several domains, with simulated vendors. down: the
// vendors do not answer at all.
function deployment(types, env = {}, vendor = {}) {
  let clock = 1_000_000
  let down = false
  const calls = []
  const settings = { ...functionalLimits, ...keys, ENABLE_AUTH: '1', CAPTCHA_TYPE: types, CAPTCHA_FAILOVER: '1', CAPTCHA_FAILURE_THRESHOLD: '3', ...env }
  const vendorRequest = async (url, options) => {
    calls.push(String(url))
    if (down) throw new TypeError('fetch failed')
    const host = new URL(url).hostname
    if (host === 'challenges.cloudflare.com') {
      const token = options.body.get('response')
      if (token === 'health-probe-invalid') return json({ 'success': false, 'error-codes': ['invalid-input-response'] })
      return vendor.turnstile?.(token) || json({ success: true, hostname: token.split('|')[0], action: 'login', cdata: token.split('|')[1] })
    }
    if (host === 'recaptchaenterprise.googleapis.com') {
      const { token } = JSON.parse(options.body).event
      if (token === 'health-probe-invalid') return json({ tokenProperties: { valid: false, invalidReason: 'MALFORMED' } })
      return vendor.recaptcha?.(token) || json({ tokenProperties: { valid: true, hostname: token.split('|')[0], action: '' }, riskAnalysis: { score: 0.9 } })
    }
    return vendor.hcaptcha?.(options.body.get('response')) || json({ 'success': options.body.get('response') === 'good', 'error-codes': ['invalid-input-response'] })
  }
  const log = createHostnameLog(() => clock)
  const health = createHealthMonitor({
    providers: () => healthProviders(settings, { failover: true, request: vendorRequest }),
    policy: () => healthPolicy(settings),
    now: () => clock,
    audit() {}
  })
  const signals = []
  const { signal } = health
  health.signal = (id) => {
    signals.push(id)
    signal(id)
  }
  const mfa = createLoginMfa(settings, { health, vendorRequest, hostnameLog: log, characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image', image: 'data:,' } }), fallbackRenderers: { native: async () => ({ answer: 'ABCD2', publicData: { image: 'data:,' } }), js: async () => ({ answer: 'ABCD2', publicData: { image: 'data:,' } }) } })
  let visitor = 0
  const ask = async (hostname, { key = String(++visitor).padStart(64, 'b'), body = {}, headers = {} } = {}) => {
    const answer = { key, status: 200 }
    const res = {
      set: () => res,
      status(code) {
        answer.status = code
        return res
      },
      sendStatus: code => res.status(code),
      json(value) {
        answer.body = value
        return res
      }
    }
    await mfa.challenge(request(hostname, body, headers), res, key)
    return answer
  }
  const request = (hostname, body, headers = {}) => ({ body, socket: { remoteAddress: '127.0.0.1' }, headers: { origin: 'https://' + hostname, host: hostname, ...headers } })
  const verify = (hostname, asked, part, proof) => {
    const widget = asked.body.challenges?.find(p => (p.answerKey || p.type) === part)
    return mfa.verifyCaptchaPart(request(hostname, { action: 'verify', captchaId: asked.body.id, part, ...(widget ? { partId: widget.id } : {}), proof }), Date.now(), asked.key)
  }
  const outage = async (value = true) => {
    down = value
    clock += 400_000
    for (let i = 0; i < 10; i++) {
      await health.tick()
      clock += 16_000
    }
  }
  return { ask, verify, outage, health, signals, calls, log, mfa, settings, request }
}
const token = (hostname, asked) => ({ token: hostname + '|' + asked.body.id })

test('login hostnames are normalized, and anything else is refused', () => {
  assert.deepEqual(parseHostnames('Login.Example.com., a.example.com\tb.example.com,a.example.com'), [good, 'a.example.com', 'b.example.com'])
  assert.deepEqual(parseHostnames('登录.example.com'), ['xn--7lq83o.example.com'].map(() => new URL('https://登录.example.com').hostname))
  assert.deepEqual([undefined, '', ' , '].map(parseHostnames), [[], [], []])
  for (const value of ['https://login.example.com', 'login.example.com:443', '*.example.com', 'a/b', '[::1]', '-a.example.com', 'a..b', 'a@b.example.com', Array.from({ length: 17 }, (_, i) => 'h' + i + '.example.com').join()]) {
    assert.throws(() => parseHostnames(value), /Invalid login hostname/, value)
    for (const key of ['TENCENT_HOSTNAME', 'GEETEST_HOSTNAME', 'TURNSTILE_HOSTNAME', 'HCAPTCHA_HOSTNAME', 'RECAPTCHA_HOSTNAME']) assert.throws(() => validateSettings({ [key]: value }), TypeError, key)
  }
  assert.equal(originHostname('https://' + good + ':8443'), good)
  for (const origin of [undefined, null, '', 'null', good, 'https://' + good + '/', 'https://user@' + good, 'ftp://' + good, 'https://[::1]']) assert.equal(originHostname(origin), null, String(origin))
})

test('only a listed hostname is expected; without a list it stays undecided', () => {
  const list = { TURNSTILE_HOSTNAME: good + ', ' + other }
  assert.equal(hostnameState(list, 'turnstile', 'https://' + good), 'expected')
  assert.equal(hostnameState(list, 'turnstile', 'https://sub.' + good), 'unauthorized')
  assert.equal(hostnameState(list, 'turnstile', undefined), 'unknown')
  assert.equal(hostnameState({}, 'hcaptcha', 'https://' + good), 'unknown')
  // The host accepts sign-in from PUBLIC_ORIGIN only; a list goes first.
  assert.equal(hostnameState({ PUBLIC_ORIGIN: 'https://' + good }, 'hcaptcha', 'https://' + good), 'expected')
  assert.equal(hostnameState({ PUBLIC_ORIGIN: 'https://' + good, HCAPTCHA_HOSTNAME: other }, 'hcaptcha', 'https://' + good), 'unauthorized')
  assert.equal(hostnameState(list, 'tianai', 'https://anything.example'), 'expected')
})

test('one or several authorized domains sign in; the vendor confirms each', async () => {
  const d = deployment('turnstile,recaptcha', { TURNSTILE_HOSTNAME: good + ',' + other, RECAPTCHA_HOSTNAME: other + ' ' + good })
  for (const hostname of [good, other]) {
    const asked = await d.ask(hostname)
    assert.equal(asked.status, 200)
    const cdata = asked.body.challenges[0].cdata
    assert.equal((await d.verify(hostname, asked, 'turnstile', { token: hostname + '|' + cdata })).status, 200)
    const done = await d.verify(hostname, asked, 'recaptcha', { token: hostname + '|r' })
    assert.equal(done.status, 200)
    assert.match(done.receipt, /^[a-f0-9]{64}$/)
    // The receipt is bound to the origin it was earned on.
    const elsewhere = hostname === good ? other : good
    const login = where => d.request(where, { captchaId: asked.body.id, captchaReceipt: done.receipt })
    assert.equal(await d.mfa.verifyCaptcha(login(elsewhere), Date.now(), asked.key), false)
    assert.equal(await d.mfa.verifyCaptcha(login(hostname), Date.now(), asked.key), true)
    assert.equal(await d.mfa.verifyCaptcha(login(hostname), Date.now(), asked.key), false)
  }
  const report = d.log.report(d.settings, ['turnstile', 'recaptcha'])
  assert.deepEqual(report.providers.turnstile.expected.map(e => [e.name, e.confirmedAt > 0]), [[good, true], [other, true]])
  // Another site key: what the vendor confirmed for the old one is not shown.
  assert.deepEqual(d.log.report({ ...d.settings, TURNSTILE_SITE_KEY: 'another_site_key' }, ['turnstile']).providers.turnstile.expected.map(e => e.confirmedAt), [null, null])
})

test('an unauthorized domain gets no challenge, and nobody else notices', async () => {
  const d = deployment('turnstile,recaptcha,image', { TURNSTILE_HOSTNAME: good, RECAPTCHA_HOSTNAME: good + ',' + other })
  const before = d.calls.length
  const visits = []
  for (let i = 0; i < 10; i++) visits.push(...await Promise.all([other, good, other, good].map(hostname => d.ask(hostname))))
  for (const [i, visit] of visits.entries()) {
    if (i % 2) {
      assert.deepEqual(visit.body.challenges.map(p => p.type), ['turnstile', 'recaptcha', 'image'])
      assert.ok(!visit.body.fallback)
    } else assert.deepEqual([visit.status, visit.body], [403, { error: 'hostname-not-authorized' }])
  }
  assert.deepEqual(d.signals, [])
  assert.deepEqual(d.calls.slice(before), [], 'no vendor is contacted')
  for (const provider of ['turnstile', 'recaptcha']) assert.equal(d.health.failoverActive(provider), false)
  const { providers } = hostnameView(d.log.report(d.settings, ['turnstile', 'recaptcha', 'image']), other)
  assert.deepEqual([providers.turnstile.state, providers.turnstile.refused.count, providers.turnstile.refused.hostname], ['unauthorized', 20, other])
  assert.deepEqual([providers.recaptcha.state, providers.recaptcha.refused, providers.image], ['expected', null, undefined])
})

test('forged forwarding headers do not change the hostname', async () => {
  const d = deployment('turnstile', { TURNSTILE_HOSTNAME: good })
  for (const headers of [{ 'x-forwarded-host': good }, { forwarded: 'host=' + good }, { host: good }, { 'x-original-host': good, 'x-forwarded-server': good }]) {
    assert.equal((await d.ask(other, { headers })).status, 403)
  }
  assert.equal((await d.ask(good, { headers: { 'x-forwarded-host': other } })).status, 200)
})

test('a token issued on another hostname is refused as a hostname mismatch, repeatedly and without an outage', async () => {
  const d = deployment('turnstile', { TURNSTILE_HOSTNAME: good + ',' + other })
  for (let i = 0; i < 12; i++) {
    const asked = await d.ask(good)
    // Listed or not: the token must come from the hostname in use.
    const result = await d.verify(good, asked, 'turnstile', token(i % 2 ? other : 'evil.example', asked))
    assert.deepEqual([result.status, result.error, result.receipt], [422, 'turnstile-hostname', undefined])
  }
  const google = deployment('recaptcha,image', { RECAPTCHA_HOSTNAME: good + ',' + other })
  const asked = await google.ask(good)
  const result = await google.verify(good, asked, 'recaptcha', { token: other + '|r' })
  assert.deepEqual([result.status, result.error], [422, 'recaptcha-hostname-mismatch'])
  const retried = await google.ask(good, { key: asked.key, body: { captchaId: asked.body.id, retryPart: 'recaptcha' } })
  assert.equal(retried.body.part.type, 'recaptcha', 'the same requirement again, not a fallback')
  for (const x of [d, google]) {
    await x.outage(false)
    assert.deepEqual(x.signals, [])
    for (const state of Object.values(x.health.snapshot())) assert.notEqual(state.state, 'UNAVAILABLE')
  }
})

test('a challenge cannot be answered or continued from another domain', async () => {
  const d = deployment('turnstile,image', { TURNSTILE_HOSTNAME: good + ',' + other })
  const asked = await d.ask(good)
  const cdata = asked.body.challenges[0].cdata || asked.body.id
  assert.equal((await d.verify(other, asked, 'turnstile', { token: other + '|' + cdata })).status, 401)
  assert.equal((await d.ask(other, { key: asked.key, body: { captchaId: asked.body.id, retryPart: 'turnstile' } })).status, 410)
})

test('during a genuine outage only authorized hostnames get the authorized fallback', async () => {
  const d = deployment('turnstile,hcaptcha', { TURNSTILE_HOSTNAME: good, HCAPTCHA_HOSTNAME: good })
  await d.outage()
  assert.equal(d.health.failoverActive('turnstile'), true)
  const allowed = await d.ask(good)
  assert.deepEqual(allowed.body.challenges.map(p => [p.type, p.original]), [['image', 'turnstile'], ['image', 'hcaptcha']])
  for (let i = 0; i < 5; i++) assert.deepEqual((await d.ask(other)).body, { error: 'hostname-not-authorized' })
  await d.outage(false)
  assert.deepEqual((await d.ask(good)).body.challenges.map(p => p.type), ['turnstile', 'hcaptcha'])
})

test('where nothing says which hostnames are authorized, an outage does not weaken the CAPTCHA', async () => {
  const d = deployment('hcaptcha')
  await d.outage()
  assert.equal(d.health.failoverActive('hcaptcha'), true)
  const asked = await d.ask(good)
  assert.deepEqual([asked.status, asked.body.challenges.map(part => part.type), asked.body.fallback], [200, ['hcaptcha'], undefined])
  // The host accepts PUBLIC_ORIGIN only, so there the hostname is known.
  const single = deployment('hcaptcha', { PUBLIC_ORIGIN: 'https://' + good })
  await single.outage()
  assert.equal((await single.ask(good)).body.challenges[0].original, 'hcaptcha')
})

test('providers with different lists: every one must allow the domain', async () => {
  const d = deployment('turnstile,recaptcha,hcaptcha', { TURNSTILE_HOSTNAME: good, RECAPTCHA_HOSTNAME: other, HCAPTCHA_HOSTNAME: good + ',' + other })
  assert.equal((await d.ask(good)).status, 403)
  assert.equal((await d.ask(other)).status, 403)
  const { providers } = hostnameView(d.log.report(d.settings, ['turnstile', 'recaptcha', 'hcaptcha']), other)
  assert.deepEqual(Object.values(providers).map(p => p.state), ['unauthorized', 'expected', 'expected'])
  // A changed policy is a new engine; the list applies at once.
  assert.equal((await deployment('turnstile,recaptcha', { TURNSTILE_HOSTNAME: good + ',' + other, RECAPTCHA_HOSTNAME: other }).ask(other)).status, 200)
})

test('the console compares the lists with the address bar, as a sign-in would, and with nothing a proxy says', () => {
  const env = { PUBLIC_ORIGIN: 'https://app.example.com:8443', TURNSTILE_SITE_KEY: 'fixture', TURNSTILE_HOSTNAME: 'app.example.com, login.example.org', RECAPTCHA_HOSTNAME: 'login.example.org' }
  const log = createHostnameLog(() => 7)
  log.confirm(env, 'turnstile', 'login.example.org')
  const report = log.report(env, ['turnstile', 'recaptcha', 'geetest', 'image'])
  // What the server sends has no name in use that could be a proxy's.
  assert.deepEqual(Object.keys(report), ['canonical', 'providers'])
  assert.ok(Object.values(report.providers).every(p => !('state' in p)))
  for (const [address, current, turnstile, recaptcha, geetest] of [
    ['https://app.example.com:8443/', 'app.example.com', 'expected', 'unauthorized', 'expected'],
    ['https://APP.example.com./x', 'app.example.com', 'expected', 'unauthorized', 'expected'],
    ['https://login.example.org/', 'login.example.org', 'expected', 'expected', 'unauthorized'],
    ['https://other.example.net/', 'other.example.net', 'unauthorized', 'unauthorized', 'unauthorized'],
    ['http://127.0.0.1:5600/', '127.0.0.1', 'unauthorized', 'unauthorized', 'unauthorized'],
    ['http://[::1]:5600/', '[::1]', 'unknown', 'unknown', 'unknown'],
    ['about:blank', null, 'unknown', 'unknown', 'unknown']
  ]) {
    const url = new URL(address)
    const view = hostnameView(report, browserHostname(url))
    assert.deepEqual([view.current, view.canonical], [current, 'app.example.com'])
    assert.deepEqual(Object.values(view.providers).map(p => p.state), [turnstile, recaptcha, geetest], address)
    // The same answer the sign-in on that address gets.
    const origin = url.origin === 'null' ? '' : url.origin.replace(/\.(?=:|$)/, '')
    for (const id of ['turnstile', 'recaptcha', 'geetest']) assert.equal(view.providers[id].state, hostnameState(env, id, origin), address)
    // Listed is not confirmed: that is only what the vendor itself answered.
    assert.deepEqual(view.providers.turnstile.expected, [{ name: 'app.example.com', confirmedAt: null }, { name: 'login.example.org', confirmedAt: 7 }])
  }
  assert.deepEqual(hostnameView(log.report({}, ['turnstile']), 'app.example.com').providers.turnstile.state, 'unknown')
  assert.deepEqual(hostnameView(null, null), { current: null, canonical: null, providers: {} })
})

test('credentials, rate limits, expiry and unknown answers have their own names and never an outage', async () => {
  const cases = [
    ['turnstile', { 'success': false, 'error-codes': ['invalid-input-secret'] }, 200, 'turnstile-config'],
    ['turnstile', { 'success': false, 'error-codes': ['invalid-input-secret'] }, 400, 'turnstile-config'],
    ['turnstile', {}, 429, 'captcha-rate-limited'],
    ['turnstile', { 'success': false, 'error-codes': ['timeout-or-duplicate'] }, 200, 'turnstile-expired'],
    ['turnstile', { 'success': false, 'error-codes': ['something-new'] }, 200, 'turnstile-rejected'],
    ['recaptcha', { tokenProperties: { valid: false, invalidReason: 'SITE_MISMATCH' } }, 200, 'recaptcha-token-invalid'],
    ['recaptcha', { tokenProperties: { valid: false, invalidReason: 'DUPE' } }, 200, 'recaptcha-token-expired'],
    ['recaptcha', {}, 403, 'recaptcha-configuration'],
    ['recaptcha', {}, 429, 'recaptcha-rate-limited'],
    ['hcaptcha', { 'success': false, 'error-codes': ['sitekey-secret-mismatch'] }, 200, 'captcha-config'],
    ['hcaptcha', { 'success': false, 'error-codes': ['expired-input-response'] }, 200, 'captcha-expired'],
    ['hcaptcha', { 'success': false, 'error-codes': ['something-new'] }, 200, undefined],
    ['hcaptcha', {}, 429, 'captcha-rate-limited']
  ]
  for (const [provider, answer, status, error] of cases) {
    const d = deployment(provider, { [provider.toUpperCase() + '_HOSTNAME']: good }, { [provider]: () => json(answer, status) })
    for (let i = 0; i < 6; i++) {
      const asked = await d.ask(good)
      const result = await d.verify(good, asked, provider, token(good, asked))
      assert.deepEqual([result.status, result.error, result.receipt], [error === 'captcha-rate-limited' ? 503 : 422, error, undefined], provider + ' ' + JSON.stringify(answer) + status)
      if (error) assert.ok(captchaErrorText(error, 'zh') && !isHostnameError(error), error)
    }
    await d.outage(false)
    assert.deepEqual(d.signals, [])
    assert.equal(d.health.failoverActive(provider), false)
    assert.deepEqual((await d.ask(good)).body.challenges.map(part => part.type), [provider])
  }
})

test('the widget\'s own error codes: only Cloudflare 110200 names the hostname', () => {
  const zh = '当前访问域名未获得该验证码平台授权，请通过正确的登录域名访问，或联系管理员。'
  assert.equal(captchaErrorText('hostname-not-authorized', 'zh'), zh)
  assert.equal(captchaErrorText('turnstile-sdk-110200', 'zh'), zh + ' (110200)')
  assert.equal(captchaErrorText('turnstile-hostname', 'zh'), zh)
  assert.equal(captchaErrorText('recaptcha-hostname-mismatch', 'zh'), zh)
  for (const code of ['110200', '110100', '110110', '400020', '400021', '300030', '200500', '999999']) {
    assert.equal(isHostnameError('turnstile-sdk-' + code), code === '110200', code)
    assert.equal(captchaErrorText('turnstile-sdk-' + code, 'en').includes('domain is not authorized'), code === '110200', code)
  }
  for (const code of ['sdk-unavailable', 'sdk-timeout', 'recaptcha-widget-error', 'captcha-unavailable']) assert.equal(isHostnameError(code), false)
})
