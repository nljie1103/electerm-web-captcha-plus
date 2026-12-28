// What was changed for the code scanning alerts on v0.15.1, one test for each
// kind (the numbers are GitHub's): the behaviour that made the alert possible
// is gone, and what the code protects still holds.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { execFileSync, spawnSync } from 'node:child_process'
import { chmodSync, linkSync, mkdtempSync, mkdirSync, readFileSync, renameSync, rmSync, statSync, symlinkSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { fileURLToPath } from 'node:url'
import { canonicalSecret } from '../login/totp-secret.js'
import { createTotp } from '../login/totp.js'
import { createConsoleSessions } from '../settings/console-session.js'
import { openSecurityStore } from '../settings/store.js'
import { host } from './host.js'

const secret = 'JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP'
function temporary(t) {
  const dir = mkdtempSync(join(tmpdir(), 'code-scanning-'))
  t.after(() => rmSync(dir, { recursive: true, force: true }))
  return dir
}

test('#42: padding of an authenticator secret is removed in linear time, and only up to a length', () => {
  assert.equal(canonicalSecret(secret.toLowerCase() + '===='), secret)
  assert.equal(canonicalSecret('====') + canonicalSecret('') + canonicalSecret(null), '')
  assert.equal(canonicalSecret('A=B=='), 'A=B', 'only at the end')
  assert.equal(createTotp(secret + '===').secret.base32, secret)
  // Long runs of "=" that do not reach the end made the expression quadratic.
  const hostile = '='.repeat(4000) + 'A'
  const start = process.hrtime.bigint()
  for (let i = 0; i < 1000; i++) canonicalSecret(hostile)
  assert.equal(canonicalSecret('='.repeat(1_000_000) + 'A'), '', 'longer than any secret: not looked at')
  assert.ok(process.hrtime.bigint() - start < 500_000_000n)
  assert.throws(() => createTotp('='.repeat(1_000_000)), /Base32/)
})

test('#23, #35: the settings key and database are checked and read as one open file', (t) => {
  const dir = join(temporary(t), 'store')
  openSecurityStore(dir).close()
  const key = join(dir, 'settings.key')
  const database = join(dir, 'settings.sqlite')
  const original = readFileSync(key)
  openSecurityStore(dir).close()
  assert.deepEqual(readFileSync(key), original, 'an existing key is never replaced')
  assert.deepEqual([key, database].map(path => statSync(path).mode & 0o777), [0o600, 0o600])
  const refused = /private non-symlink/
  chmodSync(key, 0o640)
  assert.throws(() => openSecurityStore(dir), refused, 'readable by others')
  chmodSync(key, 0o600)
  linkSync(key, join(dir, 'second-name'))
  assert.throws(() => openSecurityStore(dir), refused, 'a second name')
  rmSync(join(dir, 'second-name'))
  const elsewhere = join(dir, 'elsewhere')
  renameSync(key, elsewhere)
  symlinkSync(elsewhere, key)
  assert.throws(() => openSecurityStore(dir), refused, 'a link')
  rmSync(key)
  assert.throws(() => openSecurityStore(dir), /restore the original key/, 'a lost key is not made up')
  mkdirSync(key)
  assert.throws(() => openSecurityStore(dir), refused, 'a directory')
  rmSync(key, { recursive: true })
  // A pipe must not make the start wait for a writer.
  execFileSync('mkfifo', ['-m', '600', key])
  assert.throws(() => openSecurityStore(dir), refused, 'a pipe')
  rmSync(key)
  renameSync(elsewhere, key)
  openSecurityStore(dir).close()
})

test('#81: the console password is compared whole, without a hash of it', () => {
  const who = { binding: 'session', identity: 'admin' }
  const answer = (password, supplied) => createConsoleSessions({ password }).verify(who, supplied).ok === true
  const right = 'pass wörd ✓ 密码'
  assert.equal(answer(right, right), true)
  for (const wrong of [right + ' ', right.slice(0, -1), right.toUpperCase(), '', '\0', undefined, null, 5, [right], 'x'.repeat(5000)]) assert.equal(answer(right, wrong), false, String(wrong).slice(0, 20))
  // Zero bytes and lengths cannot be confused with the filling.
  assert.equal(answer('a', 'a\0'), false)
  assert.equal(answer('a\0', 'a'), false)
  const longest = '密'.repeat(4096)
  assert.equal(answer(longest, longest), true)
  assert.equal(answer(longest + 'a', longest), false)
  assert.equal(answer(longest + 'a', longest + 'b'), false, 'longer than the console accepts')
  assert.doesNotMatch(readFileSync(new URL('../settings/console-session.js', import.meta.url), 'utf8'), /createHash\('sha256'\)\.update\((?:value|password|supplied)/)
})

test('#45: the registration is checked and read as one open file, and never written through a link', (t) => {
  const dir = temporary(t)
  writeFileSync(join(dir, 'package.json'), readFileSync(join(host, 'package.json')))
  mkdirSync(join(dir, 'src/app/lib'), { recursive: true })
  const script = fileURLToPath(new URL('../scripts/manage-host.js', import.meta.url))
  const { hostFiles } = JSON.parse(execFileSync(process.execPath, ['--input-type=module', '-e', 'import { hostFiles } from ' + JSON.stringify(new URL('../host-compat.js', import.meta.url).href) + '; console.log(JSON.stringify({ hostFiles }))'], { encoding: 'utf8' }))
  mkdirSync(join(dir, hostFiles.browserAuth, '..'), { recursive: true })
  writeFileSync(join(dir, hostFiles.browserAuth), '')
  const run = action => spawnSync(process.execPath, [script, action, dir], { encoding: 'utf8', env: { ...process.env, CAPTCHA_PLUS_LANG: 'en' } })
  const state = () => /registration: (.*)\n/.exec(run('status').stdout)[1]
  const config = join(dir, 'config.js')
  assert.equal(state(), 'absent')
  assert.equal(run('install').status, 0)
  assert.equal(state(), 'managed')
  // The same text behind a link is somebody else's arrangement.
  const elsewhere = join(dir, 'other.js')
  renameSync(config, elsewhere)
  symlinkSync(elsewhere, config)
  const before = readFileSync(elsewhere, 'utf8')
  assert.equal(state(), 'custom')
  for (const action of ['install', 'uninstall']) assert.equal(run(action).status, 1, action)
  assert.equal(readFileSync(elsewhere, 'utf8'), before)
  rmSync(config)
  mkdirSync(config)
  assert.equal(state(), 'custom', 'a directory')
})
