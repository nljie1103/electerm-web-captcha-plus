import test from 'node:test'
import assert from 'node:assert/strict'
import { once } from 'node:events'
import { createServer } from 'node:http'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'
import { join } from 'node:path'
import { mkdtemp, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { makeCaptcha } from '../login/legacy-captcha.js'
import { TOTP, Secret } from 'otpauth'
import { host } from './host.js'
import { createExtension } from '../index.js'
import { functionalLimits } from './limits-env.js'

const requireHost = createRequire(join(host, 'package.json'))
const express = requireHost('express')
const expressWs = requireHost('express-ws')
const WebSocket = requireHost('ws')
const { createBrowserAuth } = await import(pathToFileURL(join(host, 'src/app/lib/browser-auth.js')))

const env = { ...functionalLimits, ENABLE_AUTH: '1', HOST: '127.0.0.1', PORT: '5577', SERVER_PASS: '1', PUBLIC_ORIGIN: 'https://terminal.example' }

async function fixture(t, options, overrides) {
  const app = express()
  const server = createServer(app).listen(0, '127.0.0.1')
  await once(server, 'listening')
  const port = server.address().port
  const settings = { ...env, PORT: port, ...overrides }
  if (settings.ENABLE_TOTP === '1') {
    settings.CAPTCHA_SETTINGS_DIR = await mkdtemp(join(tmpdir(), 'ext-auth-totp-'))
    t.after(() => rm(settings.CAPTCHA_SETTINGS_DIR, { recursive: true, force: true }))
  }
  const { login } = createExtension(settings, options)
  const auth = createBrowserAuth(settings, '/app', { loginExtension: login })
  const { getWss } = expressWs(app, server, { wsOptions: { verifyClient: auth.verifyClient } })
  getWss().prependListener('connection', auth.trackSocket)
  app.use(express.json())
  app.post('/app/login', auth.login)
  app.post('/app/login/challenge', auth.challenge)
  app.post('/app/logout', auth.logout)
  app.get('/app/private', auth.requireSession, (req, res) => res.json(req.auth))
  app.ws('/app/socket', ws => ws.on('message', data => ws.send(data)))
  t.after(() => {
    for (const ws of getWss().clients) ws.terminate()
    server.close()
  })
  const origin = 'http://127.0.0.1:' + port
  const url = origin + '/app'
  function post(path, body, headers = {}) {
    return fetch(url + path, {
      method: 'POST',
      headers: { 'origin': env.PUBLIC_ORIGIN, 'content-type': 'application/json', ...headers },
      body: JSON.stringify(body)
    })
  }
  async function socket(cookie, origin = env.PUBLIC_ORIGIN) {
    const ws = new WebSocket(url.replace('http:', 'ws:') + '/socket', { origin, headers: { cookie } })
    await once(ws, 'open')
    return ws
  }
  async function status(cookie) {
    return (await fetch(url + '/private', { headers: { cookie } })).status
  }
  return { post, socket, status, origin }
}

const totpSecret = 'GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ'
const totpEnv = { ENABLE_TOTP: '1', TOTP_SECRET: totpSecret }
const emailEnv = { ENABLE_EMAIL_2FA: '1', SMTP_HOST: 'mail.example', SMTP_FROM: 'login@example.com', AUTH_EMAIL: 'admin@example.com' }
const testTotp = new TOTP({ secret: Secret.fromBase32(totpSecret), digits: 6, period: 30, algorithm: 'SHA1' })
const currentTotp = () => testTotp.generate()

test('TOTP matches RFC 6238 SHA-1 test vector (six digits)', () => {
  assert.equal(testTotp.generate({ timestamp: 59000 }), '287082')
  assert.throws(() => createExtension({ ...env, ...totpEnv, TOTP_SECRET: 'ABC' }), /TOTP_SECRET/)
  assert.throws(() => createExtension({ ...env, ...totpEnv }), /persistent CAPTCHA_SETTINGS_DIR/)
  assert.throws(() => createExtension({ ...env, ...totpEnv, ENABLE_AUTH: '' }), /ENABLE_AUTH/)
  assert.throws(() => createExtension({ ...env, ENABLE_EMAIL_2FA: 'true' }), /SMTP_HOST/)
  assert.throws(() => createExtension({ ...env, CAPTCHA_TYPE: 'unknown' }), /CAPTCHA_TYPE/)
})

for (const type of ['image', 'slider']) {
  test(type + ' CAPTCHA provides raster images without an answer field', async () => {
    const { answer, publicData } = await makeCaptcha(type)
    assert.match(publicData.image, /^data:image\/png;base64,/)
    assert.equal(publicData.answer, undefined)
    if (type === 'slider') {
      assert.ok(answer >= 70)
      assert.match(publicData.piece, /^data:image\/png;base64,/)
    } else {
      assert.equal(answer.length, 5)
    }
  })

  test(type + ' CAPTCHA is mandatory, origin checked, single-use and server validated', async (t) => {
    const answer = type === 'image' ? 'ABCDE' : 123
    const f = await fixture(t, { captchaFactory: () => ({ answer, publicData: { type } }) }, { CAPTCHA_TYPE: type })
    assert.equal((await f.post('/login/challenge', {}, { origin: 'https://wrong.example' })).status, 403)
    assert.equal((await f.post('/login', { password: '1' })).status, 401)
    const c = await f.post('/login/challenge', {})
    assert.equal(c.headers.get('cache-control'), 'no-store')
    const { id } = await c.json()
    assert.equal((await f.post('/login', { password: '1', captchaId: id, captchaAnswer: type === 'image' ? 'WRONG' : 50 })).status, 401)
    assert.equal((await f.post('/login', { password: '1', captchaId: id, captchaAnswer: answer })).status, 401)
    const fresh = await (await f.post('/login/challenge', {})).json()
    const body = { password: '1', captchaId: fresh.id, captchaAnswer: answer }
    const success = await f.post('/login', body)
    assert.equal(success.status, 200)
    assert.equal(await f.status(success.headers.get('set-cookie').split(';')[0]), 200)
    assert.equal((await f.post('/login', body)).status, 401)
  })
}

test('both factors are required and pending challenge cannot authenticate HTTP or WebSocket', async (t) => {
  let emailCode
  const f = await fixture(t, { sendEmail: async (code) => {
    emailCode = code
  } }, { ...totpEnv, ...emailEnv })
  assert.equal((await f.post('/login', { password: 'bad' })).status, 401)
  assert.equal(emailCode, undefined)
  const start = await f.post('/login', { password: '1' })
  assert.equal(start.status, 202)
  assert.equal(start.headers.get('set-cookie'), null)
  const pending = await start.json()
  assert.equal(pending.email, true)
  assert.equal(pending.totp, true)
  const { challengeId } = pending
  assert.equal(await f.status('electerm_session=' + challengeId), 401)
  await assert.rejects(f.socket('electerm_session=' + challengeId), /401/)
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId, emailCode })).status, 401)
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId, totpCode: currentTotp() })).status, 401)
  const credentials = { password: env.SERVER_PASS, challengeId, emailCode, totpCode: currentTotp() }
  const done = await f.post('/login', credentials)
  assert.equal(done.status, 200)
  const cookie = done.headers.get('set-cookie').split(';')[0]
  assert.equal(await f.status(cookie), 200)
  const ws = await f.socket(cookie)
  ws.close()
  assert.equal((await f.post('/login', credentials)).status, 401)
})

