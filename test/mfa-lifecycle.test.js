// The second sign-in step from enrolment to removal, through the console's
// API and the host's own login route: authenticator, recovery codes, and what
// a sign-in does when something of it ends, repeats, restarts or runs twice.
// Every secret and code here is made for the test.
import assert from 'node:assert/strict'
import { readdir, readFile } from 'node:fs/promises'
import { join } from 'node:path'
import test from 'node:test'
import { Secret, TOTP } from 'otpauth'
import { openSecurityStore } from '../settings/store.js'
import { fixture as consoleHost, password, temporary } from './console-host.js'

const api = '/captcha-settings/api'
const step = 30_000
// The limits per address have tests of their own (login-guard, limits); here
// they would end a test before the second step's own rules are reached.
const fixture = (t, dir, options = {}, env = {}) => consoleHost(t, dir, options, { ENABLE_LOGIN_IP_BAN: '0', ENABLE_LOGIN_GLOBAL_PAUSE: '0', ...env })
const authenticator = secret => new TOTP({ secret: Secret.fromBase32(secret), digits: 6, period: 30, algorithm: 'SHA1' })
const newSecret = () => new Secret({ size: 20 }).base32
const mail = { SMTP_HOST: 'mail.example', SMTP_FROM: 'login@example.com', AUTH_EMAIL: 'admin@example.com' }
const images = { characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }) }

// A clock at the beginning of a TOTP period.
let time
function clock(t) {
  let now = Math.floor(Date.now() / step) * step + 10 * step
  t.mock.method(Date, 'now', () => now)
  time = { now: () => now, pass: (ms) => {
    now += ms
  } }
  return time
}

// One browser: its CAPTCHA page cookie and its session cookie.
function visitor(f) {
  const jar = new Map()
  const send = async (path, body, headers = {}) => {
    const response = await f.req(path, body, { cookie: [...jar].map(pair => pair.join('=')).join('; '), ...headers })
    for (const line of response.headers.getSetCookie()) {
      const [name, value] = line.split(';')[0].split('=')
      jar.set(name, value)
    }
    return { status: response.status, body: await response.json().catch(() => null), session: response.headers.getSetCookie().some(line => line.startsWith('electerm_session=') && !line.startsWith('electerm_session=;')) }
  }
  const visit = {
    send,
    jar,
    // Every CAPTCHA on the page; the answers are the fixtures'.
    captcha: async () => {
      const { body: page } = await send('/api/login/challenge', { browser: true, refresh: true })
      let receipt
      for (const part of page.challenges) {
        const { status, body } = await send('/api/login/challenge', { action: 'verify', captchaId: page.id, part: part.answerKey || part.type, partId: part.id, proof: 'ABCD2' })
        assert.equal(status, 200)
        receipt = body.receipt
      }
      return { captchaId: page.id, captchaReceipt: receipt }
    },
    // The host itself makes an address wait after five wrong attempts, a
    // second at first; it answers without a body.
    login: async (body = {}) => {
      for (let i = 0; i < 8; i++) {
        const answer = await send('/api/login', { password, ...body })
        if (answer.status !== 429 || answer.body) return answer
        time.pass(1000 * 2 ** i)
      }
      throw new Error('Still waiting')
    },
    console: () => send(api),
    unlock: () => send(api + '/session', { password })
  }
  return visit
}
// Password known, second step open.
async function secondStep(f, proof) {
  const visit = visitor(f)
  const { status, body, session } = await visit.login(proof)
  assert.deepEqual([status, session], [202, false])
  return { visit, challengeId: body.challengeId, answer: (more, over = {}) => visit.login({ challengeId: body.challengeId, ...more, ...over }) }
}
const recoveryCount = (dir) => {
  const store = openSecurityStore(dir)
  try {
    return store.recoveryCount()
  } finally { store.close() }
}
// An enrolled authenticator with its recovery codes, made in the console.
async function enrolled(t, options = {}, env = {}) {
  const time = clock(t)
  const dir = await temporary(t)
  const secret = newSecret()
  const totp = authenticator(secret)
  const f = await fixture(t, dir, options, env)
  const admin = visitor(f)
  assert.equal((await admin.login(env.CAPTCHA_TYPE ? await admin.captcha() : {})).status, 200)
  assert.equal((await admin.unlock()).status, 200)
  const patch = { ENABLE_TOTP: '1', TOTP_SECRET: secret }
  assert.equal((await admin.send(api + '/save', { revision: 0, patch, totpCode: totp.generate({ timestamp: time.now() }) })).status, 200)
  time.pass(step)
  const made = await admin.send(api + '/recovery', { revision: 1, totpCode: totp.generate({ timestamp: time.now() }) })
  assert.equal(made.status, 200)
  time.pass(step)
  return { f, dir, secret, time, admin, codes: made.body.codes, code: (offset = 0) => totp.generate({ timestamp: time.now() + offset * step }) }
}

