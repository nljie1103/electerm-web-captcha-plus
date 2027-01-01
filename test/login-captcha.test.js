// The host's way out when nobody can pass the sign-in CAPTCHA
// (scripts/login-captcha.js): one setting changes, everything else holds.
import assert from 'node:assert/strict'
import { fork, spawnSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
import { DatabaseSync } from 'node:sqlite'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { test } from 'node:test'
import { fileURLToPath } from 'node:url'
import { solveChallenge } from 'altcha-lib'
import { deriveKey } from 'altcha-lib/algorithms/pbkdf2'
import { Secret, TOTP } from 'otpauth'
import { host } from './host.js'
import { openSecurityStore } from '../settings/store.js'

const password = 'login-captcha-password'
const script = fileURLToPath(new URL('../scripts/login-captcha.js', import.meta.url))
const run = (dir, ...args) => {
  const done = spawnSync(process.execPath, [script, ...args, '--dir', dir], { encoding: 'utf8' })
  return { status: done.status, ...JSON.parse(done.stdout) }
}

// The real host with these saved settings; start() may be called again, on the
// same settings, after stop().
async function deployment(t, saved) {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-lockout-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), 'import { createExtension } from ' + JSON.stringify(new URL('../index.js', import.meta.url).href) + '; export const extensions = [createExtension()]')
  const settings = join(dir, 'settings')
  const store = openSecurityStore(settings)
  store.save(0, saved)
  const start = async () => {
    const child = fork(new URL('./serve.js', import.meta.url), [], { cwd: dir, env: { ...process.env, ELECTERM_WEB_DIR: host, HOME: join(dir, 'home'), DB_PATH: join(dir, 'db'), CAPTCHA_SETTINGS_DIR: settings, NODE_ENV: 'production', HOST: '127.0.0.1', PUBLIC_ORIGIN: '', ENABLE_AUTH: '1', SERVER_PASS: password, DISABLE_LOCAL_TERMINAL: '1' }, stdio: ['ignore', 'ignore', 'inherit', 'ipc'] })
    const [{ port }] = await once(child, 'message')
    const origin = 'http://127.0.0.1:' + port
    const post = async (path, body, cookie) => {
      const response = await fetch(origin + path, { method: 'POST', headers: { 'Origin': origin, 'Content-Type': 'application/json', ...(cookie ? { Cookie: cookie } : {}) }, body: JSON.stringify(body) })
      return { status: response.status, body: await response.json().catch(() => null), cookies: response.headers.getSetCookie().map(value => value.split(';')[0]).join('; ') }
    }
    const stop = async () => {
      if (child.exitCode !== null || child.signalCode) return
      const exited = once(child, 'exit')
      child.kill('SIGKILL')
      await exited
    }
    t.after(stop)
    // What a visitor is asked for, in order.
    const asked = async () => kinds(await post('/api/login/challenge', { browser: true }))
    return { origin, post, stop, asked }
  }
  return { dir, settings, store, start }
}
const kinds = ({ body }) => (body.challenges || [body]).map(part => part.type)
// A visitor's own work for an ALTCHA challenge of this test's server.
async function altchaReceipt(f, asked) {
  const part = (asked.body.challenges || [asked.body]).find(part => part.type === 'altcha')
  const solution = await solveChallenge({ challenge: part.challenge, deriveKey })
  const proof = { payload: Buffer.from(JSON.stringify({ challenge: part.challenge, solution })).toString('base64') }
  const checked = await f.post('/api/login/challenge', { action: 'verify', captchaId: asked.body.id, part: 'altcha', partId: part.id, proof }, asked.cookies)
  assert.equal(checked.status, 200)
  return checked.body.receipt
}

