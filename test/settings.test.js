import test from 'node:test'
import assert from 'node:assert/strict'
import { mkdtemp, rm, readFile, stat, rename, mkdir, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { createServer } from 'node:http'
import { once } from 'node:events'
import { createRequire } from 'node:module'
import { pathToFileURL } from 'node:url'
import { Secret, TOTP } from 'otpauth'
import { createExtension } from '../index.js'
import { openSecurityStore } from '../settings/store.js'
import { configuredFieldValue } from '../settings/field-status.js'
import { deploymentFields } from '../settings/schema.js'
import { host } from './host.js'
import { functionalLimits } from './limits-env.js'

const requireHost = createRequire(join(host, 'package.json'))
const express = requireHost('express')
const { createBrowserAuth } = await import(pathToFileURL(join(host, 'src/app/lib/browser-auth.js')))
const origin = 'https://fixture.example'
const password = 'fixture-only-settings-password'

async function temporary(t) {
  const path = await mkdtemp(join(tmpdir(), 'captcha-settings-'))
  t.after(() => rm(path, { recursive: true, force: true }))
  return path
}
async function fixture(t, dir, options = {}, overrides = {}) {
  const env = { ...functionalLimits, ENABLE_AUTH: '1', SERVER_PASS: password, HOST: '127.0.0.1', PUBLIC_ORIGIN: origin, CAPTCHA_TYPE: 'none', CAPTCHA_SETTINGS_DIR: dir, ...overrides }
  const ext = createExtension(env, options)
  const auth = createBrowserAuth(env, '', { loginExtension: ext.login })
  const app = express()
  app.use(express.json())
  app.post('/api/login', auth.login)
  if (auth.challenge)app.post('/api/login/challenge', auth.challenge)
  const beforeAuth = process.env.ENABLE_AUTH, beforePassword = process.env.SERVER_PASS
  process.env.ENABLE_AUTH = env.ENABLE_AUTH
  process.env.SERVER_PASS = env.SERVER_PASS
  try {
    await ext.appExtend(app, auth.requireSession)
  } finally {
    if (beforeAuth === undefined) delete process.env.ENABLE_AUTH; else
      process.env.ENABLE_AUTH = beforeAuth
    if (beforePassword === undefined) delete process.env.SERVER_PASS; else
      process.env.SERVER_PASS = beforePassword
  }
  const server = createServer(app).listen(0, '127.0.0.1')
  await once(server, 'listening')
  t.after(() => server.close())
  let cookie = ''
  const base = 'http://127.0.0.1:' + server.address().port
  async function req(path, body, headers = {}) {
    return fetch(base + path, { method: body === undefined ? 'GET' : 'POST', headers: { origin, cookie, ...(body === undefined ? {} : { 'content-type': 'application/json' }), ...headers }, ...(body === undefined ? {} : { body: JSON.stringify(body) }) })
  }
  function setCookie(r) {
    cookie = r.headers.get('set-cookie').split(';')[0]
  }
  return { req, setCookie }
}
test('the host starts, and signs in with other providers, while Tianai is still starting or fails to', async (t) => {
  for (const ensure of [() => new Promise(() => {}), () => Promise.reject(new Error('Java does not run'))]) {
    let starts = 0
    const managedTianai = {
      configure() {},
      stop() {},
      status: () => ({ environment: { state: 'supported' }, support: { state: 'supported' } }),
      state: () => 'starting',
      running: () => false,
      sleeping: () => false,
      probe: async () => ({ result: 'sleeping' }),
      ensure: () => {
        starts++
        return ensure()
      }
    }
    const f = await fixture(t, await temporary(t), { managedTianai }, { CAPTCHA_TYPE: 'image,tianai' })
    assert.equal(starts, 1, 'started with the host')
    const challenge = await f.req('/api/login/challenge', { browser: true })
    assert.equal(challenge.status, 200)
    const { challenges } = await challenge.json()
    assert.deepEqual(challenges.map(p => p.type), ['image', 'tianai'])
    assert.match(challenges[0].image, /^data:image\//)
    assert.equal((await f.req('/api/login', { password })).status, 401, 'nothing is waived meanwhile')
  }
})
test('settings requires host auth; CSRF, wrong password, bad keys and concurrent revision rejected; saved values encrypted', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir)
  assert.equal((await f.req('/captcha-settings/')).status, 401)
  assert.equal((await f.req('/captcha-settings/native.js')).status, 401)
  const login = await f.req('/api/login', { password })
  assert.equal(login.status, 200)
  f.setCookie(login)
  const page = await f.req('/captcha-settings/')
  assert.equal(page.status, 200)
  assert.match(page.headers.get('content-security-policy'), /frame-ancestors 'none'/)
  assert.doesNotMatch(page.headers.get('content-security-policy'), /challenges\.cloudflare\.com/)
  const sandbox = await f.req('/captcha-settings/isolated-test.html')
  assert.equal(sandbox.status, 200)
  assert.match(sandbox.headers.get('content-security-policy'), /sandbox allow-scripts allow-forms/)
  assert.doesNotMatch(sandbox.headers.get('content-security-policy'), /allow-same-origin/)

  assert.match(await page.text(), /CAPTCHA Plus/)
  const snap = await (await f.req('/captcha-settings/api')).json()
  assert.equal(snap.revision, 0)
  assert.deepEqual(snap.deployment.SERVER_PASS, { configured: true, hostOnly: true })
  assert.equal(snap.deployment.CAPTCHA_SETTINGS_DIR.value, undefined)
  assert.equal(JSON.stringify(snap.deployment).includes(password), false)
  const patch = { CAPTCHA_TYPE: 'image,altcha', GEETEST_KEY: 'fixture-private-provider-secret' }
  const body = { revision: 0, patch, password }
  assert.equal((await f.req('/captcha-settings/api/save', body, { origin: 'https://other.example' })).status, 403)
  assert.equal((await f.req('/captcha-settings/api/save', { ...body, password: 'wrong' })).status, 403)
  assert.equal((await f.req('/captcha-settings/api/save', { ...body, patch: { ENABLE_AUTH: '0' } })).status, 400)
  assert.equal((await f.req('/captcha-settings/api/save', { ...body, patch: { CAPTCHA_TYPE: 'geetest' } })).status, 400)
  const save = await f.req('/captcha-settings/api/save', body)
  assert.equal(save.status, 200)
  const saved = await save.json()
  assert.equal(saved.revision, 1)
  assert.equal(saved.runningRevision, 1)
  assert.equal(saved.restartRequired, false)
  assert.equal(saved.configuredSecrets.GEETEST_KEY, true)
  assert.equal(JSON.stringify(saved).includes(patch.GEETEST_KEY), false)
  assert.equal((await f.req('/captcha-settings/api/save', body)).status, 409)
  assert.equal((await f.req('/api/login', { password })).status, 401)
  assert.equal((await f.req('/captcha-settings/api')).status, 200)
  assert.equal((await (await f.req('/api/login/challenge', {})).json()).type, 'multiple')
  assert.equal((await stat(join(dir, 'settings.key'))).mode & 0o777, 0o600)
  assert.equal((await stat(join(dir, 'settings.sqlite'))).mode & 0o777, 0o600)
  assert.equal((await readFile(join(dir, 'settings.sqlite'))).includes(Buffer.from(patch.GEETEST_KEY)), false)
  const f2 = await fixture(t, dir)
  assert.equal((await f2.req('/api/login', { password })).status, 401)
  const c = await (await f2.req('/api/login/challenge', {})).json()
  assert.equal(c.type, 'multiple')
  assert.deepEqual(c.challenges.map(p => p.type), ['image', 'altcha'])
  await rename(join(dir, 'settings.key'), join(dir, 'key-backup.fixture'))
  assert.throws(() => createExtension({ ENABLE_AUTH: '1', SERVER_PASS: password, CAPTCHA_SETTINGS_DIR: dir }), /Missing security store key/)
  await rename(join(dir, 'key-backup.fixture'), join(dir, 'settings.key'))
})
test('email and TOTP enrollment are confirmed, recovery codes stored only as digests and usable once', async (t) => {
  const dir = await temporary(t)
  let mailed
  const f = await fixture(t, dir, { sendEnrollment: async (env, code) => {
    mailed = code
  } })
  f.setCookie(await f.req('/api/login', { password }))
  const secret = new Secret({ size: 20 })
  const code = () => new TOTP({ secret }).generate()
  const patch = { ENABLE_EMAIL_2FA: '1', SMTP_HOST: 'mail.example', SMTP_FROM: 'from@example.com', AUTH_EMAIL: 'to@example.com', ENABLE_TOTP: '1', TOTP_SECRET: secret.base32 }
  let body = { revision: 0, patch, password }
  assert.equal((await f.req('/captcha-settings/api/save', body)).status, 422)
  const sent = await f.req('/captcha-settings/api/email', body)
  assert.equal(sent.status, 200)
  body = { ...body, emailId: (await sent.json()).id, emailCode: mailed }
  assert.equal((await f.req('/captcha-settings/api/save', body)).status, 422)
  const saved = await f.req('/captcha-settings/api/save', { ...body, totpCode: code() })
  assert.equal(saved.status, 200)
  assert.equal((await f.req('/captcha-settings/api/recovery', { revision: 1, password, totpCode: code() })).status, 200)
  let loginMail
  const f2 = await fixture(t, dir, { sendEmail: async (c) => {
    loginMail = c
  } })
  const pending = await (await f2.req('/api/login', { password })).json()
  const login = await f2.req('/api/login', { password, challengeId: pending.challengeId, emailCode: loginMail, totpCode: code() })
  assert.equal(login.status, 200)
  f2.setCookie(login)
  const recovery = await f2.req('/captcha-settings/api/recovery', { revision: 1, password, totpCode: code() })
  assert.equal(recovery.status, 200)
  const { codes } = await recovery.json()
  assert.equal(codes.length, 10)
  const store = openSecurityStore(dir)
  try {
    assert.equal(store.recoveryCount(), 10)
  } finally { store.close() }
  const raw = await readFile(join(dir, 'settings.sqlite'))
  assert.equal(raw.includes(Buffer.from(codes[0])), false)
  const f3 = await fixture(t, dir, { sendEmail: async (c) => {
    loginMail = c
  } })
  const p = await (await f3.req('/api/login', { password })).json()
  const attempt = { password, challengeId: p.challengeId, emailCode: loginMail, totpCode: codes[0] }
  assert.equal((await f3.req('/api/login', attempt)).status, 200)
  const f4 = await fixture(t, dir, { sendEmail: async (c) => {
    loginMail = c
  } })
  const next = await (await f4.req('/api/login', { password })).json()
  assert.equal((await f4.req('/api/login', { ...attempt, challengeId: next.challengeId, emailCode: loginMail })).status, 401)
  assert.equal(JSON.stringify(await (await f2.req('/captcha-settings/api')).json()).includes(secret.base32), false)
  const rollback = await f2.req('/captcha-settings/api/save', { revision: 1, restore: true, password })
  assert.equal(rollback.status, 200)
  assert.equal((await rollback.json()).settings.ENABLE_TOTP, '0')
})
test('managed settings cannot start with unauthenticated host', async (t) => {
  const dir = await temporary(t)
  assert.throws(() => createExtension({ CAPTCHA_SETTINGS_DIR: dir, ENABLE_AUTH: '0', SERVER_PASS: password }), /ENABLE_AUTH/)
  assert.throws(() => createExtension({ CAPTCHA_SETTINGS_DIR: dir }), /requires host authentication/)
})