test('authenticator: nothing changes until its own code confirms the enrolment', async (t) => {
  const time = clock(t)
  const dir = await temporary(t)
  const f = await fixture(t, dir)
  const admin = visitor(f)
  await admin.login()
  await admin.unlock()
  const secret = newSecret()
  assert.match(secret, /^[A-Z2-7]{32}$/, '160 bits')
  const save = (patch, totpCode) => admin.send(api + '/save', { revision: 0, patch, totpCode })
  const other = authenticator(newSecret()).generate({ timestamp: time.now() })
  for (const totpCode of [undefined, '', '12345', 'abcdef', other, authenticator(secret).generate({ timestamp: time.now() - 3 * step })]) {
    assert.equal((await save({ ENABLE_TOTP: '1', TOTP_SECRET: secret }, totpCode)).status, 422)
  }
  for (const TOTP_SECRET of ['short', 'not base32 !', '1'.repeat(32)]) assert.ok((await save({ ENABLE_TOTP: '1', TOTP_SECRET }, other)).status >= 400)
  assert.equal((await visitor(f).login()).session, true, 'the password alone still signs in')
  // Typed in by hand, as printed in groups by other tools, or scanned: the same secret.
  const saved = await save({ ENABLE_TOTP: '1', TOTP_SECRET: secret }, authenticator(secret).generate({ timestamp: time.now() }))
  assert.equal(saved.status, 200)
  assert.equal(JSON.stringify(saved.body).includes(secret), false, 'never sent back')
  const { body, session } = await visitor(f).login()
  assert.deepEqual([session, body.totp, body.email], [false, true, false])
  assert.equal(JSON.stringify(body).includes(secret), false)
  for (const name of await readdir(dir)) assert.equal((await readFile(join(dir, name))).includes(secret), false, name + ' holds it only encrypted')
})

test('authenticator: one period of clock difference either way, exactly at the boundary, not two', async (t) => {
  const dir = await temporary(t)
  const secret = newSecret()
  const time = clock(t)
  const totp = authenticator(secret)
  const attempt = async (offset, skew = 0) => {
    const f = await fixture(t, dir, {}, { ENABLE_TOTP: '1', TOTP_SECRET: secret })
    const login = await secondStep(f)
    return (await login.answer({ totpCode: totp.generate({ timestamp: time.now() + offset * step + skew }) })).status
  }
  assert.equal(await attempt(-2), 401, 'expired')
  assert.equal(await attempt(2), 401, 'from the future')
  assert.equal(await attempt(-1), 200)
  time.pass(4 * step)
  assert.equal(await attempt(1), 200)
  // The last millisecond of a period and the first of the next.
  time.pass(4 * step - 1)
  assert.equal(await attempt(0), 200)
  time.pass(1)
  assert.equal(await attempt(0, -1), 401, 'the code of the period before was just used')
  assert.equal(await attempt(0), 200)
})

