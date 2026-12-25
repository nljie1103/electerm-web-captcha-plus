// SMTP and emailed codes, with injected transports and a local TLS server.
// Nothing here connects to a real mail server or sends a real message.
import assert from 'node:assert/strict'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { createServer } from 'node:net'
import { once } from 'node:events'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import test from 'node:test'
import nodemailer from 'nodemailer'
import { Secret, TOTP } from 'otpauth'
import { createLoginMfa } from '../login/engine.js'
import { mailLanguage, mailText } from '../login/mail-text.js'
import { createMailer, sendSmtpTest, smtpFailure, smtpOptions, validateSmtpPatch, validRecipient } from '../login/smtp.js'
import { fixture, password, temporary } from './console-host.js'
import { functionalLimits } from './limits-env.js'
import { openMailbox } from './mailbox.js'

const smtp = { SMTP_HOST: 'mail.example', SMTP_FROM: 'from@example.com', AUTH_EMAIL: 'to@example.com' }
const api = '/captcha-settings/api'

test('transport: TLS from the start on 465, required STARTTLS elsewhere, verified certificates, bounded time', () => {
  const tls = smtpOptions({ ...smtp, SMTP_PORT: '465', SMTP_USER: 'u', SMTP_PASS: 'p' })
  assert.deepEqual([tls.secure, tls.requireTLS, tls.auth], [true, false, { user: 'u', pass: 'p' }])
  for (const SMTP_PORT of [undefined, '587', '25', '2525']) {
    const options = smtpOptions({ ...smtp, SMTP_PORT })
    assert.deepEqual([options.secure, options.requireTLS, options.port], [false, true, Number(SMTP_PORT || 587)])
    assert.equal(options.tls?.rejectUnauthorized ?? true, true)
    assert.ok(options.connectionTimeout <= 15_000 && options.greetingTimeout <= 15_000 && options.socketTimeout <= 20_000)
    assert.ok(options.disableFileAccess && options.disableUrlAccess)
  }
  for (const bad of [{ SMTP_HOST: '' }, { SMTP_FROM: '' }, { AUTH_EMAIL: '' }, { AUTH_EMAIL: 'a@b.example,c@d.example' }, { SMTP_FROM: 'a@b.example\r\nBcc: x@y.example' }, { SMTP_USER: 'only-user' }, { SMTP_PORT: '0' }, { SMTP_PORT: '70000' }, { SMTP_PORT: 'x' }]) {
    assert.throws(() => smtpOptions({ ...smtp, ...bad }), undefined, JSON.stringify(bad))
  }
})

test('mail settings from the console are checked field by field', () => {
  for (const good of [{}, { SMTP_HOST: 'smtp.example.com' }, { SMTP_HOST: '192.0.2.5' }, { SMTP_HOST: '2001:db8::5' }, { SMTP_HOST: '' }, { SMTP_FROM: 'a@b.example' }, { SMTP_FROM: 'Electerm 登录 <a@b.example>' }, { AUTH_EMAIL: 'a+b@c.example' }]) assert.doesNotThrow(() => validateSmtpPatch(good), JSON.stringify(good))
  for (const [field, value] of [['SMTP_HOST', 'https://mail.example'], ['SMTP_HOST', 'mail.example:587'], ['SMTP_HOST', 'mail example'], ['SMTP_HOST', '-x.example'], ['SMTP_FROM', 'nobody'], ['SMTP_FROM', 'x <a@b.example>, c@d.example'], ['SMTP_FROM', 'a@b.example, c@d.example'], ['AUTH_EMAIL', 'a@b.example;c@d.example'], ['AUTH_EMAIL', 'Name <a@b.example>'], ['AUTH_EMAIL', 'nobody']]) {
    assert.throws(() => validateSmtpPatch({ [field]: value }), error => error.code === 'smtp-invalid' && error.field === field, field + ' ' + value)
  }
  for (const bad of [undefined, '', 'a@b.example, c@d.example', 'a@b.example\r\nBcc: x', '<a@b.example>', 'x'.repeat(250) + '@b.example']) assert.equal(validRecipient(bad), false)
})

