// CAPTCHA bypass regression matrix against the real host's browser-auth:
// policy never depends on Host, Origin, Referer, forwarding headers or a
// CDN, and every provider failure is a refusal (fail closed).
import test from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { createServer } from 'node:http'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'
import { join } from 'node:path'
import { host } from './host.js'
import { createExtension } from '../index.js'
import { functionalLimits } from './limits-env.js'

const requireHost = createRequire(join(host, 'package.json'))
const express = requireHost('express')
const expressWs = requireHost('express-ws')
const WebSocket = requireHost('ws')
const { createBrowserAuth } = await import(pathToFileURL(join(host, 'src/app/lib/browser-auth.js')))

const origin = 'https://terminal.example'
const base = { ...functionalLimits, ENABLE_AUTH: '1', HOST: '127.0.0.1', SERVER_PASS: 'fixture-password', PUBLIC_ORIGIN: origin }

async function fixture(t, settings, options = {}) {
  const app = express()
  const server = createServer(app).listen(0, '127.0.0.1')
  await once(server, 'listening')
  const all = { ...base, PORT: server.address().port, ...settings }
  const { login } = createExtension(all, options)
  const auth = createBrowserAuth(all, '/app', { loginExtension: login })
  const { getWss } = expressWs(app, server, { wsOptions: { verifyClient: auth.verifyClient } })
  app.use(express.json())
  app.post('/app/login', auth.login)
  app.post('/app/login/challenge', auth.challenge)
  app.get('/app/private', auth.requireSession, (req, res) => res.json(req.auth))
  app.ws('/app/socket', ws => ws.on('message', data => ws.send(data)))
  t.after(() => {
    for (const ws of getWss().clients) ws.terminate()
    server.close()
  })
  const url = 'http://127.0.0.1:' + server.address().port + '/app'
  const post = (path, body, headers = {}) => fetch(url + path, { method: 'POST', headers: { origin, 'content-type': 'application/json', ...headers }, body: JSON.stringify(body) })
  const socket = headers => new Promise((resolve) => {
    const ws = new WebSocket(url.replace('http:', 'ws:') + '/socket', { origin, headers })
    ws.on('open', () => resolve('open'))
    ws.on('error', () => resolve('refused'))
    ws.on('unexpected-response', () => resolve('refused'))
  })
  return { post, socket }
}

// Headers an attacker controls. None may change whether CAPTCHA is required.
const forged = [
  { host: 'localhost' },
  { host: 'internal.invalid:5577' },
  { referer: origin + '/' },
  { 'x-forwarded-for': '127.0.0.1' },
  { 'x-forwarded-for': '203.0.113.24, 127.0.0.1' },
  { 'x-real-ip': '127.0.0.1' },
  { 'x-forwarded-host': 'terminal.example', 'x-forwarded-proto': 'https' },
  { forwarded: 'for=127.0.0.1;proto=https' },
  { 'cf-connecting-ip': '203.0.113.24', 'true-client-ip': '203.0.113.24', 'cf-ray': '0' },
  { 'x-electerm-client-ip': '203.0.113.24' },
  { 'x-electerm-client-ip': '203.0.113.24', 'x-electerm-proxy-token': 'a'.repeat(64) }
]

for (const mode of [{}, { PLUS_LOGIN_IP_SOURCE: 'direct' }, { PLUS_LOGIN_IP_SOURCE: 'trusted-proxy', PLUS_TRUSTED_PROXY_IPS: '127.0.0.1', PLUS_TRUSTED_PROXY_TOKEN: 'b'.repeat(64) }]) {
  test('no request header skips the CAPTCHA (' + (mode.PLUS_LOGIN_IP_SOURCE || 'no IP source') + ', allowlist on loopback and the visitor)', async (t) => {
    const allowlist = mode.PLUS_LOGIN_IP_SOURCE ? { ENABLE_IP_WHITELIST: '1', IP_WHITELIST: '127.0.0.1,203.0.113.24' } : {}
    for (const headers of forged) {
      // A fresh host each time: its own backoff would otherwise answer 429 first.
      const f = await fixture(t, { CAPTCHA_TYPE: 'image', ...mode, ...allowlist }, { captchaFactory: () => ({ answer: 'ABCDE', publicData: { type: 'image' } }) })
      const challenge = await (await f.post('/login/challenge', {}, headers)).json()
      assert.notEqual(challenge.ipWhitelisted, true, JSON.stringify(headers))
      assert.equal(challenge.type, 'image', JSON.stringify(headers))
      const login = await f.post('/login', { password: base.SERVER_PASS }, headers)
      assert.equal(login.status, 401, JSON.stringify(headers))
      assert.equal(login.headers.get('set-cookie'), null)
    }
  })
}

const failures = {
  'verify throws (network, DNS or TLS error)': async () => {
    throw new Error('ENOTFOUND')
  },
  'verify times out': () => new Promise(resolve => setTimeout(() => resolve(false), 50)),
  'unexpected response': async () => ({ success: 'yes' }),
  'provider says no': async () => false,
  'undefined result': async () => undefined
}