test('hot activation invalidates old challenges and receipts, preserves admin session, and rollback is immediate', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir, { characterFactory: async () => ({ answer: 'ABCD2', publicData: { type: 'image' } }) })
  f.setCookie(await f.req('/api/login', { password }))
  const save = (revision, patch) => f.req('/captcha-settings/api/save', { revision, patch, password })
  assert.equal((await save(0, { CAPTCHA_TYPE: 'image' })).status, 200)
  const old = await (await f.req('/api/login/challenge', {})).json()
  const proof = await f.req('/api/login/challenge', { action: 'verify', captchaId: old.id, part: 'image', partId: old.id, proof: 'ABCD2' })
  assert.equal(proof.status, 200)
  const { receipt } = await proof.json()
  const unused = await (await f.req('/api/login/challenge', {})).json()
  assert.equal((await save(1, { CAPTCHA_TYPE: 'image,altcha' })).status, 200)
  assert.equal((await f.req('/api/login', { password, captchaId: old.id, captchaReceipt: receipt }, { cookie: '' })).status, 401)
  assert.equal((await f.req('/api/login', { password, captchaId: unused.id, captchaAnswer: 'ABCD2' }, { cookie: '' })).status, 401)
  assert.equal((await f.req('/captcha-settings/api')).status, 200)
  assert.equal((await (await f.req('/api/login/challenge', {})).json()).type, 'multiple')
  const restored = await f.req('/captcha-settings/api/save', { revision: 2, restore: true, password })
  assert.equal(restored.status, 200)
  assert.equal((await restored.json()).runningRevision, 3)
  assert.equal((await (await f.req('/api/login/challenge', {})).json()).type, 'image')
  assert.equal((await save(3, { CAPTCHA_TYPE: 'none' })).status, 200)
  assert.equal((await f.req('/api/login', { password }, { cookie: '' })).status, 200)
  assert.equal((await f.req('/captcha-settings/api')).status, 200)
})