test('messages: Chinese and English, fixed wording, the code and its real lifetime, nothing else', () => {
  const [subject, text] = mailText('signIn', 'en', '123456', 300)
  assert.equal(subject, 'Electerm Web sign-in code')
  assert.match(text, /^Your sign-in code: 123456\. It expires in 5 minutes\./)
  assert.match(mailText('signIn', 'zh', '123456', 90)[1], /^您的登录验证码：123456。90 秒内有效。/)
  assert.match(mailText('binding', 'zh', '654321', 300)[1], /654321。5 分钟内有效/)
  assert.match(mailText('binding', 'en', '654321', 60)[1], /654321\. It expires in 1 minute\./)
  for (const lang of ['zh', 'en', undefined, 'fr']) assert.doesNotMatch(mailText('test', lang).join(' '), /\d{6}/)
  assert.deepEqual(['zh-CN,zh;q=0.9,en;q=0.8', 'zh', 'en-US,zh;q=0.5', '', undefined, 'zhx', ['zh']].map(mailLanguage), ['zh', 'zh', 'en', 'en', 'en', 'en', 'zh'])
})

test('a simulated server: STARTTLS with a certificate this server trusts, refused with one it does not', async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'captcha-smtp-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  const mail = await openMailbox(dir, { allowTest: true })
  t.after(mail.close)
  const env = { ...smtp, SMTP_HOST: '127.0.0.1', SMTP_PORT: String(mail.port) }
  await assert.rejects(sendSmtpTest(env), error => smtpFailure(error) === 'smtp-tls')
  assert.equal(mail.inbox.testReceived, undefined)
  const ca = await readFile(mail.cert)
  const trusting = options => nodemailer.createTransport({ ...options, tls: { ca } })
  await sendSmtpTest(env, { createTransport: trusting })
  assert.equal(mail.inbox.testReceived, true)
  await createMailer(env, trusting)(...mailText('signIn', 'en', '246810', 300))
  assert.deepEqual([mail.inbox.code, mail.inbox.recipient], ['246810', 'to@example.com'])
  // A server without TLS never gets the message or the password.
  let received = ''
  const plain = createServer((socket) => {
    socket.write('220 plain\r\n')
    socket.on('data', (chunk) => {
      received += chunk
      socket.write(/^EHLO/i.test(String(chunk)) ? '250-plain\r\n250 AUTH PLAIN\r\n' : '502 no\r\n')
    })
    socket.on('error', () => {})
  }).listen(0, '127.0.0.1')
  await once(plain, 'listening')
  t.after(() => plain.close())
  await assert.rejects(sendSmtpTest({ ...env, SMTP_PORT: String(plain.address().port), SMTP_USER: 'user', SMTP_PASS: 'plain-secret' }))
  assert.doesNotMatch(received, /MAIL FROM|AUTH PLAIN|plain-secret|cGxhaW4tc2VjcmV0/)
})

test('failures have fixed names; no address, password or server text reaches the browser', async () => {
  const cases = [
    [{ code: 'EAUTH', responseCode: 535, message: 'Invalid login: 535 user@example.com secret' }, 'smtp-auth'],
    [{ code: 'EDNS' }, 'smtp-dns'],
    [{ code: 'ENOTFOUND' }, 'smtp-dns'],
    [{ code: 'ECONNREFUSED' }, 'smtp-refused'],
    [{ code: 'ESOCKET', message: 'connect ECONNREFUSED 192.0.2.1:587' }, 'smtp-refused'],
    [{ code: 'ETIMEDOUT', message: 'Greeting never received' }, 'smtp-timeout'],
    [{ code: 'ESOCKET', message: 'self-signed certificate' }, 'smtp-tls'],
    [{ code: 'ECONNECTION' }, 'smtp-connection'],
    [{ code: 'EENVELOPE' }, 'smtp-rejected'],
    [{ responseCode: 550 }, 'smtp-rejected'],
    [{ responseCode: 451, message: 'Temporary failure' }, 'smtp-unavailable'],
    [new Error('Invalid SMTP_PORT'), 'smtp-config'],
    [undefined, 'smtp-unavailable']
  ]
  for (const [error, expected] of cases) assert.equal(smtpFailure(error), expected, JSON.stringify(error))
  const refusing = () => ({ sendMail: async () => ({ accepted: [], rejected: ['to@example.com'] }), close() {} })
  await assert.rejects(createMailer(smtp, refusing)('s', 't'), /rejected/)
})

