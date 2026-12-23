import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { createLoginGuard } from '../settings/login-guard.js'
import { createExtension } from '../index.js'
import { functionalLimits } from './limits-env.js'

const ban = { ENABLE_LOGIN_IP_BAN: '1', LOGIN_IP_FAILURE_LIMIT: '3', LOGIN_IP_WINDOW_SECONDS: '300', LOGIN_IP_BAN_SECONDS: '900' }
const pause = { ENABLE_LOGIN_GLOBAL_PAUSE: '1', LOGIN_GLOBAL_FAILURE_LIMIT: '5', LOGIN_GLOBAL_WINDOW_SECONDS: '60', LOGIN_GLOBAL_PAUSE_SECONDS: '60' }
const req = ip => ({ socket: { remoteAddress: ip } })

function guardWith(env) {
  let now = 1_000_000
  const events = []
  const guard = createLoginGuard(env, { clock: () => now, audit: e => events.push(e) })
  const attempt = (ip, { failed = true, captcha = false, allowlisted = false } = {}) => {
    const a = guard.admit(req(ip), ip, { allowlisted })
    if (a.retry) return a
    if (captcha) a.captchaRejected()
    a.finish(failed)
    return a
  }
  const advance = (s) => {
    now += s * 1000
  }
  return { guard, attempt, events, advance }
}

test('login guard is inert with both protections off', () => {
  const { attempt } = guardWith({})
  for (let i = 0; i < 100; i++) assert.equal(attempt('198.51.100.1').retry, undefined)
})

test('an address is banned after its failures; other addresses are not', () => {
  const { attempt, events, advance } = guardWith(ban)
  for (let i = 0; i < 3; i++) attempt('198.51.100.1')
  const held = attempt('198.51.100.1')
  assert.equal(held.reason, 'ip-login-banned')
  assert.equal(held.retry, 900)
  assert.equal(attempt('198.51.100.2').retry, undefined)
  assert.deepEqual(events, ['login-ip-ban'])
  advance(900)
  assert.equal(attempt('198.51.100.1', { failed: false }).retry, undefined)
})

test('CAPTCHA-stage rejections count toward the address ban', () => {
  const { attempt } = guardWith(ban)
  for (let i = 0; i < 3; i++) attempt('198.51.100.1', { captcha: true })
  assert.equal(attempt('198.51.100.1').reason, 'ip-login-banned')
})

test('failures past the CAPTCHA from many addresses pause every sign-in', () => {
  const { attempt, events, advance } = guardWith(pause)
  for (let i = 1; i <= 5; i++) attempt('198.51.100.' + i)
  const held = attempt('203.0.113.9', { failed: false })
  assert.equal(held.reason, 'global-login-paused')
  assert.equal(held.retry, 60)
  assert.deepEqual(events, ['login-global-pause'])
  advance(60)
  assert.equal(attempt('203.0.113.9', { failed: false }).retry, undefined)
})

test('CAPTCHA-stage rejections do not pause sign-in for everyone', () => {
  const { attempt, events } = guardWith(pause)
  for (let i = 1; i <= 50; i++) attempt('198.51.100.' + i, { captcha: true })
  assert.equal(attempt('203.0.113.9', { failed: false }).retry, undefined)
  assert.deepEqual(events, [])
})

test('an allowlisted address is not held by the global pause but keeps its own ban', () => {
  const { attempt } = guardWith({ ...ban, ...pause, LOGIN_IP_FAILURE_LIMIT: '10' })
  for (let i = 1; i <= 5; i++) attempt('198.51.100.' + i)
  assert.equal(attempt('203.0.113.9', { failed: false }).reason, 'global-login-paused')
  assert.equal(attempt('192.0.2.7', { failed: false, allowlisted: true }).retry, undefined)
  const { attempt: fresh } = guardWith(ban)
  for (let i = 0; i < 3; i++) fresh('192.0.2.7', { allowlisted: true })
  assert.equal(fresh('192.0.2.7', { allowlisted: true }).reason, 'ip-login-banned')
})

test('attempts in flight are reserved against the limits', () => {
  const { guard } = guardWith(pause)
  const open = []
  for (let i = 1; i <= 5; i++) open.push(guard.admit(req('198.51.100.' + i), '198.51.100.' + i))
  assert.ok(open.every(a => !a.retry))
  assert.equal(guard.admit(req('198.51.100.9'), '198.51.100.9').reason, 'login-busy')
  assert.equal(guard.admit(req('192.0.2.7'), '192.0.2.7', { allowlisted: true }).retry, undefined)
})