test('where Tianai is not supported, adding it is refused with its reason and a policy that has it can still be saved', async (t) => {
  // An unverifiable location: Tianai is never treated as supported there.
  const before = process.env.PLUS_DEPLOYMENT_DIR
  process.env.PLUS_DEPLOYMENT_DIR = '/nonexistent/captcha-plus-location'
  t.after(() => {
    if (before === undefined) delete process.env.PLUS_DEPLOYMENT_DIR
    else process.env.PLUS_DEPLOYMENT_DIR = before
  })
  const where = { TIANAI_URL: '', TIANAI_TOKEN: '' }
  const f = await fixture(t, await temporary(t), {}, where)
  f.setCookie(await f.req('/api/login', { password }))
  const status = await (await f.req('/captcha-settings/api')).json()
  assert.equal(status.tianaiService.support.state, 'unknown')
  assert.equal(status.tianaiService.available, false)
  const refused = await f.req('/captcha-settings/api/save', { revision: 0, patch: { CAPTCHA_TYPE: 'tianai,image' }, password })
  assert.equal(refused.status, 422)
  assert.equal((await refused.json()).error, 'tianai-not-supported-here')
  assert.equal((await f.req('/captcha-settings/api/save', { revision: 0, patch: { CAPTCHA_TYPE: 'image' }, password })).status, 200)
  // A deployment whose saved policy already has Tianai (it was moved into
  // such a location): other settings are saved, Tianai stays restricted.
  const dir = await temporary(t)
  const g = await fixture(t, dir, {}, where)
  g.setCookie(await g.req('/api/login', { password }))
  const store = openSecurityStore(dir)
  try {
    store.save(0, { CAPTCHA_TYPE: 'tianai,image' })
  } finally {
    store.close()
  }
  const saved = await g.req('/captcha-settings/api/save', { revision: 1, patch: { TIANAI_IDLE_SLEEP: '0' }, password })
  assert.equal(saved.status, 200)
  const after = await (await g.req('/captcha-settings/api')).json()
  assert.equal(after.settings.TIANAI_IDLE_SLEEP, '0')
  assert.equal(after.settings.CAPTCHA_TYPE, 'tianai,image')
  assert.equal(after.tianaiService.support.state, 'unknown')
  assert.equal(after.tianaiService.available, false)
})