test('TOTP-only mode rejects reuse across different pending challenges', async (t) => {
  const f = await fixture(t, undefined, totpEnv)
  const a = await (await f.post('/login', { password: '1' })).json()
  const b = await (await f.post('/login', { password: '1' })).json()
  const code = currentTotp()
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId: a.challengeId, totpCode: code })).status, 200)
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId: b.challengeId, totpCode: code })).status, 401)
})

test('email-only mode fails closed on SMTP errors and throttles resend', async (t) => {
  const f = await fixture(t, { sendEmail: async () => {
    throw new Error('SMTP offline')
  } }, emailEnv)
  const failed = await f.post('/login', { password: '1' })
  assert.equal(failed.status, 503)
  assert.equal(failed.headers.get('set-cookie'), null)
  assert.equal((await f.post('/login', { password: '1' })).status, 429)
  assert.equal(await f.status(''), 401)
})

test('email-only mode accepts the issued code exactly once', async (t) => {
  let emailCode
  const f = await fixture(t, { sendEmail: async (code) => {
    emailCode = code
  } }, emailEnv)
  const start = await f.post('/login', { password: '1' })
  const { challengeId } = await start.json()
  assert.equal(start.status, 202)
  assert.match(emailCode, /^\d{6}$/)
  const wrong = emailCode === '000000' ? '000001' : '000000'
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId, emailCode: wrong })).status, 401)
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId, emailCode })).status, 200)
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId, emailCode })).status, 401)
})

