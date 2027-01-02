// What a saved change does to browsers that are already signed in: the host's
// own sessions, sign-out and WebSockets, two browsers at a time.
import test from 'node:test'
import assert from 'node:assert/strict'
import { createExtension } from '../index.js'
import { createIpWhitelist } from '../settings/ip-whitelist.js'
import { createSessionRegister, factorsOf } from '../login/sessions.js'
import { createTotp } from '../login/totp.js'
import { fixture, origin, password, temporary } from './console-host.js'

const secret = 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'
const other = 'KRSXG5CTMVRXEZLUKRSXG5CTMVRXEZLU'
const code = (key = secret) => createTotp(key).generate()
const token = 'b'.repeat(64)
const from = ip => ({ 'x-electerm-proxy-token': token, 'x-electerm-client-ip': ip })
const proxied = { PLUS_LOGIN_IP_SOURCE: 'trusted-proxy', PLUS_TRUSTED_PROXY_IPS: '127.0.0.1', PLUS_TRUSTED_PROXY_TOKEN: token }
const home = '203.0.113.5', office = '203.0.113.6'
const exempt = { ...proxied, ENABLE_IP_WHITELIST: '1', IP_WHITELIST: home }

async function signedIn(site, headers, body) {
  const browser = site.browser(headers)
  const login = await browser.login(body)
  assert.equal(login.status, 200)
  return Object.assign(browser, { screen: await browser.terminal() })
}
// Whether the host still takes this browser's session and its terminal.
async function alive(browser) {
  const { status } = await browser.req('/captcha-settings/api/signed-in')
  if (status === 401) return false
  assert.equal(status, 204)
  assert.equal(await browser.screen.type('ls'), '> ls')
  return true
}
async function administrator(site, headers) {
  const browser = await signedIn(site, headers)
  assert.equal((await browser.unlock()).status, 200)
  const revision = async () => (await (await browser.req('/captcha-settings/api')).json()).revision
  return Object.assign(browser, {
    check: async (patch, more) => (await browser.req('/captcha-settings/api/check', { revision: await revision(), patch, ...more })).json(),
    save: async (patch, more) => browser.req('/captcha-settings/api/save', { revision: await revision(), patch, ...more })
  })
}

test('an authenticator that is switched on ends the sessions that never showed it', async (t) => {
  const site = await fixture(t, await temporary(t))
  const admin = await administrator(site)
  const second = await signedIn(site)
  const patch = { ENABLE_TOTP: '1', TOTP_SECRET: secret }
  assert.deepEqual((await admin.check(patch)).sessions, { end: 1, keep: 1, own: false })
  assert.ok(await alive(second), 'checking changes nothing')
  // Refused saves change nothing either.
  assert.equal((await admin.save(patch, { totpCode: '000000' })).status, 422)
  assert.equal((await admin.save(patch, { revision: 99, totpCode: code() })).status, 409)
  assert.equal((await admin.save({ ENABLE_TOTP: 'maybe' })).status, 400)
  assert.ok(await alive(second))

  const saved = await admin.save(patch, { totpCode: code() })
  assert.equal(saved.status, 200)
  assert.deepEqual((await saved.json()).sessions, { ended: 1, failed: 0, kept: 1, own: false })
  assert.equal(await second.screen.ends(), 4001, 'the host closed the terminal')
  assert.equal(await alive(second), false)
  assert.equal((await second.req('/captcha-settings/api')).status, 401)
  assert.ok(await alive(admin), 'its code was given in the console')
  const again = await second.login()
  assert.equal(again.status, 202, 'the password alone no longer signs in')
  const events = (await (await admin.req('/captcha-settings/api/audit')).json()).entries.map(e => e.event)
  assert.ok(events.includes('sessions-ended'))
})

test('ordinary saves end no session and close no terminal', async (t) => {
  const site = await fixture(t, await temporary(t), { sendEnrollment: () => {} }, { ...exempt })
  const admin = await administrator(site, from(home))
  const second = await signedIn(site, from(office))
  for (const patch of [
    { CAPTCHA_TYPE: 'image' },
    { CAPTCHA_TYPE: 'image,turnstile', TURNSTILE_SITE_KEY: 'fixture-site-key', TURNSTILE_SECRET_KEY: 'fixture-secret-key', TURNSTILE_HOSTNAME: 'fixture.example' },
    { CAPTCHA_TYPE: 'none' },
    { RL_IP_LOGIN_PER_MINUTE: '30' },
    { LOGIN_IP_FAILURE_LIMIT: '9' },
    { CAPTCHA_VALIDITY_SECONDS: '300' },
    { MFA_MODE: 'any' },
    { IP_WHITELIST: home + ',198.51.100.0/24' },
    {}
  ]) {
    const saved = await admin.save(patch)
    assert.equal(saved.status, 200, JSON.stringify(patch))
    assert.deepEqual((await saved.json()).sessions, { ended: 0, failed: 0, kept: 2, own: false }, JSON.stringify(patch))
  }
  assert.ok(await alive(admin))
  assert.ok(await alive(second))
})