const image = () => ({ answer: 'ABCD2', publicData: { type: 'image' } })

// Solve the image part, then submit the commercial part's token.
async function cloudAttempt(f, token) {
  const generated = await f.post('/login/challenge', { browser: true })
  const cookie = generated.headers.get('set-cookie').split(';')[0]
  const challenge = await generated.json()
  const part = type => challenge.challenges.find(p => p.type === type)
  const verify = (type, proof) => f.post('/login/challenge', { action: 'verify', captchaId: challenge.id, part: type, partId: part(type).id, proof }, { cookie })
  assert.equal((await verify('image', 'ABCD2')).status, 200)
  const result = await verify('turnstile', { token })
  const body = result.status === 200 ? await result.json() : {}
  return { status: result.status, receipt: body.receipt, cookie, id: challenge.id }
}

for (const [name, verify] of Object.entries(failures)) {
  test('commercial provider failure is a refusal: ' + name, async (t) => {
    const f = await fixture(t, { CAPTCHA_TYPE: 'image,turnstile' }, { characterFactory: async () => image(), cloudProviders: { turnstile: { publicConfig: { sitekey: 'fixture' }, verify } } })
    const attempt = await cloudAttempt(f, 'fixture-token')
    assert.notEqual(attempt.status, 200)
    assert.equal(attempt.receipt, undefined)
    assert.equal((await f.post('/login', { password: base.SERVER_PASS, captchaId: attempt.id }, { cookie: attempt.cookie })).status, 401)
  })
}

test('a provider token is accepted once (replay is refused)', async (t) => {
  const f = await fixture(t, { CAPTCHA_TYPE: 'image,turnstile' }, { characterFactory: async () => image(), cloudProviders: { turnstile: { publicConfig: { sitekey: 'fixture' }, verify: async () => true } } })
  const first = await cloudAttempt(f, 'same-token')
  assert.equal(first.status, 200)
  assert.match(first.receipt, /^[a-f0-9]{64}$/)
  const replay = await cloudAttempt(f, 'same-token')
  assert.notEqual(replay.status, 200)
})

// v0.13.0: rejected tokens used to stay in the bounded replay record for ten
// minutes, so 8192 garbage tokens refused every honest verification.
test('a rejected provider token is not kept in the replay record', async (t) => {
  let accept = false
  const f = await fixture(t, { CAPTCHA_TYPE: 'image,turnstile' }, { characterFactory: async () => image(), cloudProviders: { turnstile: { publicConfig: { sitekey: 'fixture' }, verify: async () => accept } } })
  const rejected = await cloudAttempt(f, 'later-valid-token')
  assert.notEqual(rejected.status, 200)
  accept = true
  const accepted = await cloudAttempt(f, 'later-valid-token')
  assert.equal(accepted.status, 200)
  const replay = await cloudAttempt(f, 'later-valid-token')
  assert.notEqual(replay.status, 200)
})

test('the same provider token sent twice at once is accepted once', async (t) => {
  let calls = 0
  const f = await fixture(t, { CAPTCHA_TYPE: 'image,turnstile' }, { characterFactory: async () => image(), cloudProviders: { turnstile: { publicConfig: { sitekey: 'fixture' }, verify: async () => {
    calls++
    await new Promise(resolve => setTimeout(resolve, 50))
    return true
  } } } })
  const results = await Promise.all([cloudAttempt(f, 'parallel-token'), cloudAttempt(f, 'parallel-token')])
  assert.equal(results.filter(r => r.status === 200).length, 1)
  assert.equal(calls, 1)
})

test('Tianai unavailable: no challenge, no sign-in', async (t) => {
  const f = await fixture(t, { CAPTCHA_TYPE: 'tianai' }, { tianaiProvider: { generate: async () => {
    throw new Error('ECONNREFUSED')
  }, verify: async () => true } })
  assert.equal((await f.post('/login/challenge', {})).status, 503)
  assert.equal((await f.post('/login', { password: base.SERVER_PASS })).status, 401)
})

test('invalid security configuration stops the extension from loading', () => {
  for (const bad of [
    { CAPTCHA_TYPE: 'no-such-provider' },
    { PLUS_LOGIN_IP_SOURCE: 'xff' },
    { PLUS_LOGIN_IP_SOURCE: 'trusted-proxy', PLUS_TRUSTED_PROXY_IPS: '192.0.2.0/24' },
    { ENABLE_IP_WHITELIST: '1', IP_WHITELIST: '203.0.113.24' }
  ]) {
    assert.throws(() => createExtension({ ...base, PORT: 1, ...bad }), JSON.stringify(bad))
  }
})

test('WebSocket needs a signed-in session whatever the headers say', async (t) => {
  const f = await fixture(t, { CAPTCHA_TYPE: 'image' }, { captchaFactory: () => ({ answer: 'ABCDE', publicData: { type: 'image' } }) })
  for (const headers of [{}, ...forged.slice(0, 4), { cookie: 'electerm_session=forged' }]) {
    assert.equal(await f.socket(headers), 'refused', JSON.stringify(headers))
  }
})