test('CAPTCHA and TOTP must both pass, even across different origins', async (t) => {
  const f = await fixture(t, { captchaFactory: () => ({ answer: 'ABCDE', publicData: { type: 'image' } }) }, { ...totpEnv, CAPTCHA_TYPE: 'image' })
  assert.equal((await f.post('/login', { password: '1', totpCode: currentTotp() })).status, 401)
  const captcha = await (await f.post('/login/challenge', {})).json()
  const start = await f.post('/login', { password: '1', captchaId: captcha.id, captchaAnswer: 'abcde' })
  assert.equal(start.status, 202)
  assert.equal(start.headers.get('set-cookie'), null)
  const { challengeId } = await start.json()
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId, totpCode: currentTotp() }, { origin: 'https://other.example' })).status, 403)
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId, totpCode: currentTotp() })).status, 200)
})

test('expired CAPTCHA and second-factor challenges are rejected', async (t) => {
  const f = await fixture(t, { captchaFactory: () => ({ answer: 'ABCDE', publicData: { type: 'image' } }) }, { ...totpEnv, CAPTCHA_TYPE: 'image' })
  let now = Date.now()
  t.mock.method(Date, 'now', () => now)
  const expired = await (await f.post('/login/challenge', {})).json()
  now += 120001
  assert.equal((await f.post('/login', { password: '1', captchaId: expired.id, captchaAnswer: 'ABCDE' })).status, 401)
  const fresh = await (await f.post('/login/challenge', {})).json()
  const start = await f.post('/login', { password: '1', captchaId: fresh.id, captchaAnswer: 'ABCDE' })
  assert.equal(start.status, 202)
  const { challengeId } = await start.json()
  now += 300001
  assert.equal((await f.post('/login', { password: env.SERVER_PASS, challengeId, totpCode: currentTotp() })).status, 401)
  assert.equal(await f.status('electerm_session=' + challengeId), 401)
})

for (const type of ['image', 'slider']) {
  test(type + ' CAPTCHA integration uses actual open-source renderer and rejects replay', async (t) => {
    let answer
    const f = await fixture(t, {
      captchaFactory: async (kind) => {
        const challenge = await makeCaptcha(kind)
        answer = challenge.answer
        return challenge
      }
    }, { CAPTCHA_TYPE: type })
    const response = await f.post('/login/challenge', {})
    assert.equal(response.status, 200)
    const challenge = await response.json()
    const png = Buffer.from(challenge.image.split(',')[1], 'base64')
    assert.equal(png.subarray(0, 8).toString('hex'), '89504e470d0a1a0a')
    assert.equal(png.readUInt32BE(16), type === 'image' ? 200 : 280)
    assert.equal(png.readUInt32BE(20), type === 'image' ? 64 : 128)
    assert.equal(challenge.answer, undefined)
    if (type === 'slider') {
      const piece = Buffer.from(challenge.piece.split(',')[1], 'base64')
      assert.equal(piece.readUInt32BE(16), 44)
      assert.equal(piece.readUInt32BE(20), 44)
    }
    const body = { password: '1', captchaId: challenge.id, captchaAnswer: answer }
    assert.equal((await f.post('/login', body)).status, 200)
    assert.equal((await f.post('/login', body)).status, 401)
  })
}