// Through the extension: the allowlist is matched on the verified client IP
// only, and the CAPTCHA stage is told apart from later failures.
const env = {
  ...functionalLimits,
  ...pause,
  ...ban,
  ENABLE_AUTH: '1',
  SERVER_PASS: 'x',
  HOST: '127.0.0.1',
  PORT: '5577',
  CAPTCHA_TYPE: 'image',
  PLUS_LOGIN_IP_SOURCE: 'direct',
  ENABLE_IP_WHITELIST: '1',
  IP_WHITELIST: '192.0.2.7',
  LOGIN_IP_FAILURE_LIMIT: '10'
}

// One sign-in as the host runs it: beforePassword, then a 401 when it or
// the host's password check refuses.
async function signIn(login, ip, { headers = {}, passwordWrong = false } = {}) {
  const res = Object.assign(new EventEmitter(), {
    statusCode: 200,
    writableFinished: false,
    set() {
      return this
    },
    status(code) {
      this.statusCode = code
      return this
    },
    json() {
      this.finish()
      return this
    },
    getHeader() {},
    finish() {
      this.writableFinished = true
      this.emit('finish')
    }
  })
  const request = { socket: { remoteAddress: ip }, headers, rawHeaders: Object.entries(headers).flat(), body: {}, res }
  const ready = await login.beforePassword(request)
  if (res.writableFinished) return res.statusCode
  const ok = ready && !passwordWrong && (await login.verify(request, res))
  res.statusCode = ok ? 200 : 401
  res.finish()
  return res.statusCode
}

test('extension: missing CAPTCHAs ban the address but never pause everyone', async () => {
  const { login } = createExtension({ ...env, LOGIN_IP_FAILURE_LIMIT: '3' })
  for (let i = 1; i <= 20; i++) assert.equal(await signIn(login, '198.51.100.' + i), 401)
  for (let i = 0; i < 2; i++) assert.equal(await signIn(login, '198.51.100.1'), 401)
  assert.equal(await signIn(login, '198.51.100.1'), 429)
  assert.equal(await signIn(login, '203.0.113.9'), 401, 'a fresh address is refused for its CAPTCHA, not paused')
})

test('extension: an allowlisted administrator signs in during a pause; forged headers gain nothing', async () => {
  const { login } = createExtension(env)
  // Failures past the CAPTCHA stage: the allowlisted address skips the
  // CAPTCHA, so its wrong passwords stand in for an attack that solves them.
  const attacker = '192.0.2.7'
  for (let i = 0; i < 5; i++) assert.equal(await signIn(login, attacker, { passwordWrong: true }), 401)
  assert.equal(await signIn(login, '203.0.113.9'), 429, 'everyone else is paused')
  assert.equal(await signIn(login, '192.0.2.7'), 200, 'the allowlisted address is not')
  assert.equal(await signIn(login, '203.0.113.9', { headers: { 'x-forwarded-for': '192.0.2.7' } }), 429, 'a forged forwarding header is not allowlisted')
})

test('D51 extension: sign-in limits per client and the account backoff answer 429 with Retry-After', async () => {
  const { createProtection } = await import('../limits/engine.js')
  let now = 1_000_000
  const settings = { ENABLE_AUTH: '1', SERVER_PASS: 'x', CAPTCHA_TYPE: 'none', PLUS_LOGIN_IP_SOURCE: 'direct', ENABLE_LOGIN_IP_BAN: '1', LOGIN_IP_FAILURE_LIMIT: '20', ENABLE_LOGIN_GLOBAL_PAUSE: '0' }
  const protection = createProtection({ env: settings, clock: () => now })
  const { login } = createExtension(settings, { securityState: { protection } })
  assert.equal(await signIn(login, '198.51.100.1', { passwordWrong: true }), 401)
  assert.equal(await signIn(login, '198.51.100.1', { passwordWrong: true }), 401)
  assert.equal(await signIn(login, '198.51.100.1'), 429, 'two attempts a second per client')
  assert.equal(await signIn(login, '198.51.100.2', { passwordWrong: true }), 401, 'another client is not held')
  now += 1000
  // Five counted failures (three above, two here) arm the account backoff
  // for every client.
  for (let i = 3; i <= 4; i++) assert.equal(await signIn(login, '198.51.100.' + i, { passwordWrong: true }), 401)
  assert.equal(await signIn(login, '203.0.113.9'), 429, 'the right password waits for the backoff')
  assert.ok(protection.snapshot().account.backoff >= 1)
  now += 2000
  assert.equal(await signIn(login, '203.0.113.9'), 200)
  assert.equal(protection.snapshot().account.backoff, 0, 'a success clears it')
})