test('losing the allowlist\'s exemption ends the session, the administrator\'s own after its answer', async (t) => {
  const site = await fixture(t, await temporary(t), {}, { ...exempt, CAPTCHA_TYPE: 'image' })
  const admin = await administrator(site, from(home))
  const second = await signedIn(site, from(home))
  const patch = { IP_WHITELIST: office }
  assert.deepEqual((await admin.check(patch)).sessions, { end: 2, keep: 0, own: true })
  const saved = await admin.save(patch)
  assert.equal(saved.status, 200, 'the administrator sees the result')
  assert.deepEqual((await saved.json()).sessions, { ended: 1, failed: 0, kept: 0, own: true })
  assert.deepEqual([await second.screen.ends(), await admin.screen.ends()], [4001, 4001])
  assert.equal((await admin.req('/captcha-settings/api')).status, 401)
  // From the address that is on the list now he is back with his password.
  const back = await signedIn(site, from(office))
  assert.ok(await alive(back))
})

test('an exemption that is switched off matters only when something else is required', async (t) => {
  const site = await fixture(t, await temporary(t), {}, exempt)
  const admin = await administrator(site, from(home))
  const saved = await admin.save({ ENABLE_IP_WHITELIST: '0' })
  assert.deepEqual((await saved.json()).sessions, { ended: 0, failed: 0, kept: 1, own: false })
  // It is an ordinary session now: a CAPTCHA that comes later does not end it.
  assert.equal((await (await admin.save({ CAPTCHA_TYPE: 'image' })).json()).sessions.ended, 0)
  assert.ok(await alive(admin))
})

test('the previous version, restored, is a change like any other', async (t) => {
  const site = await fixture(t, await temporary(t), {}, { ...exempt, CAPTCHA_TYPE: 'image' })
  const admin = await administrator(site, from(home))
  assert.equal((await admin.save({ IP_WHITELIST: home })).status, 200)
  assert.equal((await admin.save({ IP_WHITELIST: home + ',' + office })).status, 200)
  const second = await signedIn(site, from(office))
  assert.deepEqual((await admin.check(undefined, { restore: true })).sessions, { end: 1, keep: 1, own: false })
  const saved = await admin.save(undefined, { restore: true })
  assert.deepEqual((await saved.json()).sessions, { ended: 1, failed: 0, kept: 1, own: false })
  assert.equal(await alive(second), false)
  assert.ok(await alive(admin))
})

test('steps begun before a change do not finish under it', async (t) => {
  const site = await fixture(t, await temporary(t), {}, { ...exempt, ENABLE_TOTP: '0' })
  const admin = await administrator(site, from(home))
  assert.equal((await admin.save({ ENABLE_TOTP: '1', TOTP_SECRET: secret }, { totpCode: code() })).status, 200)
  const second = site.browser(from(office))
  const step = await second.login()
  assert.equal(step.status, 202)
  const { challengeId } = await step.json()
  assert.equal((await admin.save({ TOTP_SECRET: other }, { totpCode: code(other) })).status, 200)
  for (const key of [secret, other]) {
    const late = await second.login({ password, challengeId, totpCode: code(key) })
    assert.equal(late.status, 401, 'a step of the old policy')
  }
})

const policy = (env, source) => ({ env, whitelist: createIpWhitelist({ ENABLE_AUTH: '1', ...env }, source || { mode: 'direct', resolve: req => req.ip }) })
// One session of each kind in a register whose host is a list.
function register({ signOut, now } = {}) {
  const ended = []
  const results = []
  const sessions = createSessionRegister({ now, signOut: signOut || (id => ended.push(id)), onResult: r => results.push(r) })
  let count = 0
  const add = (env, { exempt = false, address = office, factors = factorsOf(env), before } = {}) => {
    const id = 'electerm_session=' + String(++count).padStart(64, '0')
    const res = { getHeader: () => id + '; Path=/; HttpOnly' }
    const req = { headers: { origin, host: 'x', cookie: before || '' }, originalUrl: '/api/login', socket: { localAddress: '127.0.0.1', localPort: 1 } }
    assert.equal(sessions.issued(req, res, { address, exempt, factors }), id)
    return id
  }
  return { sessions, ended, results, add }
}

