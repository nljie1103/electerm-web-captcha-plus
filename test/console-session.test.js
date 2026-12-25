// Who gets into the security console, and with what (settings/console-session.js,
// settings/routes/): always a genuine Electerm session, the password once in
// it unless the administrator turned that off, and never one of the two in
// place of the other.
import assert from 'node:assert/strict'
import test from 'node:test'
import { Secret, TOTP } from 'otpauth'
import { createConsoleSessions } from '../settings/console-session.js'
import { policyChanges, weakening } from '../settings/policy-changes.js'
import { openSecurityStore, auditEvent } from '../settings/store.js'
import { fixture, password, temporary } from './console-host.js'

const api = '/captcha-settings/api'
const answer = async (response) => {
  const text = await response.text()
  try {
    return [response.status, JSON.parse(text).error]
  } catch { return [response.status, undefined] }
}
const save = async (browser, patch, more = {}) => {
  const { revision } = await (await browser.req(api)).json()
  return browser.req(api + '/save', { revision, patch, ...more })
}
const events = (dir) => {
  const store = openSecurityStore(dir)
  try {
    return store.listAudit(undefined, 100).map(entry => entry.event)
  } finally { store.close() }
}

test('no console without a genuine Electerm session, whatever a request claims', async (t) => {
  for (const ENABLE_CONSOLE_PASSWORD of ['1', '0']) {
    const f = await fixture(t, await temporary(t), {}, { ENABLE_CONSOLE_PASSWORD })
    const forged = 'electerm_session=' + 'a'.repeat(64)
    const claims = [
      {},
      { cookie: forged },
      { cookie: 'electerm_session=1' },
      { cookie: 'electerm_captcha_extension=' + 'b'.repeat(64) },
      { 'cookie': '', 'authorization': 'Bearer admin', 'x-forwarded-user': 'default_user', 'x-user': 'default_user', 'x-auth': '1', 'x-electerm-session': 'a'.repeat(64), 'x-forwarded-for': '127.0.0.1' }
    ]
    for (const headers of claims) {
      for (const path of ['/captcha-settings/', '/captcha-settings/native.js', '/captcha-settings/test-window.html', '/captcha-settings/test-window.js', api, api + '/session', api + '/audit', api + '/health', api + '/limits', api + '/update', api + '/test/status']) {
        assert.equal((await f.req(path + '?loggedIn=true&session=' + 'a'.repeat(64), undefined, headers)).status, 401, path + JSON.stringify(headers))
      }
      for (const path of ['/session', '/save', '/check', '/email', '/seed', '/recovery', '/smtp-test', '/reveal-field', '/reveal-provider', '/update/start', '/proxy-repair/start', '/test/start', '/test/action']) {
        assert.equal((await f.req(api + path, { password, revision: 0, patch: { ENABLE_CONSOLE_PASSWORD: '0' }, isLoggedIn: true, user: 'default_user' }, headers)).status, 401, path)
      }
    }
  }
})

test('an incomplete sign-in, CAPTCHA done or password known, opens nothing', async (t) => {
  const secret = new Secret({ size: 20 }).base32
  const f = await fixture(t, await temporary(t), { characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }) }, { CAPTCHA_TYPE: 'image', ENABLE_TOTP: '1', TOTP_SECRET: secret, ENABLE_CONSOLE_PASSWORD: '0' })
  const asked = await f.req('/api/login/challenge', { browser: true })
  const page = asked.headers.get('set-cookie').split(';')[0]
  const challenge = await asked.json()
  const [part] = challenge.challenges
  const verified = await (await f.req('/api/login/challenge', { action: 'verify', captchaId: challenge.id, part: 'image', partId: part.id, proof: 'ABCD2' }, { cookie: page })).json()
  assert.match(verified.receipt, /^[a-f0-9]{64}$/)
  for (const value of [verified.receipt, challenge.id]) assert.equal((await f.req(api, undefined, { cookie: page + '; electerm_session=' + value })).status, 401)
  const pending = await f.req('/api/login', { password, captchaId: challenge.id, captchaReceipt: verified.receipt }, { cookie: page })
  assert.equal(pending.status, 202)
  assert.equal(pending.headers.get('set-cookie'), null)
  const { challengeId } = await pending.json()
  assert.equal((await f.req(api, undefined, { cookie: page + '; electerm_session=' + challengeId })).status, 401)
  assert.equal((await f.req(api + '/session', { password }, { cookie: page + '; electerm_session=' + challengeId })).status, 401)
  const done = await f.req('/api/login', { password, challengeId, totpCode: new TOTP({ secret: Secret.fromBase32(secret) }).generate() }, { cookie: page })
  assert.equal(done.status, 200)
  assert.equal((await f.req(api, undefined, { cookie: done.headers.get('set-cookie').split(';')[0] })).status, 200)
})