test('in-flight provider verdict cannot authorize after a settings revision changes', { timeout: 10000 }, async (t) => {
  const dir = await temporary(t)
  let release, entered
  const started = new Promise((resolve) => {
    entered = resolve
  })
  const verdict = new Promise((resolve) => {
    release = resolve
  })
  const f = await fixture(t, dir, { cloudProviders: { recaptcha: { publicConfig: { sitekey: 'fixture' }, verify: async () => {
    entered()
    return verdict
  } } } })
  f.setCookie(await f.req('/api/login', { password }))
  const saved = await f.req('/captcha-settings/api/save', { revision: 0, patch: { CAPTCHA_TYPE: 'recaptcha' }, password })
  assert.equal(saved.status, 200)
  const c = await (await f.req('/api/login/challenge', {})).json()
  const pending = f.req('/api/login', { password, captchaId: c.id, captchaAnswer: { token: 'fixture' } }, { cookie: '' })
  try {
    await started
    const changed = await f.req('/captcha-settings/api/save', { revision: 1, patch: { CAPTCHA_TYPE: 'image' }, password })
    assert.equal(changed.status, 200)
  } finally { release(true) }
  const result = await pending
  assert.equal(result.status, 401)
  assert.equal(result.headers.get('set-cookie'), null)
  assert.equal((await f.req('/captcha-settings/api')).status, 200)
})