test('authenticator: a code works once, in one sign-in, also after a restart or at the same moment', async (t) => {
  const { f, dir, code, time } = await enrolled(t)
  const [a, b, c] = [await secondStep(f), await secondStep(f), await secondStep(f)]
  const results = await Promise.all([a, b].map(login => login.answer({ totpCode: code() })))
  assert.deepEqual(results.map(r => r.status).sort(), [200, 401])
  assert.equal(results.filter(r => r.session).length, 1)
  assert.equal((await c.answer({ totpCode: code(-1) })).status, 401, 'an earlier code is no way round it')
  const restarted = await fixture(t, dir)
  assert.equal((await (await secondStep(restarted)).answer({ totpCode: code() })).status, 401, 'used before the restart')
  time.pass(step)
  assert.equal((await (await secondStep(restarted)).answer({ totpCode: code() })).status, 200)
})

test('authenticator: attempts are counted per sign-in', async (t) => {
  const { f, admin, code, time } = await enrolled(t)
  const wrong = () => code() === '000000' ? '000001' : '000000'
  const login = await secondStep(f)
  for (let i = 0; i < 5; i++) assert.equal((await login.answer({ totpCode: wrong() })).status, 401)
  assert.equal((await login.answer({ totpCode: code() })).body.error, 'mfa-expired', 'this sign-in is over')
  assert.equal((await (await secondStep(f)).answer({ totpCode: code() })).status, 200, 'the next one is not')
  time.pass(step)
  assert.equal((await admin.send(api + '/save', { revision: 1, patch: { MFA_MAX_ATTEMPTS: '3' } })).status, 200)
  const shorter = await secondStep(f)
  for (let i = 0; i < 3; i++) await shorter.answer({ totpCode: wrong() })
  assert.equal((await shorter.answer({ totpCode: code() })).body.error, 'mfa-expired')
})

test('authenticator: nothing on the login page or in the console leads round it', async (t) => {
  const { f, code, admin } = await enrolled(t, images, { CAPTCHA_TYPE: 'image' })
  // The console's own password step, on or off, is a different thing.
  assert.equal((await admin.send(api + '/save', { revision: 1, patch: { ENABLE_CONSOLE_PASSWORD: '0' } })).status, 200)
  const visit = visitor(f)
  const first = await visit.login(await visit.captcha())
  assert.deepEqual([first.status, first.session], [202, false])
  const { challengeId } = first.body
  assert.equal((await visit.console()).status, 401, 'console, straight from the second step')
  // A refresh, a retried or another CAPTCHA and a second tab only start again.
  for (let i = 0; i < 3; i++) {
    const again = await visit.login(await visit.captcha())
    assert.deepEqual([again.status, again.session], [202, false])
  }
  for (const body of [{ challengeId }, { challengeId, totpCode: '' }, { challengeId, totpCode: null }, { challengeId, totpCode: [code()] }, { challengeId, totp: false }, { challengeId, mfaMethod: 'email', emailCode: '000000' }, { challengeId, skipMfa: true }]) {
    const refused = await visit.login(body)
    assert.deepEqual([refused.status, refused.session], [401, false], JSON.stringify(body).replace(/\d{6}/, ''))
  }
  // A session from before belongs to the browser that has it.
  assert.equal((await admin.console()).status, 200)
  assert.equal((await visit.console()).status, 401)
})