test('which second factor a session showed decides', async () => {
  const mail = { ENABLE_EMAIL_2FA: '1', AUTH_EMAIL: 'admin@example.com' }
  const app = { ENABLE_TOTP: '1', TOTP_SECRET: secret }
  const both = { ...mail, ...app }
  const cases = [
    // signed in with, new policy, stays
    [{}, {}, true],
    [{}, mail, false],
    [mail, mail, true],
    [mail, { ...mail, SMTP_HOST: 'other.example' }, true],
    [mail, { ...mail, AUTH_EMAIL: 'new@example.com' }, false],
    [mail, { ...mail, AUTH_EMAIL: 'Admin@Example.com' }, true],
    [app, { ...app, TOTP_SECRET: other }, false],
    [app, { ...app, TOTP_SECRET: secret.toLowerCase() }, true],
    [app, { ...both, MFA_MODE: 'all' }, false],
    [app, { ...both, MFA_MODE: 'any' }, true],
    [both, { ...both, MFA_MODE: 'all' }, true],
    [both, app, true],
    [both, {}, true],
    [app, mail, false]
  ]
  for (const [was, next, stays] of cases) {
    const { sessions, ended, add } = register()
    add(was)
    const result = await sessions.enforce(policy(next))
    assert.deepEqual([ended.length, result.kept], stays ? [0, 1] : [1, 0], JSON.stringify([was, next]))
  }
  // An address on the list needs nothing further, whoever signed in from it.
  const { sessions, ended, add } = register()
  add({}, { address: home })
  await sessions.enforce(policy({ ...both, ENABLE_IP_WHITELIST: '1', IP_WHITELIST: home }))
  assert.equal(ended.length, 0)
})

test('what the administrator has just proved counts for his browser alone', async () => {
  const { sessions, ended, add } = register()
  const own = add({}), another = add({})
  const next = policy({ ENABLE_TOTP: '1', TOTP_SECRET: secret })
  const acting = { id: own, address: office, factors: factorsOf(next.env) }
  assert.deepEqual(sessions.preview(next, acting), { end: 1, keep: 1, own: false })
  await sessions.enforce(next, acting)
  assert.deepEqual(ended, [another])
  // And still counts at the next change.
  await sessions.enforce(policy({ ENABLE_TOTP: '1', TOTP_SECRET: secret, MFA_MODE: 'any' }))
  assert.deepEqual(ended, [another])
})

test('a host that does not answer: refused in the console, asked again, and said so', async (t) => {
  t.mock.timers.enable({ apis: ['setTimeout'] })
  t.mock.method(console, 'error', () => {})
  let works = false
  const ended = []
  const { sessions, results, add } = register({ signOut: (id) => {
    if (!works) throw new Error('no answer')
    ended.push(id)
  } })
  const id = add({})
  const result = await sessions.enforce(policy({ ENABLE_TOTP: '1', TOTP_SECRET: secret }))
  assert.deepEqual(result, { ended: 0, failed: 1, kept: 0, own: false })
  assert.equal(sessions.refused(id), true)
  assert.equal(sessions.status().notEnded, 1)
  // A looser policy does not take back what was decided.
  await sessions.enforce(policy({}))
  assert.equal(sessions.refused(id), true)
  works = true
  t.mock.timers.tick(15_000)
  await new Promise(resolve => setImmediate(resolve))
  assert.deepEqual(ended, [id])
  assert.equal(sessions.status().notEnded, 0)
  assert.deepEqual(results.at(-1), { ended: 1, failed: 0 })
})

test('the register is bounded and forgets what the host has ended', () => {
  let now = 0
  const { sessions, add } = register({ now: () => now })
  const first = add({})
  add({}, { before: first })
  assert.equal(sessions.status().tracked, 1, 'the same browser signed in again')
  for (let i = 0; i < 4095; i++) add({})
  const res = { getHeader: () => 'electerm_session=' + 'f'.repeat(64) }
  const req = { headers: {}, socket: {} }
  assert.equal(sessions.issued(req, res, { address: null, exempt: false, factors: {} }), null)
  assert.deepEqual(sessions.status(), { tracked: 4096, notEnded: 0, untracked: 1 })
  now += 12 * 60 * 60_000
  assert.equal(sessions.preview(policy({})).keep, 0)
})

test('without a console there is nothing to register', () => {
  assert.deepEqual(createExtension({ ENABLE_AUTH: '1', SERVER_PASS: 'x', CAPTCHA_TYPE: 'none' }), {})
})