test('locked out by an unusable provider: ALTCHA instead, with the same password and second factor', { timeout: 60000 }, async (t) => {
  const secret = new Secret().base32
  const saved = { CAPTCHA_TYPE: 'turnstile', TURNSTILE_SITE_KEY: 'unusable-fixture-key', TURNSTILE_SECRET_KEY: randomBytes(16).toString('hex'), TURNSTILE_HOSTNAME: 'localhost', ENABLE_TOTP: '1', TOTP_SECRET: secret, ENABLE_LOGIN_IP_BAN: '1' }
  const { dir, settings, store, start } = await deployment(t, saved)
  const codes = store.generateRecoveryCodes(1, secret)
  store.close()
  let f = await start()
  const wrong = await f.post('/api/login', { password })
  assert.equal(wrong.status, 401, 'the password alone')
  const seen = run(settings, 'inspect')
  assert.deepEqual([seen.revision, seen.types, seen.providers.altcha.state, seen.providers.turnstile.state], [1, ['turnstile'], 'ready', 'ready'])
  assert.deepEqual([seen.providers.recaptcha.state, seen.change, seen.protocol], ['none', null, 2])
  // It cannot be used to weaken the sign-in, nor on settings changed since.
  const planned = run(settings, 'recover')
  assert.deepEqual([planned.status, planned.revision, planned.after, planned.removed, planned.added], [0, 1, ['altcha'], ['turnstile'], ['altcha']])
  for (const [args, answer] of [
    [['recover', '--revision', '1', '--expect', 'none'], { error: 'plan-changed' }],
    [['recover', '--revision', '1', '--expect', ''], { error: 'plan-changed' }],
    [['recover', '--revision', '1'], { error: 'plan-changed' }],
    [['recover', '--revision', '1', '--expect', 'recaptcha'], { error: 'plan-changed' }],
    [['recover', '--revision', '1', '--expect', 'altcha,image'], { error: 'plan-changed' }],
    [['recover', '--revision', '7', '--expect', 'altcha'], { error: 'settings-changed' }],
    [['recover', '--remove', 'recaptcha'], { error: 'not-selected', provider: 'recaptcha' }],
    [['recover', '--remove', 'none'], { error: 'unknown-provider', provider: 'none' }],
    [['recover', '--remove', 'turnstile', '--remove', 'turnstile'], { error: 'duplicate-provider', provider: 'turnstile' }],
    [['switch', '--revision', '1'], { error: 'invalid-request' }],
    [['undo', '--revision', '0'], { error: 'settings-changed' }],
    // Nothing from the host terminal is there to be undone.
    [['undo', '--revision', '1'], { error: 'settings-changed' }],
    [['save'], { error: 'invalid-request' }]
  ]) assert.deepEqual(run(settings, ...args), { status: 1, ...answer }, args.join(' '))
  assert.equal(run(join(dir, 'nowhere'), 'inspect').error, 'no-settings')
  const switched = run(settings, 'recover', '--revision', '1', '--expect', 'altcha', '--by', 'root')
  assert.deepEqual([switched.status, switched.revision, switched.after, switched.change.op, switched.change.by], [0, 2, ['altcha'], 'recover', 'root'])
  assert.doesNotMatch(JSON.stringify([seen, planned, switched]), new RegExp([saved.TURNSTILE_SECRET_KEY, secret, saved.TURNSTILE_SITE_KEY].join('|')))
  // Everything else is as it was, recovery codes included.
  const after = openSecurityStore(settings)
  assert.deepEqual(after.read(), { revision: 2, value: { ...saved, CAPTCHA_TYPE: 'altcha' } })
  assert.equal(after.recoveryCount(), codes.length)
  assert.deepEqual(after.listAudit().map(entry => entry.event).slice(0, 2), ['captcha-host-recovery', 'settings-save'])
  after.close()
  await f.stop()
  f = await start()
  const asked = await f.post('/api/login/challenge', { browser: true })
  assert.deepEqual((asked.body.challenges || [asked.body]).map(part => part.type), ['altcha'])
  const captchaReceipt = await altchaReceipt(f, asked)
  const first = await f.post('/api/login', { password, captchaId: asked.body.id, captchaReceipt }, asked.cookies)
  assert.equal(first.status, 202, 'the second factor is still asked for')
  assert.doesNotMatch(first.cookies, /electerm_session/)
  const totpCode = new TOTP({ secret: Secret.fromBase32(secret) }).generate()
  const done = await f.post('/api/login', { password, challengeId: first.body.challengeId, totpCode }, asked.cookies)
  assert.equal(done.status, 200)
  assert.match(done.cookies, /electerm_session/)
  // And back: the settings before the switch, whatever they were.
  assert.deepEqual(run(settings, 'undo', '--revision', '2'), { status: 0, protocol: 2, revision: 3 })
  const back = openSecurityStore(settings)
  assert.deepEqual(back.read().value, saved)
  back.close()
})