test('authenticator: replacing it needs the new one\'s code; the old secret and its recovery codes end', async (t) => {
  const { f, dir, admin, codes, code, time } = await enrolled(t)
  const next = newSecret()
  const patch = { TOTP_SECRET: next }
  assert.equal((await admin.send(api + '/save', { revision: 1, patch, totpCode: code() })).status, 422, 'a code of the old one confirms nothing')
  assert.equal(recoveryCount(dir), 10)
  const fresh = authenticator(next)
  assert.equal((await admin.send(api + '/save', { revision: 1, patch, totpCode: fresh.generate({ timestamp: time.now() }) })).status, 200)
  assert.equal(recoveryCount(dir), 0)
  time.pass(step)
  const login = await secondStep(f)
  assert.equal((await login.answer({ totpCode: code() })).status, 401)
  assert.equal((await login.answer({ totpCode: codes[0] })).status, 401)
  assert.equal((await login.answer({ totpCode: fresh.generate({ timestamp: time.now() }) })).status, 200)
  // Switched off: the password again; switched on again: no old recovery code.
  assert.equal((await admin.send(api + '/save', { revision: 2, patch: { ENABLE_TOTP: '0' } })).status, 200)
  assert.equal((await visitor(f).login()).session, true)
  time.pass(step)
  assert.equal((await admin.send(api + '/save', { revision: 3, patch: { ENABLE_TOTP: '1' }, totpCode: fresh.generate({ timestamp: time.now() }) })).status, 200)
  assert.equal(recoveryCount(dir), 0)
})

test('recovery codes: ten random ones, shown once, kept only as digests', async (t) => {
  const { dir, admin, codes, code, time } = await enrolled(t)
  assert.equal(codes.length, 10)
  assert.equal(new Set(codes).size, 10)
  for (const value of codes) assert.match(value, /^[a-f0-9]{32}$/, '128 bits')
  assert.equal(recoveryCount(dir), 10)
  const shown = JSON.stringify([(await admin.console()).body, (await admin.send(api + '/audit')).body])
  for (const name of await readdir(dir)) {
    const raw = await readFile(join(dir, name))
    for (const value of codes) assert.equal(raw.includes(value), false, name)
  }
  for (const value of codes) assert.equal(shown.includes(value), false)
  // Only the authenticator itself makes new ones, and only all of them.
  assert.equal((await admin.send(api + '/recovery', { revision: 1, totpCode: codes[0] })).status, 422, 'no codes from a code')
  assert.equal((await admin.send(api + '/recovery', { revision: 1 })).status, 422)
  assert.equal(recoveryCount(dir), 10)
  const again = await admin.send(api + '/recovery', { revision: 1, totpCode: code() })
  assert.equal(again.status, 200)
  assert.equal(again.body.codes.some(value => codes.includes(value)), false)
  assert.equal(recoveryCount(dir), 10)
  time.pass(step)
  const restarted = await fixture(t, dir)
  assert.equal((await (await secondStep(restarted)).answer({ totpCode: codes[1] })).status, 401, 'the previous ones ended')
  assert.equal((await (await secondStep(restarted)).answer({ totpCode: again.body.codes[1] })).status, 200)
})

test('recovery codes: each works once, also when used twice at the same moment, until none is left', async (t) => {
  const { f, dir, codes, time } = await enrolled(t)
  const logins = await Promise.all(Array.from({ length: 4 }, () => secondStep(f)))
  const results = await Promise.all(logins.map(login => login.answer({ totpCode: codes[0] })))
  assert.deepEqual(results.map(r => r.status).sort(), [200, 401, 401, 401])
  assert.equal(results.filter(r => r.session).length, 1)
  assert.equal(recoveryCount(dir), 9)
  // The same database, two processes.
  const [one, two] = [openSecurityStore(dir), openSecurityStore(dir)]
  const { TOTP_SECRET } = one.read().value
  assert.deepEqual([one.consumeRecoveryCode(TOTP_SECRET, codes[1]), two.consumeRecoveryCode(TOTP_SECRET, codes[1])], [true, false])
  one.close()
  two.close()
  const restarted = await fixture(t, dir)
  assert.equal((await (await secondStep(restarted)).answer({ totpCode: codes[0] })).status, 401)
  for (const value of ['0'.repeat(32), codes[2].toUpperCase(), codes[2].slice(1), codes[2] + ' ']) assert.equal((await (await secondStep(restarted)).answer({ totpCode: value })).status, 401)
  for (const value of codes.slice(2)) {
    time.pass(2 * step)
    assert.equal((await (await secondStep(restarted)).answer({ totpCode: value })).status, 200)
  }
  assert.equal(recoveryCount(dir), 0)
  time.pass(2 * step)
  for (const value of codes) assert.equal((await (await secondStep(restarted)).answer({ totpCode: value })).status, 401)
  const admin = visitor(restarted)
  assert.equal((await admin.login()).status, 202, 'without codes the authenticator is still required')
})

