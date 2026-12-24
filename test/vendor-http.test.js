// The HTTP client of the commercial verification APIs against a real local
// TLS server: connections are shared and opened ahead of time, tokens and
// answers are not, and a single-use token is never sent twice.
import assert from 'node:assert/strict'
import { execFileSync } from 'node:child_process'
import { once } from 'node:events'
import { mkdtempSync, readFileSync, rmSync } from 'node:fs'
import https from 'node:https'
import net from 'node:net'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { after, before, beforeEach, test } from 'node:test'
import { setTimeout as delay } from 'node:timers/promises'
import { createHCaptcha } from '../captcha/hcaptcha.js'
import { createTurnstile } from '../captcha/turnstile.js'
import { vendorAgent, vendorRequest } from '../captcha/vendor-http.js'

const dir = mkdtempSync(join(tmpdir(), 'vendor-http-'))
let server
let port
let connections = 0
let handled = []
let answer = (req, res) => res.end('{"success":true}')
const url = (path = '/siteverify') => 'https://localhost:' + port + path
const post = (body, options) => vendorRequest(url(), { method: 'POST', body: new URLSearchParams(body), signal: AbortSignal.timeout(4000), ...options })

before(async () => {
  execFileSync('openssl', ['req', '-x509', '-newkey', 'ec', '-pkeyopt', 'ec_paramgen_curve:prime256v1', '-nodes', '-keyout', join(dir, 'k'), '-out', join(dir, 'c'), '-days', '2', '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost'], { stdio: 'ignore' })
  const cert = readFileSync(join(dir, 'c'))
  server = https.createServer({ key: readFileSync(join(dir, 'k')), cert }, async (req, res) => {
    let body = ''
    for await (const chunk of req) body += chunk
    handled.push({ method: req.method, url: req.url, type: req.headers['content-type'], body: new URLSearchParams(body) })
    answer(req, res)
  })
  server.on('secureConnection', () => connections++)
  server.listen(0, '127.0.0.1')
  await once(server, 'listening')
  port = server.address().port
  Object.assign(vendorAgent.options, { ca: cert, family: 4 })
})
beforeEach(() => {
  vendorAgent.closeIdle()
  connections = 0
  handled = []
  answer = (req, res) => res.end('{"success":true}')
})
after(() => {
  vendorAgent.closeIdle()
  server.closeAllConnections()
  server.close()
  rmSync(dir, { recursive: true, force: true })
})

test('verifications one after another share a connection; every token is its own request', async () => {
  for (const response of ['first', 'second', 'third']) {
    const result = await post({ secret: 's', response })
    assert.deepEqual([result.ok, result.status, await result.json()], [true, 200, { success: true }])
  }
  assert.equal(connections, 1)
  assert.deepEqual(handled.map(r => r.body.get('response')), ['first', 'second', 'third'])
  assert.equal(handled[0].type, 'application/x-www-form-urlencoded;charset=UTF-8')
})

test('a connection opened in advance carries the next request, and is opened once', async () => {
  for (let i = 0; i < 5; i++) vendorRequest.warm(url('/'))
  while (!connections) await delay(5)
  assert.equal(handled.length, 0, 'nothing is sent in advance')
  await post({ response: 'token' })
  vendorRequest.warm(url('/'))
  await delay(50)
  assert.equal(connections, 1, 'an idle connection is reused instead of opening another')
})

test('opening a connection in advance never fails the visitor', async () => {
  const closed = net.createServer().listen(0, '127.0.0.1')
  await once(closed, 'listening')
  const gone = closed.address().port
  closed.close()
  await once(closed, 'close')
  vendorRequest.warm('https://localhost:' + gone + '/')
  await delay(50)
  await assert.rejects(vendorRequest('https://localhost:' + gone + '/', { signal: AbortSignal.timeout(2000) }))
})

test('a token that may have arrived is not sent again; with an idempotency key it is, once', async () => {
  answer = req => req.socket.destroy()
  await assert.rejects(post({ response: 'single-use' }), error => error.sent === true)
  assert.equal(handled.length, 1)
  await assert.rejects(post({ response: 'repeatable' }, { idempotent: true }))
  assert.equal(handled.length, 3, 'one repetition, never a loop')
  let failures = 1
  answer = (req, res) => failures-- > 0 ? req.socket.destroy() : res.end('{"success":true}')
  assert.equal((await post({ response: 'repeatable' }, { idempotent: true })).ok, true)
})

test('a request that never left is sent again once', async () => {
  // The first connection dies before its TLS handshake, so nothing was sent.
  let attempts = 0
  const flaky = net.createServer((socket) => {
    if (++attempts === 1) return socket.destroy()
    const upstream = net.connect(port, '127.0.0.1')
    socket.pipe(upstream).pipe(socket)
    for (const s of [socket, upstream]) s.on('error', () => {})
  }).listen(0, '127.0.0.1')
  await once(flaky, 'listening')
  const result = await vendorRequest('https://localhost:' + flaky.address().port + '/', { method: 'POST', body: 'token', signal: AbortSignal.timeout(4000) })
  assert.equal(result.ok, true)
  assert.deepEqual([attempts, handled.length], [2, 1])
  flaky.close()
})

test('the caller\'s deadline ends a request and its repetition', async () => {
  answer = () => {}
  const started = performance.now()
  await assert.rejects(post({ response: 'slow' }, { idempotent: true, signal: AbortSignal.timeout(150) }), error => ['AbortError', 'TimeoutError'].includes(error.name))
  assert.ok(performance.now() - started < 1000)
  assert.equal(handled.length, 1)
})

test('redirects, oversized and malformed answers are errors, never a success', async () => {
  answer = (req, res) => res.writeHead(302, { Location: url('/elsewhere') }).end()
  await assert.rejects(post({ response: 'x' }), /redirect/)
  answer = (req, res) => res.end('x'.repeat(300 * 1024))
  await assert.rejects(post({ response: 'x' }), /too large/)
  answer = (req, res) => res.end('<html>')
  await assert.rejects((await post({ response: 'x' })).json(), SyntaxError)
  assert.equal(handled.length, 3)
})

test('Turnstile sends one idempotency key per token; providers without one never repeat', async () => {
  const id = 'a'.repeat(64)
  const direct = Object.assign((target, options) => vendorRequest(url(new URL(target).pathname), options), {})
  answer = req => req.socket.destroy()
  const codes = []
  const turnstile = createTurnstile({ TURNSTILE_SITE_KEY: 'fixture-site-key', TURNSTILE_SECRET_KEY: 'fixture-secret-key', TURNSTILE_HOSTNAME: 'fixture.example' }, direct)
  assert.equal(await turnstile.verify({ token: 'one' }, '192.0.2.1', id, code => codes.push(code)), false)
  assert.equal(handled.length, 2)
  const keys = handled.map(r => r.body.get('idempotency_key'))
  assert.match(keys[0], /^[0-9a-f-]{36}$/)
  assert.equal(keys[0], keys[1])
  await turnstile.verify({ token: 'two' }, '192.0.2.1', id)
  assert.notEqual(handled[2].body.get('idempotency_key'), keys[0])
  handled = []
  const hcaptcha = createHCaptcha({ HCAPTCHA_SITE_KEY: '12345678-1234-1234-1234-123456789abc', HCAPTCHA_SECRET_KEY: 'fixture-secret-key-0001' }, direct)
  assert.equal(await hcaptcha.verify({ token: 'one' }, '192.0.2.1', id, code => codes.push(code)), false)
  assert.equal(handled.length, 1)
  assert.deepEqual(codes, ['turnstile-service-unavailable', 'captcha-unavailable'])
})