// One visitor's second step, against the engine itself.
function secondStep(t, env = {}, options = {}) {
  let now = 1_800_000_000_000
  t.mock.method(Date, 'now', () => now)
  const sent = []
  const mfa = createLoginMfa({ ...functionalLimits, ENABLE_AUTH: '1', CAPTCHA_TYPE: 'none', ENABLE_EMAIL_2FA: '1', ...smtp, ...env }, { sendEmail: async (code, lang) => {
    sent.push({ code, lang })
  }, ...options })
  const request = (body, ip = '192.0.2.60') => ({ body, socket: { remoteAddress: ip }, headers: { 'origin': 'https://example.test', 'accept-language': 'zh-CN' } })
  const call = async (fn, body, ip) => {
    const result = { status: 200, headers: {} }
    const res = { set: (name, value) => {
      result.headers[name] = value
      return res
    }, status: (code) => {
      result.status = code
      return res
    }, sendStatus: (code) => {
      result.status = code
    }, json: (value) => {
      result.body = value
    } }
    await fn(request(body, ip), res, now)
    return result
  }
  return {
    mfa,
    sent,
    pass: (seconds) => {
      now += seconds * 1000
    },
    start: ip => call(mfa.start, {}, ip),
    resend: (body, ip) => call(mfa.sendAlternativeEmail, body, ip),
    verify: (body, ip) => mfa.verify(request(body, ip), now)
  }
}
const wrong = code => code === '111111' ? '222222' : '111111'

test('codes: six digits, different each time, for one sign-in, one use, within their time', async (t) => {
  const step = secondStep(t, { EMAIL_RESEND_SECONDS: '30', EMAIL_CODE_SECONDS: '90' })
  const codes = new Set()
  let last
  for (let i = 0; i < 60; i++) {
    const { status, body } = await step.start()
    assert.equal(status, 202)
    last = { id: body.challengeId, code: step.sent.at(-1).code }
    assert.match(last.code, /^[0-9]{6}$/)
    codes.add(last.code)
    step.pass(30)
  }
  assert.ok(codes.size > 55)
  assert.equal(step.sent[0].lang, 'zh')
  const other = { ...last }
  const { body } = await step.start()
  const current = { id: body.challengeId, code: step.sent.at(-1).code }
  // Two sign-ins at the same time: neither takes the other's code.
  assert.equal(step.verify({ challengeId: current.id, emailCode: other.code }), other.code === current.code)
  assert.equal(step.verify({ challengeId: current.id, emailCode: wrong(current.code) }), false)
  assert.equal(step.verify({ challengeId: current.id, emailCode: current.code }, '192.0.2.61'), false, 'another address')
  assert.equal(step.verify({ challengeId: current.id, emailCode: current.code }), true)
  assert.equal(step.verify({ challengeId: current.id, emailCode: current.code }), false, 'once')
  assert.equal(step.verify({ challengeId: other.id, emailCode: other.code }), true, 'the older sign-in has its own')
  step.pass(30)
  const late = await step.start()
  step.pass(90)
  assert.equal(step.verify({ challengeId: late.body.challengeId, emailCode: step.sent.at(-1).code }), false, 'ninety seconds, as set')
})

test('attempts, cooldown and sending limits', async (t) => {
  const step = secondStep(t, { MFA_MAX_ATTEMPTS: '3', EMAIL_RESEND_SECONDS: '120', RATE_LIMIT_ENABLED: '1', RL_EMAIL_IP_PER_HOUR: '2', RL_EMAIL_GLOBAL_PER_HOUR: '3', RL_MFA_IP_PER_MINUTE: '0' })
  const first = await step.start()
  const { code } = step.sent[0]
  for (let i = 0; i < 3; i++) assert.equal(step.verify({ challengeId: first.body.challengeId, emailCode: wrong(code) }), false)
  assert.equal(step.verify({ challengeId: first.body.challengeId, emailCode: code }), false, 'after three wrong codes the right one is too late')
  step.pass(60)
  const soon = await step.start()
  assert.deepEqual([soon.status, soon.headers['Retry-After'], step.sent.length], [429, '60', 1])
  step.pass(60)
  assert.equal((await step.start()).status, 202)
  step.pass(120)
  assert.equal((await step.start()).status, 429, 'two an hour for one visitor')
  assert.equal((await step.start('192.0.2.62')).status, 202)
  step.pass(120)
  assert.equal((await step.start('192.0.2.63')).status, 429, 'three an hour in total')
  assert.equal(step.sent.length, 3)
})