test('a recovery code stands in for the authenticator and nothing else', async (t) => {
  const sent = []
  const { f, dir, admin, codes, time } = await enrolled(t, { ...images, sendEnrollment: async (_env, code) => sent.push(code), sendEmail: async code => sent.push(code) }, { CAPTCHA_TYPE: 'image', EMAIL_RESEND_SECONDS: '30' })
  const recovery = { totpCode: codes[0] }
  const visit = visitor(f)
  assert.deepEqual((await visit.login(recovery)).session, false, 'no CAPTCHA')
  const { body: page } = await visit.send('/api/login/challenge', { browser: true })
  assert.equal((await visit.login({ ...recovery, captchaId: page.id })).status, 401, 'CAPTCHA not completed')
  const { body: { challengeId } } = await visit.login(await visit.captcha())
  assert.equal((await visit.login({ ...recovery, challengeId, password: 'wrong' })).status, 401, 'wrong password')
  assert.equal(recoveryCount(dir), 10, 'none of that used it up')
  // With an emailed code required as well, both are.
  const patch = { ENABLE_EMAIL_2FA: '1', ...mail }
  const enrolment = await admin.send(api + '/email', { revision: 1, patch })
  assert.equal(enrolment.status, 200)
  assert.equal((await admin.send(api + '/save', { revision: 1, patch, emailId: enrolment.body.id, emailCode: sent.at(-1) })).status, 200)
  time.pass(2 * step)
  const both = await visit.login(await visit.captcha())
  assert.deepEqual([both.status, both.body.email, both.body.totp], [202, true, true])
  const wrong = sent.at(-1) === '000000' ? '000001' : '000000'
  for (const emailCode of [undefined, wrong]) assert.equal((await visit.login({ ...recovery, challengeId: both.body.challengeId, emailCode })).status, 401)
  assert.equal(recoveryCount(dir), 10)
  const done = await visit.login({ ...recovery, challengeId: both.body.challengeId, emailCode: sent.at(-1) })
  assert.deepEqual([done.status, done.session], [200, true])
  assert.equal(recoveryCount(dir), 9)
  // Such a session is a session: the console still asks for its password.
  assert.deepEqual([(await visit.console()).status, (await visit.unlock()).status, (await visit.console()).status], [403, 200, 200])
})

test('an emailed code is not enough where the authenticator is required too', async (t) => {
  let code
  const secret = newSecret()
  const time = clock(t)
  const f = await fixture(t, await temporary(t), { sendEmail: async (value) => {
    code = value
  } }, { ENABLE_TOTP: '1', TOTP_SECRET: secret, ENABLE_EMAIL_2FA: '1', ...mail })
  const login = await secondStep(f)
  const totpCode = authenticator(secret).generate({ timestamp: time.now() })
  const wrong = totpCode === '000000' ? '000001' : '000000'
  assert.equal((await login.answer({ emailCode: code })).status, 401)
  assert.equal((await login.answer({ emailCode: code, totpCode: wrong })).status, 401)
  assert.equal((await login.answer({ emailCode: code, totpCode }, { password: 'wrong' })).status, 401, 'nor both with a wrong password')
  assert.equal((await login.answer({ emailCode: code, totpCode })).status, 200)
})