test('entry password on (the default): once per Electerm session, on the server only', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir)
  const admin = f.browser()
  assert.equal((await admin.login()).status, 200)
  assert.deepEqual(await (await admin.req(api + '/session')).json(), { passwordRequired: true, passwordVerified: false })
  assert.deepEqual(await answer(await admin.req(api)), [403, 'console-password-required'])
  assert.deepEqual(await answer(await admin.unlock('wrong')), [403, 'incorrect-password'])
  assert.deepEqual(await answer(await admin.req(api)), [403, 'console-password-required'])
  // A flag in the request is not what the server knows.
  assert.deepEqual(await answer(await admin.req(api + '/session', { passwordVerified: true })), [403, 'incorrect-password'])
  assert.deepEqual(await answer(await admin.req(api, undefined, { cookie: admin.cookie() + '; console_authorized=1; passwordVerified=true' })), [403, 'console-password-required'])
  const opened = await admin.unlock()
  assert.equal(opened.status, 200)
  assert.equal(opened.headers.get('set-cookie'), null, 'nothing for the browser to keep')
  assert.deepEqual(await opened.json(), { passwordRequired: true, passwordVerified: true })
  // Every page, another tab, a reload: the same session, no password again.
  for (const patch of [{ CAPTCHA_VALIDITY_SECONDS: '180' }, { SMTP_HOST: 'mail.example', SMTP_FROM: 'from@example.com' }, { ENABLE_LOGIN_IP_BAN: '1' }, { RL_IP_ISSUE_PER_MINUTE: '9' }]) {
    assert.equal((await save(admin, patch)).status, 200, JSON.stringify(patch))
  }
  assert.equal((await admin.req(api + '/seed', {})).status, 200)
  // Another browser, another sign-in: its own password.
  const other = f.browser()
  await other.login()
  assert.deepEqual(await answer(await other.req(api)), [403, 'console-password-required'])
  assert.equal((await admin.req(api)).status, 200)
  const kinds = events(dir)
  assert.equal(kinds.filter(event => event === 'console-password-verified').length, 1)
  assert.equal(kinds.filter(event => event === 'console-password-failure').length, 2)
})

test('the authorization ends with the Electerm session: logout, expiry, a new sign-in, a restart', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir)
  const admin = f.browser()
  await admin.login()
  await admin.unlock()
  assert.equal((await admin.req(api)).status, 200)
  const old = admin.cookie()
  assert.equal((await admin.req('/api/logout', {})).status, 204)
  assert.equal((await admin.req(api, undefined, { cookie: old })).status, 401)
  assert.equal((await admin.req(api + '/save', { revision: 0, patch: { ENABLE_CONSOLE_PASSWORD: '0' } }, { cookie: old })).status, 401)
  // The next session starts without it, and does not take over a chosen ID.
  assert.equal((await admin.login()).status, 200)
  assert.notEqual(admin.cookie(), old)
  assert.deepEqual(await answer(await admin.req(api)), [403, 'console-password-required'])
  await admin.unlock()
  const other = await fixture(t, await temporary(t))
  assert.equal((await other.req(api, undefined, { cookie: admin.cookie() })).status, 401, 'another deployment')
  const restarted = await fixture(t, dir)
  assert.equal((await restarted.req(api, undefined, { cookie: admin.cookie() })).status, 401, 'after a restart')
  let now = Date.now()
  t.mock.method(Date, 'now', () => now)
  assert.equal((await admin.req(api)).status, 200)
  now += 31 * 60_000
  assert.equal((await admin.req(api)).status, 401, 'the host\'s idle time is over')
  assert.equal((await admin.unlock()).status, 401, 'and the password alone does not bring it back')
})