test('a failed or slow delivery never signs anybody in', async (t) => {
  let release
  const step = secondStep(t, {}, { sendEmail: () => new Promise((resolve, reject) => {
    release = { resolve, reject }
  }) })
  const failed = step.start()
  release.reject(Object.assign(new Error('fixture'), { code: 'ETIMEDOUT' }))
  assert.deepEqual([(await failed).status, (await failed).body.error], [503, 'email-unavailable'])
  step.pass(61)
  const slow = step.start()
  step.pass(301)
  release.resolve()
  assert.deepEqual([(await slow).status, (await slow).body.error], [401, 'mfa-expired'])
})

test('either factor: one emailed code per sign-in, and it does not stand in for the other rules', async (t) => {
  const secret = new Secret({ size: 20 })
  const step = secondStep(t, { ENABLE_TOTP: '1', TOTP_SECRET: secret.base32, MFA_MODE: 'any', EMAIL_CODE_SECONDS: '60' }, { consumeTotpStep: () => true })
  const { body } = await step.start()
  assert.deepEqual([body.mode, body.emailSent, step.sent.length], ['any', false, 0])
  const { challengeId } = body
  assert.equal(step.verify({ challengeId, mfaMethod: 'email', emailCode: '000000' }), false, 'no code was sent')
  const ask = { challengeId, mfaAction: 'send-email' }
  assert.equal((await step.resend(ask)).status, 202)
  assert.equal((await step.resend(ask)).status, 202)
  assert.equal(step.sent.length, 1, 'asked twice, sent once')
  assert.equal(step.verify({ challengeId, mfaMethod: 'totp', totpCode: step.sent[0].code }), false)
  step.pass(60)
  assert.equal(step.verify({ challengeId, mfaMethod: 'email', emailCode: step.sent[0].code }), false, 'the code ended before the step')
  assert.equal(step.verify({ challengeId, mfaMethod: 'totp', totpCode: new TOTP({ secret }).generate({ timestamp: Date.now() }) }), true)
})