test('a temporary change ends in the running service and before a stopped one answers again', { timeout: 120000 }, async (t) => {
  const { settings, store, start } = await deployment(t, { CAPTCHA_TYPE: 'image,altcha' })
  t.after(() => store.close())
  const change = () => {
    const planned = run(settings, 'change', '--disable', 'image', '--minutes', '5')
    assert.deepEqual([planned.status, planned.after], [0, ['altcha']])
    assert.equal(run(settings, 'change', '--disable', 'image', '--minutes', '5', '--revision', String(planned.revision), '--expect', 'altcha').status, 0)
  }
  const endsIn = (ms) => {
    const { seq, ...data } = store.captchaChange()
    const db = new DatabaseSync(join(settings, 'settings.sqlite'))
    db.prepare('UPDATE captcha_changes SET data=? WHERE seq=?').run(JSON.stringify({ ...data, expiresAt: Date.now() + ms }), seq)
    db.close()
  }
  change()
  endsIn(8000)
  let f = await start()
  // (Two challenges a second are what one visitor gets.)
  const early = await f.post('/api/login/challenge', { browser: true })
  assert.deepEqual(kinds(early), ['altcha'])
  const captchaReceipt = await altchaReceipt(f, early)
  const late = await f.post('/api/login/challenge', { browser: true })
  const unused = await altchaReceipt(f, late)
  const signedIn = await f.post('/api/login', { password, captchaId: early.body.id, captchaReceipt }, early.cookies)
  assert.equal(signedIn.status, 200)
  const opened = await f.post('/captcha-settings/api/session', { password }, signedIn.cookies)
  assert.notEqual(opened.status, 401)
  // Nobody asks for anything: the service's own timer writes it.
  while (store.captchaChange().state === 'active') await new Promise(resolve => setTimeout(resolve, 200))
  assert.deepEqual([store.captchaChange().state, store.captchaChange().endedBy, store.read().value.CAPTCHA_TYPE], ['expired', 'expiry', 'image,altcha'])
  assert.deepEqual(await f.asked(), ['image', 'altcha'])
  // An answer to the reduced challenge no longer signs in; the session of
  // somebody who did before stays.
  assert.equal((await f.post('/api/login', { password, captchaId: late.body.id, captchaReceipt: unused }, late.cookies)).status, 401)
  assert.notEqual((await f.post('/captcha-settings/api/session', { password }, signedIn.cookies)).status, 401)
  assert.equal((await f.post('/captcha-settings/api/session', { password })).status, 401)
  await f.stop()
  // Overdue while the service was stopped.
  change()
  endsIn(-1000)
  f = await start()
  assert.deepEqual(await f.asked(), ['image', 'altcha'])
  assert.equal(store.captchaChange().state, 'expired')
  // Not yet: a restart alone neither ends nor prolongs it.
  await f.stop()
  change()
  const { expiresAt } = store.captchaChange()
  f = await start()
  assert.deepEqual(await f.asked(), ['altcha'])
  assert.deepEqual([store.captchaChange().state, store.captchaChange().expiresAt], ['active', expiresAt])
})