test('persistent authenticator time steps survive reopening and retain per-identity history', async (t) => {
  const dir = await temporary(t)
  const a = new Secret({ size: 20 }).base32, b = new Secret({ size: 20 }).base32
  let store = openSecurityStore(dir)
  assert.equal(store.consumeTotpStep(a, 100), true)
  assert.equal(store.consumeTotpStep(a, 100), false)
  store.close()
  store = openSecurityStore(dir)
  try {
    assert.equal(store.consumeTotpStep(a, 99), false)
    assert.equal(store.consumeTotpStep(a.toLowerCase(), 100), false)
    assert.equal(store.consumeTotpStep(a, 101), true)
    assert.equal(store.consumeTotpStep(b, 100), true)
    assert.equal(store.consumeTotpStep(a, 100), false)
  } finally { store.close() }
})

test('registers the native settings link only when managed settings exist', async (t) => {
  const dir = await temporary(t)
  const env = { ENABLE_AUTH: '1', SERVER_PASS: password, CAPTCHA_TYPE: 'none' }
  const ext = createExtension({ ...env, CAPTCHA_SETTINGS_DIR: dir })
  assert.deepEqual(ext.settings, [{
    id: 'captcha-plus',
    title: { en: 'Login Security', zh: '登录安全' },
    path: '/captcha-settings/'
  }])
  assert.equal(createExtension(env).settings, undefined)
  assert.equal(createExtension({ ...env, CAPTCHA_TYPE: 'altcha' }).settings, undefined)
})

