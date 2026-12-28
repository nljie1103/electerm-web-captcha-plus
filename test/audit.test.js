// The security audit log: batched writes from the sign-in path (v0.13.0).
import test from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { mkdtemp, readFile, rm } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { setImmediate as nextTurn } from 'node:timers/promises'
import { createExtension } from '../index.js'
import { healthEventProviders, healthEvents } from '../captcha/health.js'
import { eventLabel, eventLabels } from '../settings/audit-text.js'
import { auditEvent, auditEvents, openSecurityStore } from '../settings/store.js'
import { functionalLimits } from './limits-env.js'

async function temporary(t) {
  const path = await mkdtemp(join(tmpdir(), 'captcha-audit-'))
  t.after(() => rm(path, { recursive: true, force: true }))
  return path
}

const entries = (dir) => {
  const store = openSecurityStore(dir)
  try {
    return store.listAudit()
  } finally { store.close() }
}

test('a batch is checked as a whole and written in order', async (t) => {
  const dir = await temporary(t)
  const store = openSecurityStore(dir)
  try {
    assert.throws(() => store.recordAudits([{ event: 'login-failure', at: 1 }, { event: 'not-an-event', at: 2 }], 0), TypeError)
    assert.throws(() => store.recordAudits([{ event: 'login-failure', at: -1 }], 0), TypeError)
    assert.equal(store.listAudit().length, 0, 'nothing of a refused batch is written')
    store.recordAudits([{ event: 'login-failure', at: 10 }, { event: 'login-success', at: 11 }], 0)
    store.recordAudits([], 0)
    store.recordAudit('logout', 0)
    assert.deepEqual(store.listAudit().map(e => [e.event, e.at]).slice(1), [['login-success', 11], ['login-failure', 10]])
    assert.equal(store.listAudit()[0].event, 'logout')
  } finally { store.close() }
})

// One sign-in as the host runs it, refused at the password.
async function failedSignIn(login, ip) {
  const res = Object.assign(new EventEmitter(), {
    statusCode: 200,
    writableFinished: false,
    set() {
      return this
    },
    status(code) {
      this.statusCode = code
      return this
    },
    json() {
      this.finish()
      return this
    },
    getHeader() {},
    finish() {
      this.writableFinished = true
      this.emit('finish')
    }
  })
  const request = { socket: { remoteAddress: ip }, headers: {}, rawHeaders: [], body: {}, res }
  if (await login.beforePassword(request) && !res.writableFinished) {
    res.statusCode = 401
    res.finish()
  }
  return res.statusCode
}

test('what the health monitor reports, the store accepts and the console can say', async () => {
  const source = await readFile(new URL('../captcha/health.js', import.meta.url), 'utf8')
  const sent = new Set([...source.matchAll(/'(captcha-(?:provider|recovery|failover|fallback)-[a-z-]+)'/g)].map(m => m[1]))
  assert.deepEqual([...sent].sort(), [...healthEvents].sort(), 'the list names every event the monitor sends')
  for (const event of healthEvents) for (const provider of healthEventProviders) assert.equal(auditEvent(event + ':' + provider), true, event + ':' + provider)
  for (const bad of ['captcha-provider-restricted', 'captcha-provider-restricted:other', 'captcha-provider-restricted:tianai:192.0.2.1', 'captcha-unknown:tianai']) assert.equal(auditEvent(bad), false, bad)
  for (const event of [...healthEvents, ...auditEvents]) {
    assert.equal(eventLabels[event]?.length, 2, event + ' has a text')
    assert.match(eventLabels[event][1], /[\u4e00-\u9fff]/, event)
  }
  assert.equal(eventLabel('captcha-provider-restricted:tianai', (en, zh) => zh), '此部署位置不支持该验证码服务 · 天爱')
  assert.equal(eventLabel('captcha-provider-restricted:tianai', en => en), 'CAPTCHA service not supported in this location · Tianai')
  assert.equal(eventLabel('captcha-fallback-js-active:renderer:js', en => en), 'Pure JavaScript fallback in use · Fallback renderer (pure JavaScript)')
})

test('a genuine restriction of Tianai is one entry in the log, without an address', async (t) => {
  const dir = await temporary(t)
  const tianaiProvider = { probe: async () => ({ result: 'restricted', code: 'environment-protected' }), generate: async () => ({}), verify: async () => false }
  const { login } = createExtension({ ...functionalLimits, ENABLE_AUTH: '1', SERVER_PASS: 'fixture-only-password', CAPTCHA_TYPE: 'tianai', PLUS_LOGIN_IP_SOURCE: 'direct', CAPTCHA_SETTINGS_DIR: dir }, { tianaiProvider })
  assert.ok(login)
  let found = []
  for (let i = 0; i < 100 && !found.length; i++) {
    await new Promise(resolve => setTimeout(resolve, 20))
    found = entries(dir)
  }
  assert.deepEqual(found.map(({ event }) => event), ['captcha-provider-restricted:tianai'])
  assert.deepEqual(Object.keys(found[0]).sort(), ['at', 'event', 'revision', 'seq'])
})

test('failed sign-ins in one turn are all recorded after it', async (t) => {
  const dir = await temporary(t)
  const { login } = createExtension({ ...functionalLimits, ENABLE_AUTH: '1', SERVER_PASS: 'fixture-only-password', CAPTCHA_TYPE: 'none', PLUS_LOGIN_IP_SOURCE: 'direct', CAPTCHA_SETTINGS_DIR: dir })
  const statuses = await Promise.all([1, 2, 3, 4, 5].map(i => failedSignIn(login, '198.51.100.' + i)))
  assert.deepEqual(statuses, [401, 401, 401, 401, 401])
  await nextTurn()
  await nextTurn()
  const failures = entries(dir).filter(e => e.event === 'login-failure')
  assert.equal(failures.length, 5)
  assert.ok(failures.every(e => e.revision === 0 && Number.isSafeInteger(e.at)))
})

test('a settings directory Docker created for the mount point below it becomes private; one with content does not', async (t) => {
  const { chmodSync, mkdirSync, statSync, writeFileSync } = await import('node:fs')
  const base = await temporary(t)
  const fresh = join(base, 'fresh')
  mkdirSync(join(fresh, 'online-update'), { recursive: true })
  chmodSync(fresh, 0o755)
  openSecurityStore(fresh).close()
  assert.equal(statSync(fresh).mode & 0o777, 0o700)
  const used = join(base, 'used')
  mkdirSync(used)
  writeFileSync(join(used, 'settings.key'), Buffer.alloc(32), { mode: 0o600 })
  chmodSync(used, 0o755)
  assert.throws(() => openSecurityStore(used), /private/)
})
