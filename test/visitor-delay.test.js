// Whose failed sign-ins make whom wait (login/visitor-budget.js), with the
// official host's own sign-in code and its Express.
import test from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { createServer, request } from 'node:http'
import { createRequire } from 'node:module'
import net from 'node:net'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { host } from './host.js'
import { assertCompatibleHost, hostFacts } from '../host-guard.js'
import { browserAuthWithUncountedErrors, hostFiles } from '../host-compat.js'
import { createExtension } from '../index.js'
import { createProtection } from '../limits/engine.js'
import { createVisitorBackoff, visitorBackoff } from '../limits/visitor-backoff.js'

const express = createRequire(join(host, 'package.json'))('express')
const { createBrowserAuth } = await import(pathToFileURL(join(host, hostFiles.browserAuth)))
const token = 'a'.repeat(64)
const origin = 'https://terminal.example'
const proxied = { PLUS_LOGIN_IP_SOURCE: 'trusted-proxy', PLUS_TRUSTED_PROXY_IPS: '127.0.0.1', PLUS_TRUSTED_PROXY_TOKEN: token }
const noLimits = { RL_IP_LOGIN_PER_SECOND: '0', RL_IP_LOGIN_PER_MINUTE: '0', RL_IP_ISSUE_PER_SECOND: '0', RL_IP_ISSUE_PER_MINUTE: '0' }
const A = '203.0.113.1', B = '203.0.113.2', admin = '203.0.113.9'

test.before(() => {
  assertCompatibleHost(host)
  for (const name of ['warn', 'error']) console[name] = () => {}
})

async function start(t, extra = {}, options = {}) {
  const env = { ENABLE_AUTH: '1', HOST: '127.0.0.1', SERVER_PASS: 'right', PUBLIC_ORIGIN: origin, CAPTCHA_TYPE: 'none', ...noLimits, ENABLE_IP_WHITELIST: '1', IP_WHITELIST: admin, ...proxied, ...extra }
  const app = express()
  app.use(express.json())
  const extension = createExtension(env, { hostFacts, ...options })
  const auth = createBrowserAuth(env, '', { loginExtension: extension.login })
  app.post('/api/login', auth.login)
  app.post('/api/login/challenge', auth.challenge)
  await extension.appExtend(app, auth.requireSession, (error, req, res, next) => next(error))
  const server = createServer(app).listen(0, '0.0.0.0')
  await once(server, 'listening')
  t.after(() => {
    server.closeAllConnections()
    server.close()
  })
  const { port } = server.address()
  const headers = ip => ({ origin, 'content-type': 'application/json', ...(ip && { 'x-electerm-proxy-token': token, 'x-electerm-client-ip': ip }) })
  // from: the address the connection comes from, as without a proxy.
  const post = (ip, body, path = '/api/login', from = '127.0.0.1') => new Promise((resolve, reject) => {
    const req = request({ host: from === '127.0.0.1' ? from : '127.0.0.1', port, path, method: 'POST', localAddress: from, headers: headers(ip), agent: false }, async (res) => {
      let text = ''
      for await (const chunk of res) text += chunk
      resolve({ status: res.statusCode, wait: Number(res.headers['retry-after'] || 0), text, cookie: res.headers['set-cookie'] })
    })
    req.on('error', reject)
    req.end(JSON.stringify(body))
  })
  const wrong = async (ip, times, from) => {
    const seen = []
    for (let i = 0; i < times; i++) seen.push((await post(ip, { password: 'wrong' }, undefined, from)).status)
    return seen
  }
  return { post, wrong, port, headers }
}
const fiveThenWait = [401, 401, 401, 401, 401, 429]