test('CAPTCHA renderer failure is fail-closed', async (t) => {
  const f = await fixture(t, { captchaFactory: async () => {
    throw new Error('renderer unavailable')
  } }, { CAPTCHA_TYPE: 'image' })
  assert.equal((await f.post('/login/challenge', {})).status, 503)
  assert.equal((await f.post('/login', { password: '1' })).status, 401)
  assert.equal(await f.status(''), 401)
})

test('multi-provider browser flow is cookie-bound, retries one part, and consumes the receipt once', async (t) => {
  const f = await fixture(t, {
    characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }),
    cloudProviders: { recaptcha: { publicConfig: { sitekey: 'fixture' }, verify: async proof => proof.token === 'valid-fixture-token' } }
  }, { CAPTCHA_TYPE: 'image,recaptcha' })
  const generated = await f.post('/login/challenge', { browser: true })
  assert.equal(generated.status, 200)
  const cookie = generated.headers.get('set-cookie').split(';')[0]
  assert.match(cookie, /^electerm_captcha_extension=[a-f0-9]{64}$/)
  const challenge = await generated.json()
  const [image, cloud] = challenge.challenges
  const verify = (part, proof, headers = { cookie }) => f.post('/login/challenge', { action: 'verify', captchaId: challenge.id, part: part.type, partId: part.id, proof }, headers)
  assert.equal((await verify(cloud, { token: 'valid-fixture-token' }, {})).status, 401)
  const result = await verify(cloud, { token: 'valid-fixture-token' })
  assert.equal(result.status, 200)
  assert.equal((await result.json()).receipt, undefined)
  assert.equal((await f.post('/login', { password: '1', captchaId: challenge.id }, { cookie })).status, 401)
  assert.equal((await verify(image, 'wrong')).status, 422)
  const retried = await f.post('/login/challenge', { captchaId: challenge.id, retryPart: 'image' }, { cookie })
  assert.equal(retried.status, 200)
  const next = await retried.json()
  assert.deepEqual(next.verifiedParts, ['recaptcha'])
  const completed = await verify(next.part, 'ABCD2')
  assert.equal(completed.status, 200)
  const { receipt } = await completed.json()
  assert.match(receipt, /^[a-f0-9]{64}$/)
  const body = { password: '1', captchaId: challenge.id, captchaReceipt: receipt }
  assert.equal((await f.post('/login', body)).status, 401)
  const login = await f.post('/login', body, { cookie })
  assert.equal(login.status, 200)
  assert.equal(await f.status(login.headers.get('set-cookie').split(';')[0]), 200)
  assert.equal((await f.post('/login', body, { cookie })).status, 401)
})

test('authenticated proxy whitelist never replaces host password and leaves other IPs subject to CAPTCHA and MFA', async (t) => {
  const token = 'c'.repeat(64)
  const f = await fixture(t, { captchaFactory: () => ({ answer: 'ABCDE', publicData: { type: 'image' } }) }, {
    ...totpEnv,
    CAPTCHA_TYPE: 'image',
    ENABLE_IP_WHITELIST: '1',
    IP_WHITELIST: '203.0.113.24',
    PLUS_LOGIN_IP_SOURCE: 'trusted-proxy',
    PLUS_TRUSTED_PROXY_IPS: '127.0.0.1',
    PLUS_TRUSTED_PROXY_TOKEN: token
  })
  const headers = { 'x-electerm-client-ip': '203.0.113.24', 'x-electerm-proxy-token': token }
  const allowed = await (await f.post('/login/challenge', {}, headers)).json()
  assert.equal(allowed.ipWhitelisted, true)
  assert.equal((await f.post('/login', { password: 'wrong' }, headers)).status, 401)
  const logged = await f.post('/login', { password: env.SERVER_PASS }, headers)
  assert.equal(logged.status, 200)
  assert.ok(logged.headers.get('set-cookie'))
  for (const other of [{ 'x-forwarded-for': '203.0.113.24' }, { ...headers, 'x-electerm-client-ip': '198.51.100.2' }, { ...headers, 'x-electerm-proxy-token': 'd'.repeat(64) }]) {
    assert.equal((await (await f.post('/login/challenge', {}, other)).json()).type, 'image')
    assert.equal((await f.post('/login', { password: env.SERVER_PASS }, other)).status, 401)
  }
})