test('hidden-field resolver is allowlisted, respects saved overrides and returns no unset values', () => {
  const credentials = ['TENCENT_APP_SECRET', 'TENCENT_SECRET_ID', 'TENCENT_SECRET_KEY', 'GEETEST_KEY', 'TURNSTILE_SECRET_KEY', 'HCAPTCHA_SECRET_KEY', 'RECAPTCHA_API_KEY', 'SMTP_PASS', 'TOTP_SECRET']
  const bootstrap = Object.fromEntries([...deploymentFields.hidden, ...credentials].map(key => [key, 'fixture-env-' + key]))
  bootstrap.UNRELATED_FIELD = 'fixture-unrelated'
  const saved = Object.fromEntries(credentials.map(key => [key, 'fixture-saved-' + key]))
  for (const key of deploymentFields.hidden) {
    assert.deepEqual(configuredFieldValue(key, bootstrap, { [key]: 'not-a-host-value' }), { value: bootstrap[key], deployment: true })
  }
  for (const key of credentials) {
    assert.deepEqual(configuredFieldValue(key, bootstrap, saved), { value: saved[key], deployment: false })
    assert.deepEqual(configuredFieldValue(key, bootstrap, {}), { value: bootstrap[key], deployment: false })
    assert.equal(configuredFieldValue(key, bootstrap, { [key]: '' }), null)
  }
  for (const key of ['UNRELATED_FIELD', 'HOST', 'constructor', '__proto__', null, []]) {
    assert.throws(() => configuredFieldValue(key, bootstrap, saved), TypeError)
  }
  assert.equal(configuredFieldValue('SMTP_PASS', {}, {}), null)
})
test('individual field viewing requires a current authenticated session, password and revision; audits without storing values', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir, {}, { GEETEST_KEY: 'fixture-environment-value', SMTP_PASS: 'fixture-smtp-value' })
  const endpoint = '/captcha-settings/api/reveal-field'
  const body = { revision: 0, password, field: 'GEETEST_KEY' }
  assert.equal((await f.req(endpoint, body)).status, 401)
  f.setCookie(await f.req('/api/login', { password }))
  const ordinary = await (await f.req('/captcha-settings/api')).json()
  assert.equal(ordinary.credentialStatus.GEETEST_KEY.value, undefined)
  assert.equal(ordinary.credentialStatus.SMTP_PASS.value, undefined)
  assert.equal((await f.req(endpoint, body, { origin: 'https://other.example' })).status, 403)
  const rejected = await f.req(endpoint, { ...body, password: 'incorrect-fixture' })
  assert.equal(rejected.status, 403)
  assert.deepEqual(await rejected.json(), { error: 'incorrect-password' })
  assert.equal((await f.req(endpoint, { ...body, revision: 1 })).status, 409)
  assert.equal((await f.req(endpoint, { ...body, field: 'PATH' })).status, 400)
  assert.equal((await f.req(endpoint, { ...body, field: 'TOTP_SECRET' })).status, 404)
  const viewed = await f.req(endpoint, body)
  assert.equal(viewed.status, 200)
  assert.equal(viewed.headers.get('cache-control'), 'no-store')
  assert.deepEqual(await viewed.json(), { value: 'fixture-environment-value' })
  assert.deepEqual(await (await f.req(endpoint, { ...body, field: 'SMTP_PASS' })).json(), { value: 'fixture-smtp-value' })
  assert.deepEqual(await (await f.req(endpoint, { ...body, field: 'CAPTCHA_SETTINGS_DIR' })).json(), { value: dir })
  assert.equal((await f.req('/captcha-settings/api/save', { revision: 0, password, patch: { GEETEST_KEY: 'fixture-saved-value' } })).status, 200)
  assert.deepEqual(await (await f.req(endpoint, { ...body, revision: 1 })).json(), { value: 'fixture-saved-value' })
  const audit = await (await f.req('/captcha-settings/api/audit')).json()
  assert.equal(audit.entries.filter(e => e.event === 'credential-field-reveal').length, 3)
  assert.equal(audit.entries.filter(e => e.event === 'deployment-field-reveal').length, 1)
  assert.equal(JSON.stringify(audit).includes('fixture-saved-value'), false)
  assert.equal(JSON.stringify(audit).includes('fixture-environment-value'), false)
  assert.equal((await readFile(join(dir, 'settings.sqlite'))).includes(Buffer.from('fixture-saved-value')), false)
})

test('online update is session protected, reauthenticated and pinned to the latest stable tag', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir, { fetchRelease: async () => new Response(JSON.stringify({ tag_name: 'v99.0.0', draft: false, prerelease: false })) })
  const endpoint = '/captcha-settings/api/update'
  assert.equal((await f.req(endpoint)).status, 401)
  const login = await f.req('/api/login', { password })
  assert.equal(login.status, 200)
  f.setCookie(login)
  const first = await (await f.req(endpoint)).json()
  assert.equal(first.latest.tag, 'v99.0.0')
  assert.equal(first.agent.available, false)
  const queue = join(dir, 'online-update')
  await mkdir(queue, { mode: 0o700 })
  await writeFile(join(queue, 'status.json'), JSON.stringify({ state: 'idle', updatedAt: Date.now() }), { mode: 0o600 })
  const body = { tag: 'v99.0.0', backupConfirmed: true, password }
  assert.equal((await f.req(endpoint + '/start', body, { origin: 'https://other.example' })).status, 403)
  assert.equal((await f.req(endpoint + '/start', { ...body, password: 'wrong' })).status, 403)
  assert.equal((await f.req(endpoint + '/start', { ...body, backupConfirmed: false })).status, 400)
  assert.equal((await f.req(endpoint + '/start', { ...body, tag: 'v98.0.0' })).status, 409)
  const accepted = await f.req(endpoint + '/start', body)
  assert.equal(accepted.status, 202)
  assert.equal((await accepted.json()).state, 'queued')
  assert.equal((await f.req(endpoint + '/start', body)).status, 503)
  const job = JSON.parse(await readFile(join(queue, 'request.json'), 'utf8'))
  assert.equal(job.tag, 'v99.0.0')
  assert.deepEqual(Object.keys(job).sort(), ['id', 'tag'])
})