test('the host does not count a hook that throws, and counts every refusal', async () => {
  // What host-compat.js relies on, without any code of this extension.
  const outcome = async (beforePassword) => {
    const app = express()
    app.use(express.json())
    const auth = createBrowserAuth({ ENABLE_AUTH: '1', HOST: '127.0.0.1', SERVER_PASS: 'right', PUBLIC_ORIGIN: origin }, '', { loginExtension: { beforePassword, verify: () => true } })
    app.post('/api/login', auth.login)
    app.use((error, req, res, next) => res.headersSent ? next(error) : res.sendStatus(401))
    const server = createServer(app).listen(0, '127.0.0.1')
    await once(server, 'listening')
    const post = () => fetch(`http://127.0.0.1:${server.address().port}/api/login`, { method: 'POST', headers: { origin, 'content-type': 'application/json' }, body: '{"password":"right"}' }).then(r => r.status)
    const seen = []
    for (let i = 0; i < 7; i++) seen.push(await post())
    server.close()
    return seen
  }
  assert.deepEqual(await outcome(() => false), [...fiveThenWait, 429])
  assert.deepEqual(await outcome(() => Promise.reject(new Error('refused'))), Array(7).fill(401))
})

test('behind a proxy that proves addresses, only the visitor who failed waits', async (t) => {
  const { post, wrong } = await start(t)
  assert.deepEqual(await wrong(A, 6), fiveThenWait)
  const held = await post(A, { password: 'right' })
  assert.equal(held.status, 429, 'the right password does not end the wait')
  assert.ok(held.wait >= 1)
  assert.equal((await post(B, { password: 'right' })).status, 200)
  assert.equal((await post(admin, { password: 'right' })).status, 200)
  assert.equal((await post(A, { password: 'right' })).status, 429, 'and nobody else ends it')
  // B's own failures start from zero, and a refusal looks like the host's.
  const refused = await post(B, { password: 'wrong' })
  assert.deepEqual([refused.status, refused.text, refused.cookie], [401, 'Unauthorized', undefined])
})

test('without a proved address, everybody behind the proxy still shares the host\'s wait', async (t) => {
  const { post, wrong } = await start(t)
  // No proof, or a header the visitor wrote: the host counts them together.
  assert.deepEqual(await wrong(null, 5), fiveThenWait.slice(0, 5))
  assert.equal((await post(null, { password: 'right' })).status, 429)
  assert.equal((await post(A, { password: 'right' })).status, 429, 'the host refuses before it asks')
})

test('a host that is not known to behave this way keeps its own count', async (t) => {
  const { post, wrong } = await start(t, {}, { hostFacts: () => ({ uncountedErrors: false }) })
  assert.deepEqual(await wrong(A, 5), fiveThenWait.slice(0, 5))
  assert.equal((await post(B, { password: 'right' })).status, 429)
  assert.ok(browserAuthWithUncountedErrors.every(digest => /^[a-f0-9]{64}$/.test(digest)))
  assert.equal(hostFacts().uncountedErrors, true, 'this pinned host is')
})

test('with direct access each address has the host\'s own budget', async (t) => {
  // Loopback addresses are never a visitor's own for this extension, so its
  // wait for the whole account is off here.
  const { post, wrong } = await start(t, { PLUS_LOGIN_IP_SOURCE: 'direct', PLUS_TRUSTED_PROXY_TOKEN: '', RL_ACCOUNT_PROTECTION: '0' })
  assert.deepEqual(await wrong(null, 6, '127.0.0.2'), fiveThenWait)
  assert.equal((await post(null, { password: 'right' }, undefined, '127.0.0.3')).status, 200)
  assert.equal((await post(null, { password: 'right' }, undefined, '127.0.0.2')).status, 429)
})

test('refused CAPTCHAs and wrong codes count for their visitor as well', async (t) => {
  const captcha = await start(t, { CAPTCHA_TYPE: 'image' })
  for (let i = 0; i < 5; i++) assert.equal((await captcha.post(A, { password: 'right' })).status, 401)
  assert.equal((await captcha.post(A, { password: 'right' })).status, 429)
  assert.equal((await captcha.post(admin, { password: 'right' })).status, 200)

  const codes = []
  const mfa = await start(t, { ENABLE_EMAIL_2FA: '1', SMTP_HOST: 'mail.example', SMTP_FROM: 'login@example.com', AUTH_EMAIL: 'admin@example.com', EMAIL_RESEND_SECONDS: '30', MFA_MAX_ATTEMPTS: '10' }, { sendEmail: code => codes.push(code) })
  const step = JSON.parse((await mfa.post(A, { password: 'right' })).text)
  const wrongCode = String((Number(codes[0]) + 1) % 1e6).padStart(6, '0')
  for (let i = 0; i < 5; i++) assert.equal((await mfa.post(A, { password: 'right', challengeId: step.challengeId, emailCode: wrongCode })).status, 401)
  assert.equal((await mfa.post(A, { password: 'right', challengeId: step.challengeId, emailCode: codes[0] })).status, 429)
  assert.equal((await mfa.post(admin, { password: 'right' })).status, 200)
})