test('wrong passwords are limited per session and for all sessions together', async (t) => {
  const f = await fixture(t, await temporary(t))
  const [admin, other] = [f.browser(), f.browser()]
  await admin.login()
  await other.login()
  for (let i = 0; i < 5; i++) assert.equal((await admin.unlock('wrong-' + i)).status, 403)
  const limited = await admin.unlock()
  assert.deepEqual(await answer(limited), [429, 'password-rate-limited'])
  assert.ok(Number(limited.headers.get('retry-after')) > 200)
  assert.equal((await other.unlock()).status, 200, 'another session is not locked out by it')
  let now = 1e9
  const sessions = createConsoleSessions({ password, now: () => now })
  const who = i => ({ binding: 'electerm_session=' + i, identity: 'default_user' })
  for (let i = 0; i < 20; i++) assert.deepEqual(sessions.verify(who(i), 'wrong'), { ok: false })
  assert.ok(sessions.verify(who(99), password).retryAfter > 0, 'twenty a minute in total')
  now += 61_000
  assert.deepEqual(sessions.verify(who(99), password), { ok: true })
  assert.equal(sessions.verified(who(99)), true)
  assert.equal(sessions.verified({ ...who(99), identity: 'somebody-else' }), false)
  now += 12 * 3_600_000 + 1
  assert.equal(sessions.verified(who(99)), false, 'never longer than a session can last')
  for (const value of [undefined, null, 1, {}, ['x'], 'x'.repeat(4097)]) assert.equal(sessions.verify(who('x'), value).ok ?? false, false)
})

test('entry password off: straight in with a session, still nothing without one', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir)
  const admin = f.browser()
  await admin.login()
  // Not for somebody who has not met the current rule.
  assert.deepEqual(await answer(await admin.req(api + '/save', { revision: 0, patch: { ENABLE_CONSOLE_PASSWORD: '0' } })), [403, 'console-password-required'])
  await admin.unlock()
  assert.deepEqual(await answer(await admin.req(api + '/save', { revision: 0, patch: { ENABLE_CONSOLE_PASSWORD: '0' } }, { origin: 'https://evil.example' })), [403, undefined])
  assert.equal((await save(admin, { ENABLE_CONSOLE_PASSWORD: '0' })).status, 200)
  const other = f.browser()
  assert.equal((await other.req(api)).status, 401)
  await other.login()
  assert.deepEqual(await (await other.req(api + '/session')).json(), { passwordRequired: false, passwordVerified: false })
  const secret = new Secret({ size: 20 })
  const code = () => new TOTP({ secret }).generate()
  for (const [patch, more] of [[{ CAPTCHA_TYPE: 'image' }], [{ SMTP_HOST: 'mail.example', SMTP_FROM: 'from@example.com' }], [{ ENABLE_TOTP: '1', TOTP_SECRET: secret.base32 }, { totpCode: code() }]]) {
    assert.equal((await save(other, patch, more)).status, 200, JSON.stringify(patch))
  }
  const { revision } = await (await other.req(api)).json()
  assert.equal((await other.req(api + '/recovery', { revision, totpCode: code() })).status, 200)
  assert.equal((await other.req(api + '/test/start', { provider: 'altcha', requestId: 'a'.repeat(32) })).status, 200)
  // The factor a sign-in needs is not touched by any of this.
  assert.equal((await f.browser().login()).status, 401)
  // Plain secrets and work on the host: the session alone is not enough.
  for (const [path, body] of [['/reveal-field', { revision, field: 'TOTP_SECRET' }], ['/reveal-provider', { revision, provider: 'geetest' }], ['/update/start', { tag: 'v99.0.0', backupConfirmed: true }], ['/proxy-repair/start', { backupConfirmed: true, directProxyConfirmed: true }]]) {
    assert.deepEqual(await answer(await other.req(api + path, body)), [403, 'password-verification-required'], path)
  }
  assert.equal((await other.unlock()).status, 200)
  assert.equal((await other.req(api + '/reveal-field', { revision, field: 'TOTP_SECRET' })).status, 200)
  assert.equal((await other.req('/api/logout', {})).status, 204)
  assert.equal((await other.req(api)).status, 401)
  // The setting outlives a restart, the authorization does not.
  const restarted = await fixture(t, dir, {}, {})
  assert.equal((await restarted.req(api)).status, 401)
  assert.ok(events(dir).includes('console-password-disabled'))
})