test('server QR enrollments have distinct domain-based names without replacing saved settings', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir)
  assert.equal((await f.req('/captcha-settings/api/seed', { password })).status, 401)
  f.setCookie(await f.req('/api/login', { password }))
  const a = await (await f.req('/captcha-settings/api/seed', { password })).json()
  const b = await (await f.req('/captcha-settings/api/seed', { password })).json()
  assert.match(a.name, /^fixture\.example:Administrator-[a-f0-9]{16}$/)
  assert.notEqual(a.name, b.name)
  assert.notEqual(a.secret, b.secret)
  assert.match(a.qr, /^data:image\/png;base64,/)
  const snapshot = await (await f.req('/captcha-settings/api')).json()
  assert.equal(snapshot.revision, 0)
  assert.equal(snapshot.configuredSecrets.TOTP_SECRET, false)
})

test('reCAPTCHA default score is effective and accurately labelled even without a stored field', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir)
  f.setCookie(await f.req('/api/login', { password }))
  const initial = await (await f.req('/captcha-settings/api')).json()
  assert.equal(initial.settings.RECAPTCHA_MIN_SCORE, '0.5')
  assert.deepEqual(initial.credentialStatus.RECAPTCHA_MIN_SCORE, { configured: true, source: 'default', value: '0.5' })
  let response = await f.req('/captcha-settings/api/save', { password, revision: 0, patch: { RECAPTCHA_MIN_SCORE: '0.7' } })
  assert.equal(response.status, 200)
  let saved = await response.json()
  assert.deepEqual(saved.credentialStatus.RECAPTCHA_MIN_SCORE, { configured: true, source: 'saved', value: '0.7' })
  response = await f.req('/captcha-settings/api/save', { password, revision: 1, patch: { RECAPTCHA_MIN_SCORE: '' } })
  assert.equal(response.status, 200)
  saved = await response.json()
  assert.equal(saved.settings.RECAPTCHA_MIN_SCORE, '0.5')
  assert.deepEqual(saved.credentialStatus.RECAPTCHA_MIN_SCORE, { configured: true, source: 'default', value: '0.5' })
})

test('proxy repair probe returns no data and never exposes or accepts web-configured proof secrets', async (t) => {
  const dir = await temporary(t)
  const token = 'e'.repeat(64)
  const f = await fixture(t, dir, {}, {
    PLUS_LOGIN_IP_SOURCE: 'trusted-proxy',
    PLUS_TRUSTED_PROXY_IPS: '127.0.0.1',
    PLUS_TRUSTED_PROXY_TOKEN: token
  })
  const headers = { 'x-electerm-client-ip': '127.0.0.2', 'x-electerm-proxy-token': token }
  assert.equal((await f.req('/captcha-settings/proxy-check')).status, 404)
  assert.equal((await f.req('/captcha-settings/proxy-check', undefined, { 'x-forwarded-for': '127.0.0.2' })).status, 404)
  const probe = await f.req('/captcha-settings/proxy-check', undefined, headers)
  assert.equal(probe.status, 204)
  assert.equal(await probe.text(), '')
  f.setCookie(await f.req('/api/login', { password }))
  const snap = await (await f.req('/captcha-settings/api', undefined, headers)).json()
  assert.equal(snap.ipStatus.currentIp, '127.0.0.2')
  assert.equal(snap.ipStatus.authenticatedProxy, true)
  assert.equal(JSON.stringify(snap).includes(token), false)
  assert.equal((await f.req('/captcha-settings/api/save', { password, revision: 0, patch: { PLUS_TRUSTED_PROXY_TOKEN: 'f'.repeat(64) } })).status, 400)
})

