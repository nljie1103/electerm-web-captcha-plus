import { test } from 'node:test'
import assert from 'node:assert/strict'
import { randomBytes } from 'node:crypto'
import { createExtension } from '../index.js'
import { createProtection } from '../limits/engine.js'

// F1 regression: behind a reverse proxy every visitor shares the TCP peer
// 127.0.0.1. CAPTCHA issuance limits must use the verified client address.
// The engine runs on a test clock, so the per-second and per-minute windows
// are exact (docs/rate-limiting.md).
const token = randomBytes(32).toString('hex')
const proxied = {
  ENABLE_AUTH: '1',
  SERVER_PASS: 'fixture-password',
  PLUS_LOGIN_IP_SOURCE: 'trusted-proxy',
  PLUS_TRUSTED_PROXY_IPS: '127.0.0.1',
  PLUS_TRUSTED_PROXY_TOKEN: token,
  // An external Tianai endpoint keeps the embedded Java service from starting.
  TIANAI_URL: 'http://127.0.0.1:1',
  TIANAI_TOKEN: 'unused'
}
const character = async () => ({ answer: 'ABCD2', publicData: { type: 'image', image: 'data:,' } })
const turnstile = { publicConfig: { sitekey: 'fixture' }, verify: async () => true }

function request(headers, peer = '127.0.0.1') {
  const all = { origin: 'https://electerm.example', ...headers }
  return { body: { browser: true }, headers: all, rawHeaders: Object.entries(all).flat(), socket: { remoteAddress: peer } }
}
const viaProxy = visitor => request({ 'x-electerm-client-ip': visitor, 'x-electerm-proxy-token': token })
function response() {
  const res = { code: 200, headers: {} }
  res.set = (key, value) => {
    if (typeof key === 'string') res.headers[key] = value
    return res
  }
  res.status = (code) => {
    res.code = code
    return res
  }
  res.json = () => res
  res.sendStatus = (code) => {
    res.code = code
    return res
  }
  res.cookie = () => res
  return res
}
// An extension whose protection engine reads `clock.now`.
function extension(env, options = {}) {
  const clock = { now: 1_000_000 }
  const settings = { ...proxied, ...env }
  const protection = createProtection({ env: settings, clock: () => clock.now })
  const { login } = createExtension(settings, { ...options, securityState: { protection } })
  return { login, clock, protection }
}
async function challenge(login, req) {
  const res = response()
  await login.challenge(req, res)
  return res
}

test('verified visitors behind a trusted proxy have separate issuance limits', async () => {
  const { login } = extension({ CAPTCHA_TYPE: 'image' }, { characterFactory: character })
  for (let i = 1; i <= 8; i++) assert.equal((await challenge(login, viaProxy('198.51.100.' + i))).code, 200)
  const administrator = await challenge(login, viaProxy('203.0.113.5'))
  assert.equal(administrator.code, 200, 'another verified visitor must not inherit the shared peer bucket')
})

test('one verified visitor is limited to two new challenges a second and eight a minute', async () => {
  const { login, clock } = extension({ CAPTCHA_TYPE: 'image' }, { characterFactory: character })
  const visitor = () => challenge(login, viaProxy('198.51.100.7'))
  assert.equal((await visitor()).code, 200)
  assert.equal((await visitor()).code, 200)
  const third = await visitor()
  assert.equal(third.code, 429)
  assert.equal(third.headers['Retry-After'], '1')
  for (let i = 0; i < 6; i++) {
    clock.now += 1000
    assert.equal((await visitor()).code, 200)
  }
  clock.now += 1000
  const ninth = await visitor()
  assert.equal(ninth.code, 429)
  // The oldest of the eight leaves the minute window 53 seconds from now.
  assert.equal(ninth.headers['Retry-After'], '53')
  assert.equal((await challenge(login, viaProxy('198.51.100.8'))).code, 200)
  clock.now += 53_000
  assert.equal((await visitor()).code, 200)
})

test('a forged client address without the proxy proof shares the peer bucket', async () => {
  const { login } = extension({ CAPTCHA_TYPE: 'image' }, { characterFactory: character })
  const forged = visitor => request({ 'x-electerm-client-ip': visitor, 'x-electerm-proxy-token': '0'.repeat(64) })
  assert.equal((await challenge(login, forged('198.51.100.1'))).code, 200)
  assert.equal((await challenge(login, forged('198.51.100.2'))).code, 200)
  assert.equal((await challenge(login, forged('198.51.100.99'))).code, 429)
})

test('cloud-only challenges do not consume the local rendering budget', async () => {
  const { login, clock, protection } = extension({ CAPTCHA_TYPE: 'turnstile' }, { cloudProvider: turnstile })
  for (let i = 0; i < 40; i++) {
    if (i % 10 === 0) clock.now += 1000
    assert.equal((await challenge(login, viaProxy('198.51.100.' + (1 + i)))).code, 200, 'visitor ' + i)
  }
  assert.equal(protection.snapshot().utilization.render.lastMinute, 0)
})

test('rendered challenges keep a global rendering budget', async () => {
  const { login, clock, protection } = extension({ CAPTCHA_TYPE: 'image', RL_RENDER_PER_SECOND: '5', RL_RENDER_PER_MINUTE: '5' }, { characterFactory: character })
  for (let i = 1; i <= 5; i++) assert.equal((await challenge(login, viaProxy('198.51.100.' + i))).code, 200)
  clock.now += 1000
  const refused = await challenge(login, viaProxy('198.51.100.6'))
  assert.equal(refused.code, 429)
  assert.equal(refused.headers['Retry-After'], '59')
  assert.deepEqual(protection.snapshot().stats.events.map(e => e.reason), ['render-budget'])
})

test('all visitors together are limited to the global issuance budget', async () => {
  const { login, clock } = extension({ CAPTCHA_TYPE: 'turnstile' }, { cloudProvider: turnstile })
  for (let i = 1; i <= 10; i++) assert.equal((await challenge(login, viaProxy('198.51.100.' + i))).code, 200)
  assert.equal((await challenge(login, viaProxy('198.51.100.11'))).code, 429)
  for (let s = 0; s < 5; s++) {
    clock.now += 1000
    for (let i = 0; i < 10; i++) assert.equal((await challenge(login, viaProxy('198.51.' + (101 + s) + '.' + (1 + i)))).code, 200)
  }
  clock.now += 1000
  // Sixty in the last minute: the per-minute global limit applies to fresh
  // visitors whose own budgets are untouched.
  assert.equal((await challenge(login, viaProxy('203.0.113.200'))).code, 429)
})