test('the console: server, test and sign-in factor are three things, and none can lock anybody out', async (t) => {
  let clock = Date.now()
  t.mock.method(Date, 'now', () => clock)
  const sent = []
  let down = false
  const codes = []
  const f = await fixture(t, await temporary(t), {
    testEmail: async (env) => {
      if (down) throw Object.assign(new Error('Invalid login: secret-of-server'), { code: 'EAUTH' })
      sent.push(env)
    },
    sendEnrollment: async (env, code) => {
      if (down) throw Object.assign(new Error('offline'), { code: 'ECONNREFUSED' })
      codes.push({ code, to: env.AUTH_EMAIL })
    }
  }, { ENABLE_CONSOLE_PASSWORD: '0' })
  const admin = f.browser()
  await admin.login()
  const post = async (path, body, headers) => {
    const response = await admin.req(api + path, body, headers)
    return [response.status, await response.json().catch(() => null)]
  }
  const settings = async () => (await admin.req(api)).json()
  // 1. The server: saved without a password prompt, switches nothing on.
  const server = { SMTP_HOST: 'mail.example', SMTP_PORT: '465', SMTP_USER: 'user', SMTP_PASS: 'stored-secret', SMTP_FROM: 'from@example.com' }
  assert.deepEqual(await post('/save', { revision: 0, patch: { SMTP_HOST: 'http://mail' } }), [400, { error: 'smtp-invalid', field: 'SMTP_HOST' }])
  assert.equal((await post('/save', { revision: 0, patch: server }))[0], 200)
  let now = await settings()
  assert.deepEqual([now.settings.ENABLE_EMAIL_2FA, now.configuredSecrets.SMTP_PASS, now.settings.CAPTCHA_TYPE], ['0', true, 'none'])
  assert.equal(JSON.stringify(now).includes('stored-secret'), false)
  // An unchanged password stays; another setting does not touch it.
  assert.equal((await post('/save', { revision: 1, patch: { SMTP_FROM: 'Electerm <from@example.com>' } }))[0], 200)
  // 2. The test: its own recipient, no factor needed, not a relay.
  assert.equal((await f.browser().req(api + '/smtp-test', { revision: 2, recipient: 'x@example.com' })).status, 401)
  assert.equal((await post('/smtp-test', { revision: 2, recipient: 'x@example.com' }, { origin: 'https://evil.example' }))[0], 403)
  for (const recipient of ['', 'a@b.example, c@d.example', ['a@b.example']]) assert.deepEqual(await post('/smtp-test', { revision: 2, recipient }), [400, { error: 'smtp-invalid', field: 'recipient' }])
  assert.equal((await post('/smtp-test', { revision: 2, recipient: 'x@example.com', patch: { ENABLE_EMAIL_2FA: '1' } }))[0], 400)
  assert.deepEqual(await post('/smtp-test', { revision: 2, recipient: 'x@example.com', subject: 'Buy', text: 'spam' }), [200, { ok: true }])
  assert.deepEqual([sent[0].AUTH_EMAIL, sent[0].SMTP_PASS, sent.length], ['x@example.com', 'stored-secret', 1])
  assert.equal((await post('/smtp-test', { revision: 2, recipient: 'x@example.com' }))[0], 429)
  now = await settings()
  assert.deepEqual([now.settings.ENABLE_EMAIL_2FA, now.settings.AUTH_EMAIL, now.revision], ['0', '', 2])
  // The stored password is not sent to a server it was not given for.
  assert.deepEqual(await post('/save', { revision: 2, patch: { SMTP_HOST: 'collector.example' } }), [403, { error: 'password-verification-required' }])
  assert.deepEqual(await post('/email', { revision: 2, patch: { SMTP_HOST: 'collector.example', AUTH_EMAIL: 'to@example.com', ENABLE_EMAIL_2FA: '1' } }), [403, { error: 'password-verification-required' }])
  // 3. The factor: only with a code that arrived.
  const factor = { ENABLE_EMAIL_2FA: '1', AUTH_EMAIL: 'to@example.com', EMAIL_CODE_SECONDS: '120' }
  assert.deepEqual(await post('/save', { revision: 2, patch: { ENABLE_EMAIL_2FA: '1' } }), [400, { error: 'invalid-or-unavailable-configuration' }])
  assert.deepEqual(await post('/save', { revision: 2, patch: factor }), [422, { error: 'email-confirmation-required' }])
  down = true
  assert.deepEqual(await post('/email', { revision: 2, patch: factor }), [503, { error: 'smtp-refused' }])
  assert.equal((await settings()).settings.ENABLE_EMAIL_2FA, '0')
  assert.equal((await f.browser().login()).status, 200, 'sign-in works as before')
  clock += 61_000
  down = false
  const [status, { id }] = await post('/email', { revision: 2, patch: factor })
  assert.equal(status, 200)
  assert.equal((await post('/save', { revision: 2, patch: factor, emailId: id, emailCode: wrong(codes[0].code) }))[0], 422)
  assert.equal((await post('/save', { revision: 2, patch: { ...factor, AUTH_EMAIL: 'other@example.com' }, emailId: id, emailCode: codes[0].code }))[0], 422, 'a code for another address')
  assert.equal((await post('/save', { revision: 2, patch: factor, emailId: id, emailCode: codes[0].code }))[0], 200)
  assert.equal(codes[0].to, 'to@example.com')
  // Switched off: the server's settings are still there.
  assert.equal((await post('/save', { revision: 3, patch: { ENABLE_EMAIL_2FA: '0' } }))[0], 200)
  now = await settings()
  assert.deepEqual([now.settings.SMTP_HOST, now.configuredSecrets.SMTP_PASS, now.settings.AUTH_EMAIL], ['mail.example', true, 'to@example.com'])
  // A failed test says which kind, never what the server said.
  down = true
  clock += 60_000
  assert.deepEqual(await post('/smtp-test', { revision: 4, recipient: 'x@example.com' }), [503, { error: 'smtp-auth' }])
  let answers = 0
  down = false
  for (let i = 0; i < 20; i++) {
    clock += 16_000
    if ((await post('/smtp-test', { revision: 4, recipient: 'x@example.com' }))[0] === 200) answers++
  }
  assert.ok(answers + 2 <= 10, 'ten test messages an hour, not ' + (answers + 2))
  assert.equal((await admin.unlock(password)).status, 200)
  assert.equal((await post('/save', { revision: 4, patch: { SMTP_HOST: 'new.example' } }))[0], 200, 'with the password given once')
})
