// The host's way out when nobody can pass the sign-in CAPTCHA
// (scripts/login-captcha.js): one setting changes, everything else holds.
import assert from 'node:assert/strict'
import { fork, spawnSync } from 'node:child_process'
import { randomBytes } from 'node:crypto'
import { once } from 'node:events'
import { mkdir, mkdtemp, rm, symlink, writeFile } from 'node:fs/promises'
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

test('locked out by an unusable provider: ALTCHA instead, with the same password and second factor', { timeout: 60000 }, async (t) => {
  const dir = await mkdtemp(join(tmpdir(), 'electerm-lockout-'))
  t.after(() => rm(dir, { recursive: true, force: true }))
  for (const name of ['dist', 'package.json', 'node_modules']) await symlink(join(host, name), join(dir, name), name === 'package.json' ? 'file' : 'dir')
  await mkdir(join(dir, 'home'), { mode: 0o700 })
  await writeFile(join(dir, 'config.js'), 'import { createExtension } from ' + JSON.stringify(new URL('../index.js', import.meta.url).href) + '; export const extensions = [createExtension()]')
  const settings = join(dir, 'settings')
  const secret = new Secret().base32
  const saved = { CAPTCHA_TYPE: 'turnstile', TURNSTILE_SITE_KEY: 'unusable-fixture-key', TURNSTILE_SECRET_KEY: randomBytes(16).toString('hex'), TURNSTILE_HOSTNAME: 'localhost', ENABLE_TOTP: '1', TOTP_SECRET: secret, ENABLE_LOGIN_IP_BAN: '1' }
  const store = openSecurityStore(settings)
  store.save(0, saved)
  const codes = store.generateRecoveryCodes(1, secret)
  store.close()
  const start = async () => {
    const child = fork(new URL('./serve.js', import.meta.url), [], { cwd: dir, env: { ...process.env, ELECTERM_WEB_DIR: host, HOME: join(dir, 'home'), DB_PATH: join(dir, 'db'), CAPTCHA_SETTINGS_DIR: settings, NODE_ENV: 'production', HOST: '127.0.0.1', PUBLIC_ORIGIN: '', ENABLE_AUTH: '1', SERVER_PASS: password, DISABLE_LOCAL_TERMINAL: '1' }, stdio: ['ignore', 'ignore', 'inherit', 'ipc'] })
    const [{ port }] = await once(child, 'message')
    const base = 'http://localhost:' + port
    const post = async (path, body, cookie) => {
      const response = await fetch('http://127.0.0.1:' + port + path, { method: 'POST', headers: { 'Origin': base.replace('localhost', '127.0.0.1'), 'Content-Type': 'application/json', ...(cookie ? { Cookie: cookie } : {}) }, body: JSON.stringify(body) })
      return { status: response.status, body: await response.json().catch(() => null), cookies: response.headers.getSetCookie().map(value => value.split(';')[0]).join('; ') }
    }
    const stop = async () => {
      if (child.exitCode !== null || child.signalCode) return
      const exited = once(child, 'exit')
      child.kill('SIGKILL')
      await exited
    }
    t.after(stop)
    return { post, stop }
  }
  let f = await start()
  const wrong = await f.post('/api/login', { password })
  assert.equal(wrong.status, 401, 'the password alone')
  const seen = run(settings, 'inspect')
  assert.deepEqual([seen.revision, seen.types, seen.works.altcha], [1, ['turnstile'], true])
  // It cannot be used to weaken the sign-in, nor on settings changed since.
  for (const [args, error] of [
    [['switch', '--revision', '1', '--types', 'none'], 'invalid-types'],
    [['switch', '--revision', '1', '--types', ''], 'invalid-types'],
    [['switch', '--revision', '1', '--types', 'recaptcha'], 'invalid-types'],
    [['switch', '--revision', '1', '--types', 'altcha,altcha'], 'invalid-types'],
    [['switch', '--revision', '7', '--types', 'altcha'], 'settings-changed'],
    [['switch', '--types', 'altcha'], 'settings-changed'],
    [['undo', '--revision', '0'], 'settings-changed'],
    [['save'], 'invalid-request']
  ]) assert.deepEqual(run(settings, ...args), { status: 1, error }, args.join(' '))
  assert.equal(run(join(dir, 'nowhere'), 'inspect').error, 'no-settings')
  assert.deepEqual(run(settings, 'switch', '--revision', '1', '--types', 'altcha'), { status: 0, revision: 2, types: ['altcha'] })
  // Everything else is as it was, recovery codes included.
  const after = openSecurityStore(settings)
  assert.deepEqual(after.read(), { revision: 2, value: { ...saved, CAPTCHA_TYPE: 'altcha' } })
  assert.equal(after.recoveryCount(), codes.length)
  assert.deepEqual(after.listAudit().map(entry => entry.event).slice(0, 2), ['captcha-host-recovery', 'settings-save'])
  after.close()
  await f.stop()
  f = await start()
  const asked = await f.post('/api/login/challenge', { browser: true })
  const [part] = asked.body.challenges || [asked.body]
  assert.equal(part.type, 'altcha')
  const solution = await solveChallenge({ challenge: part.challenge, deriveKey })
  const proof = { payload: Buffer.from(JSON.stringify({ challenge: part.challenge, solution })).toString('base64') }
  const checked = await f.post('/api/login/challenge', { action: 'verify', captchaId: asked.body.id, part: 'altcha', partId: part.id, proof }, asked.cookies)
  assert.equal(checked.status, 200)
  const first = await f.post('/api/login', { password, captchaId: asked.body.id, captchaReceipt: checked.body.receipt }, asked.cookies)
  assert.equal(first.status, 202, 'the second factor is still asked for')
  assert.doesNotMatch(first.cookies, /electerm_session/)
  const totpCode = new TOTP({ secret: Secret.fromBase32(secret) }).generate()
  const done = await f.post('/api/login', { password, challengeId: first.body.challengeId, totpCode }, asked.cookies)
  assert.equal(done.status, 200)
  assert.match(done.cookies, /electerm_session/)
  // And back: the settings before the switch, whatever they were.
  assert.deepEqual(run(settings, 'undo', '--revision', '2'), { status: 0, revision: 3 })
  const back = openSecurityStore(settings)
  assert.deepEqual(back.read().value, saved)
  back.close()
})