test('a sign-in that is abandoned while it is checked is not everybody\'s failure', async (t) => {
  let checks = 0
  const slow = { publicConfig: { siteKey: 'x' }, verify: () => new Promise(resolve => setTimeout(() => resolve(false), 80, checks++)) }
  const { post, port, headers } = await start(t, { CAPTCHA_TYPE: 'turnstile', TURNSTILE_SITE_KEY: 'x', TURNSTILE_SECRET_KEY: 'x', TURNSTILE_HOSTNAMES: 'terminal.example' }, { cloudProviders: { turnstile: slow } })
  for (let i = 0; i < 6; i++) {
    const { id } = JSON.parse((await post(A, { refresh: true }, '/api/login/challenge')).text)
    const body = JSON.stringify({ password: 'wrong', captchaId: id, captchaAnswer: { token: 'x'.repeat(20) + i } })
    const socket = net.connect(port, '127.0.0.1')
    await once(socket, 'connect')
    const lines = Object.entries(headers(A)).map(([name, value]) => `${name}: ${value}`)
    socket.write(['POST /api/login HTTP/1.1', 'host: x', ...lines, 'content-length: ' + body.length, '', body].join('\r\n'))
    await new Promise(resolve => setTimeout(resolve, 30))
    socket.destroy()
    await new Promise(resolve => setTimeout(resolve, 90))
  }
  assert.equal(checks, 5, 'the sixth was refused at once: they count for A')
  assert.equal((await post(admin, { password: 'right' })).status, 200)
})

test('the numbers are the host\'s', () => {
  let now = 1e9
  const backoff = createVisitorBackoff({ clock: () => now })
  const waits = []
  for (let i = 0; i < 13; i++) {
    now += backoff.wait(A) * 1000
    backoff.failed(A)
    waits.push(backoff.wait(A))
  }
  assert.deepEqual(waits, [0, 0, 0, 0, 1, 2, 4, 8, 16, 32, 60, 60, 60])
  assert.equal(backoff.wait(B), 0)
  assert.deepEqual(backoff.overview(), { tracked: 1, waiting: 1 })
  now += visitorBackoff.rememberMs
  backoff.failed(A)
  assert.equal(backoff.wait(A), 0, 'forgotten after a quarter of an hour')
  backoff.succeeded(A)
  assert.equal(backoff.overview().tracked, 0)
  // One network is one visitor, and a full table forgets nobody for a new one.
  backoff.failed('2001:db8::1')
  assert.equal(backoff.tracks('2001:db8::ffff'), true)
  for (let i = 0; i < visitorBackoff.capacity; i++) backoff.failed('127.0.' + (i >> 8) + '.' + (i & 255))
  assert.equal(backoff.tracks('192.0.2.1'), false)
  assert.equal(backoff.tracks('127.0.0.1'), true)
  assert.equal(backoff.tracks(undefined), false)
})

test('the account\'s own wait needs the failures of several visitors', () => {
  let now = 0
  const clock = () => now
  const fail = (protection, ip, verified = true) => {
    now += 2000
    const attempt = protection.login({ ip, verified })
    if (attempt.ok) attempt.finish({ failed: true })
    return attempt.ok
  }
  const one = createProtection({ env: noLimits, clock })
  for (let i = 0; i < 20; i++) assert.ok(fail(one, A))
  assert.equal(one.snapshot().account.backoff, 0)
  const many = createProtection({ env: noLimits, clock })
  for (const ip of [A, A, A, B, B, '203.0.113.3']) fail(many, ip)
  assert.equal(many.snapshot().account.backoff, 1)
  // Nobody knows whose failures these are.
  const unknown = createProtection({ env: noLimits, clock })
  for (let i = 0; i < 5; i++) fail(unknown, '127.0.0.1', false)
  assert.equal(unknown.snapshot().account.backoff, 1)
})
