import { test } from 'node:test'
import assert from 'node:assert/strict'
import { closeSync, fstatSync, mkdirSync, mkdtempSync, openSync, readdirSync, readFileSync, rmSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { limitDefaults, limitFields, limitPairs, stateCeilings } from '../limits/catalog.js'
import { createProtection } from '../limits/engine.js'
import { createGate, createKeyedGate, LimitError } from '../limits/gate.js'
import { clientKey, createSessionKeys } from '../limits/identity.js'
import { CANCELLED, CONCURRENCY_LIMITED, QUEUE_FULL, RATE_LIMITED, RESOURCE_BUDGET_EXHAUSTED, httpAnswer } from '../limits/outcomes.js'
import { limitPolicy, limitWarnings, validateLimitField } from '../limits/policy.js'
import { statusFileName, writeLimitStatus } from '../limits/status-file.js'
import { SlidingWindow, WindowMap, overflowKey } from '../limits/window.js'

// The protection layer of v0.12.0 (docs/rate-limiting.md), on a test clock.
// Test names carry the acceptance ids of the handover (D44-D52).

function engine(env = {}, options = {}) {
  let now = 1_000_000
  const clock = () => now
  const protection = createProtection({ env, clock, ...options })
  return {
    protection,
    advance: (ms) => {
      now += ms
    },
    now: () => now
  }
}
const ipOf = n => '198.51.' + ((n >> 8) & 255) + '.' + (n & 255)

test('D44 sliding window: no burst at a window boundary, exact Retry-After', () => {
  const w = new SlidingWindow()
  for (let i = 0; i < 5; i++) w.add(999, 1)
  assert.equal(w.count(1000, 1000), 5)
  // A fixed window would reset at 1000; the sliding window holds until the
  // first of the five events leaves the span.
  assert.equal(w.wait(1001, 1000, 5, 1), 998)
  assert.equal(w.wait(1999, 1000, 5, 1), 0)
  assert.equal(w.wait(1000, 1000, 4, 5), Infinity)
  w.refund(999, 2)
  assert.equal(w.count(1000, 1000), 3)
  w.prune(5000, 1000)
  assert.equal(w.size, 0)
})

test('D44 window map: bounded, active keys never evicted, overflow shares limits', () => {
  const map = new WindowMap(3, 60_000)
  for (const k of ['a', 'b', 'c']) {
    const { window } = map.get(k, 0)
    window.add(0, 1)
    map.touch(k)
  }
  const flood = map.get('d', 10)
  assert.equal(flood.key, overflowKey)
  assert.equal(map.size, 3)
  assert.equal(map.get('a', 10).window.count(10, 60_000), 1)
  // Expired keys are swept and their slots reused.
  const fresh = map.get('e', 70_000)
  assert.equal(fresh.key, 'e')
  assert.ok(map.size <= 3)
})

test('D45 gates: bounded FIFO queue, timeout, abort, release exactly once', async () => {
  const pending = []
  const timers = {
    setTimeout(fn) {
      pending.push(fn)
      return pending.length
    },
    clearTimeout() {}
  }
  const gate = createGate('g', { limit: () => 1, queue: () => 2, waitMs: () => 1000, timers })
  const first = gate.tryAcquire()
  assert.ok(first)
  assert.equal(gate.tryAcquire(), null)
  const order = []
  const queued = name => gate.acquire().then((release) => {
    order.push(name)
    return release
  })
  const a = queued('a')
  const b = queued('b')
  await assert.rejects(gate.acquire(), e => e instanceof LimitError && e.outcome === QUEUE_FULL)
  first()
  first()
  const releaseA = await a
  assert.equal(gate.active, 1)
  releaseA()
  const releaseB = await b
  assert.deepEqual(order, ['a', 'b'])
  // Deadline: the queued caller gets QUEUE_FULL (503), never a permit.
  const c = gate.acquire()
  pending.at(-1)()
  await assert.rejects(c, e => e.outcome === QUEUE_FULL && e.answer.status === 503)
  const controller = new AbortController()
  const d = gate.acquire({ signal: controller.signal })
  controller.abort()
  await assert.rejects(d, e => e.outcome === CANCELLED)
  releaseB()
  assert.equal(gate.active, 0)
  assert.equal(gate.queued, 0)
  const none = createGate('n', { limit: () => 1 })
  const held = none.tryAcquire()
  await assert.rejects(none.acquire(), e => e.outcome === CONCURRENCY_LIMITED && e.answer.status === 429)
  held()
})

test('D45 keyed gate: per key limit and a full map refuses new keys', () => {
  const gate = createKeyedGate('k', { limit: () => 1, capacity: 2 })
  const a = gate.tryAcquire('a')
  assert.equal(gate.tryAcquire('a'), null)
  const b = gate.tryAcquire('b')
  assert.equal(gate.tryAcquire('c'), null, 'no new key while the map is full')
  a()
  a()
  assert.equal(gate.held('a'), 0)
  assert.ok(gate.tryAcquire('c'))
  b()
})

test('D46 identities: IPv6 by prefix, forged sessions are not sessions', () => {
  assert.equal(clientKey('203.0.113.7'), '203.0.113.7')
  assert.equal(clientKey('2001:db8:1:2:aaaa::1'), clientKey('2001:db8:1:2:ffff:1:2:3'))
  assert.notEqual(clientKey('2001:db8:1:2::1'), clientKey('2001:db8:1:3::1'))
  assert.equal(clientKey('2001:db8:1:2::1', 128), '2001:db8:1:2:0:0:0:1/128')
  for (const bad of ['', 'x', '999.1.1.1', null, 'a'.repeat(60)]) assert.equal(clientKey(bad), 'unknown')
  const keys = createSessionKeys()
  const value = keys.issue()
  assert.match(value, /^[a-f0-9]{64}$/)
  assert.equal(keys.valid(value), true)
  assert.equal(keys.valid(value.slice(0, 32) + '0'.repeat(32)), false)
  assert.equal(keys.valid(value.toUpperCase()), false)
  assert.equal(createSessionKeys().valid(value), false, 'another process key')
})

test('D47 validation: whole numbers within range only; contradictions refused', () => {
  for (const value of ['1e3', '-1', ' 5', '5.0', '', '0x10', 'NaN', 'Infinity', '1234567']) {
    assert.throws(() => validateLimitField('RL_IP_ISSUE_PER_MINUTE', value), e => e.code === 'rate-limit-invalid')
  }
  assert.throws(() => validateLimitField('RL_IP_ISSUE_PER_MINUTE', '121'), /out of range/)
  assert.throws(() => validateLimitField('RL_GLOBAL_ISSUE_PER_MINUTE', '0'), /out of range/, 'a global limit cannot be turned off')
  assert.throws(() => validateLimitField('RATE_LIMIT_ENABLED', 'yes'))
  validateLimitField('RL_IP_ISSUE_PER_MINUTE', '0')
  for (const [small, large] of limitPairs) {
    const max = limitFields[small].range[1]
    const env = { [small]: String(max), [large]: String(Math.max(limitFields[large].range[0], 1)) }
    if (Number(env[small]) > Number(env[large])) assert.throws(() => limitPolicy(env), e => e.field === small)
  }
  for (const key of Object.keys(limitDefaults)) validateLimitField(key, limitDefaults[key])
  assert.ok(Object.isFrozen(limitPolicy({})))
})

test('D48 anti-downgrade: turning the policy off keeps every mandatory ceiling', async () => {
  const p = limitPolicy({ RATE_LIMIT_ENABLED: '0' })
  assert.equal(p.ip.issue.minute, 0)
  assert.equal(p.global.issue.second, limitFields.RL_GLOBAL_ISSUE_PER_SECOND.range[1])
  assert.equal(p.concurrency.generation, limitFields.RL_GENERATION_CONCURRENCY.range[1])
  assert.ok(limitWarnings({ RATE_LIMIT_ENABLED: '0' }).some(w => w.code === 'policy-disabled'))
  const { protection } = engine({ RATE_LIMIT_ENABLED: '0' })
  let admitted = 0
  let refused
  for (let i = 0; i < 150; i++) {
    const r = await protection.issue({ ip: ipOf(i) })
    if (r.ok) {
      admitted++
      r.release()
    } else refused ??= r
  }
  assert.equal(admitted, 100, 'the absolute ceiling of 100 a second still applies')
  assert.equal(refused.reason, 'global')
  assert.equal(refused.status, 429)
})

test('D48 anti-downgrade: an invalid change leaves the active policy and counters', async () => {
  const { protection } = engine({ RL_IP_ISSUE_PER_SECOND: '1' })
  const first = await protection.issue({ ip: '203.0.113.1' })
  first.release()
  assert.throws(() => protection.configure({ RL_IP_ISSUE_PER_SECOND: '9', RL_IP_ISSUE_PER_MINUTE: '3' }))
  assert.equal(protection.policy().ip.issue.second, 1)
  const second = await protection.issue({ ip: '203.0.113.1' })
  assert.equal(second.ok, false)
  assert.equal(second.reason, 'ip')
})

test('D49 one thousand identities: global limits hold and state stays bounded', async () => {
  const { protection, advance } = engine()
  let admitted = 0
  const reasons = new Map()
  for (let i = 0; i < 1000; i++) {
    const r = await protection.issue({ ip: ipOf(i) })
    if (r.ok) {
      admitted++
      r.release()
    } else reasons.set(r.reason, (reasons.get(r.reason) || 0) + 1)
    if (i % 50 === 49) advance(1000)
  }
  // 20 seconds of traffic: at most 10 a second and 60 a minute globally.
  assert.equal(admitted, 60)
  assert.equal(reasons.get('global'), 940)
  const snap = protection.snapshot()
  assert.ok(snap.tracked.clients <= stateCeilings.trackedClients)
  assert.equal(snap.stats.rejected.global.lastMinute, 940)
  assert.equal(JSON.stringify(snap).includes('198.51.'), false, 'no address in the snapshot')
})

test('D49 a flood of new identities cannot reset an active client record', async () => {
  const { protection, advance } = engine({ RL_GLOBAL_ISSUE_PER_SECOND: '100', RL_GLOBAL_ISSUE_PER_MINUTE: '3000', RL_IP_ISSUE_PER_SECOND: '0', RL_IP_ISSUE_PER_MINUTE: '2' })
  for (let i = 0; i < 2; i++) (await protection.issue({ ip: '203.0.113.9' })).release()
  assert.equal((await protection.issue({ ip: '203.0.113.9' })).reason, 'ip')
  // As many fresh addresses as the global ceilings admit within the
  // minute (refused requests hold no tracked slot), then come back.
  for (let i = 0; i < 2900; i++) {
    if (i % 100 === 0) advance(1000)
    const r = await protection.issue({ ip: '10.' + ((i >> 16) & 255) + '.' + ((i >> 8) & 255) + '.' + (i & 255) })
    if (r.ok) r.release()
  }
  assert.ok(protection.snapshot().tracked.clients <= stateCeilings.trackedClients)
  const again = await protection.issue({ ip: '203.0.113.9' })
  assert.equal(again.ok, false)
  assert.equal(again.reason, 'ip')
})

test('D50 concurrent requests cannot oversubscribe a budget', async () => {
  const { protection } = engine({ RL_IP_ISSUE_PER_SECOND: '0', RL_IP_ISSUE_PER_MINUTE: '0', RL_GLOBAL_ISSUE_PER_SECOND: '5', RL_GLOBAL_ISSUE_PER_MINUTE: '5', RL_GENERATION_CONCURRENCY: '16', RL_QUEUE_LENGTH: '64' })
  const results = await Promise.all(Array.from({ length: 50 }, (_, i) => protection.issue({ ip: ipOf(i) })))
  assert.equal(results.filter(r => r.ok).length, 5)
  results.filter(r => r.ok).forEach(r => r.release())
})

test('D50 multi-part accounting: parent and provider budgets, refunds of unused parts', async () => {
  const { protection } = engine({ RL_RENDER_PER_SECOND: '3', RL_RENDER_PER_MINUTE: '3', RL_WEIGHT_TIANAI: '2' })
  const ticket = await protection.issue({ ip: '203.0.113.2', resources: ['native', 'tianai'] })
  assert.equal(ticket.ok, true)
  assert.equal(await ticket.render('native', async () => 'image'), 'image')
  ticket.release()
  // Tianai never ran: its weight of 2 went back to the parent budget.
  const u = protection.snapshot().utilization
  assert.equal(u.render.lastMinute, 1)
  assert.equal(u.resources.tianai.lastMinute, 0)
  const next = await protection.issue({ ip: '203.0.113.3', resources: ['tianai'] })
  assert.equal(next.ok, true)
  next.release()
  const over = await protection.issue({ ip: '203.0.113.4', resources: ['tianai', 'native'] })
  assert.equal(over.ok, false)
  assert.equal(over.reason, 'render-budget')
  assert.equal(over.outcome, RESOURCE_BUDGET_EXHAUSTED)
  // A generation that ran is never refunded, even when it failed.
  const failing = engine({ RL_NATIVE_PER_SECOND: '1', RL_NATIVE_PER_MINUTE: '1' })
  const t = await failing.protection.issue({ ip: '203.0.113.5', resources: ['native'] })
  await assert.rejects(t.render('native', async () => {
    throw new Error('render failed')
  }))
  t.release()
  const after = await failing.protection.issue({ ip: '203.0.113.6', resources: ['native'] })
  assert.equal(after.reason, 'provider')
})

test('D50 a fallback renderer chosen later is admitted against the same budgets', async () => {
  const { protection } = engine({ RL_SLIDER_PER_SECOND: '1', RL_SLIDER_PER_MINUTE: '1' })
  const a = await protection.issue({ ip: '203.0.113.7' })
  await a.render('slider', async () => 1)
  a.release()
  const b = await protection.issue({ ip: '203.0.113.8' })
  await assert.rejects(b.render('slider', async () => 1), e => e instanceof LimitError && e.reason === 'provider')
  b.release()
})

test('D51 verification budgets: per client, Tianai and each commercial provider', async () => {
  const { protection } = engine({ RL_TIANAI_VERIFY_PER_SECOND: '2', RL_TIANAI_VERIFY_PER_MINUTE: '2', RL_COMMERCIAL_VERIFY_PER_SECOND: '1', RL_COMMERCIAL_VERIFY_PER_MINUTE: '1' })
  for (let i = 0; i < 2; i++) (await protection.verify({ ip: ipOf(i), resource: 'tianai' })).release()
  const tianai = await protection.verify({ ip: ipOf(9), resource: 'tianai' })
  assert.equal(tianai.reason, 'provider')
  ;(await protection.verify({ ip: ipOf(10), resource: 'turnstile' })).release()
  assert.equal((await protection.verify({ ip: ipOf(11), resource: 'turnstile' })).reason, 'provider')
  const other = await protection.verify({ ip: ipOf(12), resource: 'hcaptcha' })
  assert.equal(other.ok, true, 'each commercial provider has its own budget')
  other.release()
  const local = engine()
  let last
  for (let i = 0; i < 7; i++) {
    last = await local.protection.verify({ ip: '203.0.113.20' })
    if (last.ok) last.release()
  }
  assert.equal(last.reason, 'ip')
  assert.equal(last.retryAfter, 1)
})

test('D51 sign-in: per client and global limits, account backoff after counted failures', async () => {
  const { protection, advance } = engine()
  const fail = (ip, counted = true, allowlisted = false) => {
    const a = protection.login({ ip, allowlisted })
    if (a.ok) a.finish({ failed: true, counted })
    return a
  }
  // Failures rejected at the CAPTCHA stage do not arm the account backoff.
  for (let i = 0; i < 8; i++) {
    fail(ipOf(i), false)
    advance(600)
  }
  assert.equal(protection.snapshot().account.backoff, 0)
  for (let i = 0; i < 5; i++) {
    assert.equal(fail(ipOf(i)).ok, true)
    advance(100)
  }
  const held = protection.login({ ip: ipOf(50) })
  assert.equal(held.ok, false)
  assert.equal(held.reason, 'account')
  // An allowlisted administrator is not held by the account backoff, but by
  // the per-client limit like anyone else.
  const admin = protection.login({ ip: '203.0.113.30', allowlisted: true })
  assert.equal(admin.ok, true)
  admin.finish({ succeeded: true })
  assert.equal(protection.login({ ip: ipOf(51) }).ok, true, 'a success clears the backoff')
  const burst = engine()
  burst.protection.login({ ip: '203.0.113.31' }).finish({})
  burst.protection.login({ ip: '203.0.113.31' }).finish({})
  const third = burst.protection.login({ ip: '203.0.113.31' })
  assert.equal(third.reason, 'ip')
  assert.equal(third.status, 429)
})

test('D51 second factor and email codes have their own budgets', () => {
  const { protection, advance } = engine({ RL_MFA_IP_PER_MINUTE: '2', RL_RECOVERY_GLOBAL_PER_MINUTE: '1', RL_EMAIL_IP_PER_HOUR: '1' })
  assert.equal(protection.mfa({ ip: '203.0.113.40' }).ok, true)
  assert.equal(protection.mfa({ ip: '203.0.113.40' }).ok, true)
  assert.equal(protection.mfa({ ip: '203.0.113.40' }).reason, 'ip')
  assert.equal(protection.mfa({ ip: '203.0.113.41', recovery: true }).ok, true)
  assert.equal(protection.mfa({ ip: '203.0.113.42', recovery: true }).reason, 'global')
  assert.equal(protection.email({ ip: '203.0.113.43' }).ok, true)
  const again = protection.email({ ip: '203.0.113.43' })
  assert.equal(again.reason, 'ip')
  assert.ok(again.retryAfter > 3000)
  advance(3_600_000)
  assert.equal(protection.email({ ip: '203.0.113.43' }).ok, true)
})

test('D52 the health budget is separate from user traffic and limits are not provider failures', async () => {
  const { protection } = engine({ RL_GLOBAL_ISSUE_PER_SECOND: '1', RL_GLOBAL_ISSUE_PER_MINUTE: '1' })
  ;(await protection.issue({ ip: '203.0.113.50' })).release()
  const refused = await protection.issue({ ip: '203.0.113.51' })
  assert.equal(refused.outcome, RATE_LIMITED)
  assert.equal(protection.pressure(), true, 'saturation makes probe failures inconclusive')
  const probe = protection.health()
  assert.equal(typeof probe, 'function')
  probe()
  const busy = engine({}, { loopDelay: () => 5000 })
  assert.equal(busy.protection.health(), null, 'no probe while the event loop is overloaded')
  const overloaded = await busy.protection.issue({ ip: '203.0.113.52', resources: ['native'] })
  assert.equal(overloaded.status, 503)
  assert.equal(overloaded.error, 'server-busy')
})

test('D52 HTTP answers: 429 for limits, 503 for capacity, Retry-After in whole seconds', () => {
  assert.deepEqual(httpAnswer(RATE_LIMITED, 1), { status: 429, error: 'rate-limited', retryAfter: 1 })
  assert.deepEqual(httpAnswer(RATE_LIMITED, 52_001), { status: 429, error: 'rate-limited', retryAfter: 53 })
  assert.equal(httpAnswer(QUEUE_FULL, 2000).status, 503)
  assert.equal(httpAnswer(RATE_LIMITED, Infinity).retryAfter, 60)
  assert.equal(httpAnswer(RATE_LIMITED, 1e9).retryAfter, 3600)
})

test('D52 audit events are rate limited and never decide admission', async () => {
  const events = []
  const { protection, advance } = engine({ RL_GLOBAL_ISSUE_PER_SECOND: '1', RL_GLOBAL_ISSUE_PER_MINUTE: '1' }, {
    audit: (e) => {
      events.push(e)
      throw new Error('audit down')
    }
  })
  ;(await protection.issue({ ip: '203.0.113.60' })).release()
  for (let i = 0; i < 20; i++) await protection.issue({ ip: ipOf(i) })
  assert.deepEqual(events, ['rate-limit-engaged'])
  advance(5 * 60_000)
  await protection.issue({ ip: '203.0.113.61' })
  assert.ok(events.length <= 2)
})

test('the status file is owner-only and holds no address', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'limits-status-'))
  try {
    const { protection } = engine()
    ;(await protection.issue({ ip: '203.0.113.70' })).release()
    assert.equal(writeLimitStatus(dir, protection.snapshot(), Date.UTC(2026, 11, 23)), true)
    const file = openSync(join(dir, statusFileName), 'r')
    assert.equal(fstatSync(file).mode & 0o777, 0o600)
    const text = readFileSync(file, 'utf8')
    closeSync(file)
    const data = JSON.parse(text)
    assert.equal(data.version, 1)
    assert.equal(data.writtenAt, '2026-12-23T00:00:00.000Z')
    assert.equal(data.scope, 'process')
    assert.equal(text.includes('203.0.113'), false)
    assert.equal(writeLimitStatus(join(dir, 'missing'), {}), false, 'best effort')
    // A target that cannot be replaced leaves no temporary file behind.
    const blocked = mkdtempSync(join(tmpdir(), 'limits-status-blocked-'))
    mkdirSync(join(blocked, statusFileName))
    writeFileSync(join(blocked, statusFileName, 'keep'), '')
    try {
      assert.equal(writeLimitStatus(blocked, {}), false)
      assert.deepEqual(readdirSync(blocked), [statusFileName])
    } finally { rmSync(blocked, { recursive: true, force: true }) }
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