test('switching the entry password on applies to every open console at once', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir, {}, { ENABLE_CONSOLE_PASSWORD: '0' })
  const [admin, other, verified] = [f.browser(), f.browser(), f.browser()]
  for (const browser of [admin, other, verified]) {
    await browser.login()
    assert.equal((await browser.req(api)).status, 200)
  }
  await verified.unlock()
  assert.equal((await save(admin, { ENABLE_CONSOLE_PASSWORD: '1' })).status, 200)
  for (const browser of [admin, other, verified]) assert.deepEqual(await answer(await browser.req(api)), [403, 'console-password-required'])
  assert.deepEqual(await answer(await other.req(api + '/save', { revision: 1, patch: { ENABLE_CONSOLE_PASSWORD: '0' } })), [403, 'console-password-required'])
  await admin.unlock()
  assert.equal((await admin.req(api)).status, 200)
  // Restoring the revision before is a change of policy like any other.
  assert.equal((await admin.req(api + '/save', { revision: 1, restore: true })).status, 200)
  assert.equal((await other.req(api)).status, 200)
})

test('existing deployments get the entry password; anything but an explicit 0 keeps it', async (t) => {
  const dir = await temporary(t)
  const store = openSecurityStore(dir)
  store.save(0, { CAPTCHA_TYPE: 'none', SMTP_HOST: 'mail.example' })
  store.close()
  for (const [value, required] of [[undefined, true], ['', true], ['1', true], ['true', true], ['false', true], ['0', false]]) {
    const f = await fixture(t, dir, {}, value === undefined ? {} : { ENABLE_CONSOLE_PASSWORD: value })
    const admin = f.browser()
    await admin.login()
    assert.equal((await (await admin.req(api + '/session')).json()).passwordRequired, required, String(value))
  }
})

test('only the account that administers the deployment', async (t) => {
  const f = await fixture(t, await temporary(t), {}, { ENABLE_CONSOLE_PASSWORD: '0' })
  const admin = f.browser()
  await admin.login()
  assert.equal((await admin.req(api)).status, 200)
  const { createRouteContext } = await import('../settings/routes/context.js')
  const run = async (auth, env = {}) => {
    const result = {}
    const ctx = createRouteContext((req, res, next) => {
      req.auth = auth
      next()
    }, { SERVER_PASS: password, CAPTCHA_SETTINGS_DIR: '/nonexistent', ...env }, { consolePassword: () => false }, {})
    const res = { set: () => res, status: (code) => {
      result.status = code
      return res
    }, json: (value) => {
      result.body = value
    } }
    const req = { headers: { cookie: 'electerm_session=' + 'a'.repeat(64) } }
    let reached = true
    for (const step of ctx.manage) {
      let next = false
      step(req, res, () => {
        next = true
      })
      if (!next) {
        reached = false
        break
      }
    }
    return reached || [result.status, result.body.error]
  }
  assert.equal(await run({ id: 'default_user' }), true)
  assert.equal(await run({ id: 'operator' }, { SERVER_USER: 'operator' }), true)
  for (const auth of [{ id: 'guest' }, { id: '' }, {}, undefined, null]) assert.deepEqual(await run(auth), [403, 'administrator-required'])
  assert.deepEqual(await run({ id: 'default_user' }, { SERVER_USER: 'operator' }), [403, 'administrator-required'])
})

