// scripts/inspect-settings.js: the host terminal's read-only view of the
// security settings. It must never print a secret and never change the store.
import test from 'node:test'
import assert from 'node:assert/strict'
import { spawnSync } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { mkdtempSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { inspectSecurityStore, openSecurityStore } from '../settings/store.js'

const script = fileURLToPath(new URL('../scripts/inspect-settings.js', import.meta.url))
const SECRET = 'fixture-private-provider-secret'
const digest = dir => readdirSync(dir).sort().map(name => name + ':' + createHash('sha256').update(readFileSync(join(dir, name))).digest('hex')).join('\n')

function temporary(t) {
  const root = mkdtempSync(join(tmpdir(), 'captcha-inspect-'))
  t.after(() => rmSync(root, { recursive: true, force: true }))
  return root
}
function inspect(args, env = {}) {
  const r = spawnSync(process.execPath, [script, ...args], { encoding: 'utf8', env: { PATH: process.env.PATH, ...env } })
  return { status: r.status, out: r.stdout, data: r.stdout ? JSON.parse(r.stdout) : null, err: r.stderr }
}

test('the summary holds the policy and no secret, and changes nothing', (t) => {
  const dir = join(temporary(t), 'captcha-plus')
  const store = openSecurityStore(dir)
  store.save(0, { CAPTCHA_TYPE: 'tianai,turnstile', TURNSTILE_SITE_KEY: 'site', TURNSTILE_SECRET_KEY: SECRET, TURNSTILE_HOSTNAME: 'login.example.com', HCAPTCHA_SECRET_KEY: SECRET })
  store.recordAudit('login-success', 1)
  store.close()
  const before = digest(dir)
  const { status, out, data } = inspect(['--dir', dir])
  assert.equal(status, 0)
  assert.equal(digest(dir), before)
  for (const hidden of [SECRET, 'login.example.com', '"site"']) assert.equal(out.includes(hidden), false)
  assert.deepEqual(data.captcha, { types: ['tianai', 'turnstile'], saved: true })
  assert.equal(data.providers.turnstile, 'configured')
  assert.equal(data.providers.hcaptcha, 'incomplete')
  assert.equal(data.providers.geetest, 'none')
  assert.deepEqual([data.revision, data.login.current], [1, true])
  // Settings saved after the last sign-in are not proved by it.
  const again = openSecurityStore(dir)
  again.save(1, { CAPTCHA_TYPE: 'image' })
  again.close()
  assert.equal(inspect(['--dir', dir]).data.login.current, false)
})

test('a key of another database is told apart from an intact pair', (t) => {
  const dir = join(temporary(t), 'captcha-plus')
  const store = openSecurityStore(dir)
  store.save(0, { CAPTCHA_TYPE: 'image' })
  store.close()
  assert.equal(inspectSecurityStore(dir).value.CAPTCHA_TYPE, 'image')
  writeFileSync(join(dir, 'settings.key'), randomBytes(32), { mode: 0o600 })
  const { status, data } = inspect(['--dir', dir])
  assert.deepEqual([status, data], [4, { present: true, paired: false }])
})

test('without a store only the environment is reported, and none is created', (t) => {
  const root = temporary(t)
  writeFileSync(join(root, '.env'), 'CAPTCHA_TYPE=tianai\n')
  const { status, data } = inspect(['--dir', join(root, 'none'), '--env-file', join(root, '.env')])
  assert.equal(status, 3)
  assert.deepEqual(data, { present: false, captcha: { types: ['tianai'], saved: false }, tianai: { external: false } })
  assert.deepEqual(readdirSync(root), ['.env'])
})