test('a hostname list saved in the console decides at once who gets the vendor\'s challenge', async (t) => {
  const f = await fixture(t, await temporary(t))
  f.setCookie(await f.req('/api/login', { password }))
  const save = async (revision, names) => assert.equal((await f.req('/captcha-settings/api/save', { password, revision, patch: { CAPTCHA_TYPE: 'turnstile', TURNSTILE_SITE_KEY: 'fixture-site-key', TURNSTILE_SECRET_KEY: 'fixture-secret-key', TURNSTILE_HOSTNAME: names } })).status, 200, names)
  // What earlier releases saved, one hostname, keeps its meaning.
  await save(0, 'fixture.example')
  assert.equal((await f.req('/api/login/challenge', {})).status, 200)
  await save(1, 'login.example')
  const refused = await f.req('/api/login/challenge', {})
  assert.equal(refused.status, 403)
  assert.equal((await refused.json()).error, 'hostname-not-authorized')
  const { hostnames } = await (await f.req('/captcha-settings/api')).json()
  assert.equal(hostnames.canonical, 'fixture.example')
  assert.deepEqual([hostnames.providers.turnstile.expected, hostnames.providers.turnstile.refused.hostname, hostnames.providers.turnstile.refused.count], [[{ name: 'login.example', confirmedAt: null }], 'fixture.example', 1])
  // The password alone is still not enough there.
  assert.equal((await f.req('/api/login', { password })).status, 401)
  await save(2, 'login.example, fixture.example')
  assert.equal((await f.req('/api/login/challenge', {})).status, 200)
})

test('proxy repair API requires existing session, correct password, exact authorized origin and explicit confirmations', async (t) => {
  const dir = await temporary(t)
  const f = await fixture(t, dir)
  const queue = join(dir, 'online-update')
  await mkdir(queue, { mode: 0o700 })
  const status = join(queue, 'status.json')
  await writeFile(status, JSON.stringify({ state: 'idle', updatedAt: Date.now(), repairDomain: 'fixture.example' }), { mode: 0o600 })
  const request = { password, backupConfirmed: true, directProxyConfirmed: true }
  assert.equal((await f.req('/captcha-settings/api/proxy-repair/start', request)).status, 401)
  f.setCookie(await f.req('/api/login', { password }))
  assert.equal((await f.req('/captcha-settings/api/proxy-repair/start', { ...request, password: 'wrong' })).status, 403)
  assert.equal((await f.req('/captcha-settings/api/proxy-repair/start', { ...request, directProxyConfirmed: false })).status, 400)
  assert.equal((await f.req('/captcha-settings/api/proxy-repair/start', { ...request, domain: 'other.example' })).status, 400)
  assert.equal((await f.req('/captcha-settings/api/proxy-repair/start', request, { origin: 'https://other.example' })).status, 403)
  await writeFile(status, JSON.stringify({ state: 'idle', updatedAt: Date.now() }))
  assert.equal((await f.req('/captcha-settings/api/proxy-repair/start', request)).status, 503)
  // One authorization covers every domain of the deployment, and no other.
  await writeFile(status, JSON.stringify({ state: 'idle', updatedAt: Date.now(), repairDomain: 'first.example', repairDomains: ['first.example', 'second.example'] }))
  assert.equal((await f.req('/captcha-settings/api/proxy-repair/start', request)).status, 403)
  await writeFile(status, JSON.stringify({ state: 'idle', updatedAt: Date.now(), repairDomain: 'fixture.example' }))
  const response = await f.req('/captcha-settings/api/proxy-repair/start', request)
  assert.equal(response.status, 202)
  const job = await response.json()
  assert.deepEqual(JSON.parse(await readFile(join(queue, 'request.json'), 'utf8')), { id: job.id, action: 'repair-ip' })
  assert.equal((await f.req('/captcha-settings/api/proxy-repair/start', request)).status, 503)
  const result = await (await f.req('/captcha-settings/api/update/status')).json()
  assert.equal(result.operation, 'repair-ip')
  assert.equal(result.state, 'queued')
})