test('the second step has a life of its own: CAPTCHAs that expire in it are not asked again, one that ended starts over', async (t) => {
  const { f, code, time } = await enrolled(t, images, { CAPTCHA_TYPE: 'image' })
  const login = await secondStepWithCaptcha(f)
  // Two minutes of CAPTCHA validity are over, the five of the second step not.
  time.pass(240_000)
  assert.equal((await login.visit.send('/api/login/challenge', { retryPart: 'image', captchaId: login.proof.captchaId })).status, 410, 'the CAPTCHA was used up with the password')
  assert.equal((await login.answer({ totpCode: code() })).status, 200)
  time.pass(step)
  const late = await secondStepWithCaptcha(f)
  time.pass(300_001)
  const refused = await late.answer({ totpCode: code() })
  assert.deepEqual([refused.status, refused.body.error, refused.session], [401, 'mfa-expired', false])
  // Neither the ended step nor the used CAPTCHA opens another one.
  const reused = await late.visit.login(late.proof)
  assert.deepEqual([reused.status, reused.body.error], [401, 'captcha-required'])
  assert.equal((await (await secondStepWithCaptcha(f)).answer({ totpCode: code() })).status, 200)
})
async function secondStepWithCaptcha(f) {
  const visit = visitor(f)
  const proof = await visit.captcha()
  const { status, body } = await visit.login(proof)
  assert.equal(status, 202)
  return { visit, proof, answer: more => visit.login({ challengeId: body.challengeId, ...more }) }
}

test('several tabs and browsers: each sign-in is its own', async (t) => {
  const { f, code, time } = await enrolled(t, images, { CAPTCHA_TYPE: 'image' })
  const [a, b] = await Promise.all([secondStepWithCaptcha(f), secondStepWithCaptcha(f)])
  // Two tabs of one browser: the page opened last is the one that counts,
  // and the other says that its CAPTCHA has to be done again.
  const tabs = [await a.visit.captcha(), await a.visit.captcha()]
  assert.notEqual(tabs[0].captchaId, tabs[1].captchaId)
  const early = await a.visit.login(tabs[0])
  assert.deepEqual([early.status, early.body.error, early.session], [401, 'captcha-required', false])
  assert.equal((await a.visit.login(tabs[1])).status, 202, 'opening the second step ends no other one')
  // Another browser cannot use this one's CAPTCHA.
  const mine = await a.visit.captcha()
  assert.equal((await b.visit.login(mine)).status, 401)
  assert.equal((await a.answer({ totpCode: code() })).status, 200)
  assert.equal((await b.visit.console()).status, 401)
  time.pass(step)
  assert.equal((await b.answer({ totpCode: code() })).status, 200)
})

test('a restart in the middle: what was open is over, what was used stays used, the policy is the same', async (t) => {
  const { f, dir, code, codes } = await enrolled(t, images, { CAPTCHA_TYPE: 'image' })
  const before = visitor(f)
  const proof = await before.captcha()
  const open = await secondStepWithCaptcha(f)
  assert.equal((await (await secondStepWithCaptcha(f)).answer({ totpCode: codes[3] })).status, 200)
  const restarted = await fixture(t, dir, images, { CAPTCHA_TYPE: 'image' })
  const after = visitor(restarted)
  for (const [name, value] of [...before.jar, ...open.visit.jar]) after.jar.set(name, value)
  const captcha = await after.login(proof)
  assert.deepEqual([captcha.status, captcha.body.error, captcha.session], [401, 'captcha-required', false])
  const factor = await after.login({ challengeId: 'a'.repeat(64), totpCode: code() })
  assert.deepEqual([factor.status, factor.body.error, factor.session], [401, 'mfa-expired', false])
  assert.equal((await after.console()).status, 401)
  assert.equal((await (await secondStepWithCaptcha(restarted)).answer({ totpCode: codes[3] })).status, 401)
  assert.equal((await (await secondStepWithCaptcha(restarted)).answer({ totpCode: code() })).status, 200)
})