test('changes that lower protection have an audit event and a text to confirm', async (t) => {
  const before = { CAPTCHA_TYPE: 'image,altcha', ENABLE_TOTP: '1', TOTP_SECRET: 'A', ENABLE_EMAIL_2FA: '1', ENABLE_IP_WHITELIST: '1', IP_WHITELIST: '192.0.2.1' }
  assert.deepEqual(policyChanges(before, before), [])
  assert.deepEqual(policyChanges(before, { ...before, CAPTCHA_TYPE: 'none', ENABLE_TOTP: '0', ENABLE_EMAIL_2FA: '0', ENABLE_CONSOLE_PASSWORD: '0', IP_WHITELIST: '192.0.2.0/24' }).toSorted(), ['captcha-disabled', 'console-password-disabled', 'email-2fa-disabled', 'ip-whitelist-changed', 'totp-disabled'])
  assert.deepEqual(policyChanges(before, { ...before, CAPTCHA_TYPE: 'image', TOTP_SECRET: 'B' }), ['captcha-provider-removed', 'totp-replaced'])
  assert.deepEqual(policyChanges({}, { CAPTCHA_FAILOVER: '1', ENABLE_IP_WHITELIST: '1' }), ['captcha-failover-enabled', 'ip-whitelist-enabled'])
  for (const [event, texts] of Object.entries(weakening)) {
    assert.ok(auditEvent(event), event)
    assert.equal(texts.length, 2)
    assert.match(texts[1], /[\u4e00-\u9fff]/)
  }
  const dir = await temporary(t)
  const f = await fixture(t, dir)
  const admin = f.browser()
  await admin.login()
  await admin.unlock()
  assert.equal((await save(admin, { CAPTCHA_TYPE: 'image,altcha' })).status, 200)
  assert.equal((await save(admin, { CAPTCHA_TYPE: 'none' })).status, 200)
  assert.ok(events(dir).includes('captcha-disabled'))
})

test('the validity period is saved, survives a restart, and a change never brings an old verification back', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir, { characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }) })
  const admin = f.browser()
  await admin.login()
  await admin.unlock()
  assert.equal((await (await admin.req(api)).json()).settings.CAPTCHA_VALIDITY_SECONDS, '120')
  for (const bad of ['0', '-5', '30', '601', '86400', 'never', '']) {
    const refused = await save(admin, { CAPTCHA_VALIDITY_SECONDS: bad })
    assert.deepEqual([refused.status, await refused.json()], [400, { error: 'out-of-range', field: 'CAPTCHA_VALIDITY_SECONDS' }], bad)
  }
  assert.equal((await save(admin, { CAPTCHA_VALIDITY_SECONDS: '60', CAPTCHA_TYPE: 'image' })).status, 200)
  const solve = async (g) => {
    const asked = await g.req('/api/login/challenge', { browser: true }, { cookie: '' })
    const cookie = asked.headers.get('set-cookie').split(';')[0]
    const { id, challenges: [part] } = await asked.json()
    const result = await (await g.req('/api/login/challenge', { action: 'verify', captchaId: id, part: 'image', partId: part.id, proof: 'ABCD2' }, { cookie })).json()
    return { cookie, ...result, login: () => g.req('/api/login', { password, captchaId: id, captchaReceipt: result.receipt }, { cookie }) }
  }
  let now = Date.now()
  t.mock.method(Date, 'now', () => now)
  const first = await solve(f)
  assert.ok(first.expiresInMs <= 60_000 && first.expiresInMs > 59_000)
  now += 61_000
  const late = await first.login()
  const state = await late.json()
  assert.deepEqual([late.status, state.error, state.expiredParts], [401, 'captcha-expired', ['image']])
  const second = await solve(f)
  // A longer period, while one page has an expired and another a valid
  // verification: both start over, neither is extended.
  assert.equal((await save(admin, { CAPTCHA_VALIDITY_SECONDS: '600' })).status, 200)
  for (const page of [first, second]) assert.deepEqual(await answer(await page.login()), [401, 'captcha-required'])
  const restarted = await fixture(t, dir, { characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }) })
  const third = await solve(restarted)
  assert.ok(third.expiresInMs > 599_000 && third.expiresInMs <= 600_000)
  assert.equal((await third.login()).status, 200)
})
