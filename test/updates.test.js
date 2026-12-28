import test from 'node:test'
import { jobErrorCodes, jobErrorText } from '../settings/job-errors.js'
import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync, symlinkSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { stableRelease, newerVersion, createReleaseChecker } from '../settings/updates.js'
import { createUpdateQueue } from '../settings/update-queue.js'
import { repairState, repairToAnnounce } from '../settings/host-job.js'

test('only stable canonical release tags can be offered; never downgrade', () => {
  assert.equal(stableRelease({ tag_name: 'v1.2.3', draft: false, prerelease: true }), null)
  assert.equal(stableRelease({ tag_name: 'v1.2.3', draft: true, prerelease: false }), null)
  assert.equal(stableRelease({ tag_name: 'v1.2.3-rc1', draft: false, prerelease: false }), null)
  assert.equal(stableRelease({ tag_name: 'v1.2.3', draft: false, prerelease: false, html_url: 'https://bad.invalid/' }).url, 'https://github.com/nljie1103/electerm-web-captcha-plus/releases/tag/v1.2.3')
  assert.equal(newerVersion('0.10.0', '0.9.99'), true)
  assert.equal(newerVersion('0.9.9', '0.10.0'), false)
  assert.equal(newerVersion('0.9.9', '0.9.9'), false)
})
test('release check caches a fixed repository response and handles no stable release', async () => {
  let calls = 0
  let clock = 1000
  const check = createReleaseChecker({now: () => clock, ttl: 100, fetchRelease: async (url, opts) => {
    calls++
    assert.equal(url, 'https://api.github.com/repos/nljie1103/electerm-web-captcha-plus/releases/latest')
    assert.equal(opts.redirect, 'error')
    return calls === 1 ? new Response(JSON.stringify({ tag_name: 'v99.0.0', draft: false, prerelease: false })) : new Response(null, { status: 404 })
  }})
  const first = await check()
  assert.equal(first.updateAvailable, true)
  assert.equal((await check()).latest.tag, 'v99.0.0')
  assert.equal(calls, 1)
  clock += 101
  assert.equal((await check()).latest, null)
  assert.equal(calls, 2)
})
test('update queue requires private fresh worker status and a single fixed tag', (t) => {
  const settings = mkdtempSync(join(tmpdir(), 'captcha-update-'))
  t.after(() => rmSync(settings, { recursive: true, force: true }))
  const q = createUpdateQueue(settings, { now: () => 10000 })
  assert.equal(q.status().available, false)
  assert.throws(() => q.enqueue('v1.0.0'))
  const dir = join(settings, 'online-update')
  mkdirSync(dir, { mode: 0o700 })
  const status = join(dir, 'status.json')
  writeFileSync(status, JSON.stringify({ state: 'idle', updatedAt: 10000 }), { mode: 0o600 })
  assert.equal(q.status().available, true)
  assert.throws(() => q.enqueue('v1.0.0; other'))
  const job = q.enqueue('v1.0.0')
  assert.deepEqual(JSON.parse(readFileSync(join(dir, 'request.json'), 'utf8')), { id: job.id, tag: 'v1.0.0' })
  assert.equal(q.status().state, 'queued')
  assert.throws(() => q.enqueue('v1.0.1'))
  rmSync(status)
  symlinkSync(join(dir, 'request.json'), status)
  assert.equal(q.status().available, false)
})

test('a finished repair: when it ended, and whether its proof is known to hold', (t) => {
  const settings = mkdtempSync(join(tmpdir(), 'captcha-proof-'))
  t.after(() => rmSync(settings, { recursive: true, force: true }))
  const dir = join(settings, 'online-update')
  mkdirSync(dir, { mode: 0o700 })
  let clock = 10000
  const q = createUpdateQueue(settings, { now: () => clock })
  const read = (extra) => {
    writeFileSync(join(dir, 'status.json'), JSON.stringify({ state: 'succeeded', operation: 'repair-ip', updatedAt: 10000, ...extra }), { mode: 0o600 })
    return q.status()
  }
  const proof = { at: 5, domains: [['a.example', 'holds'], ['b.example', 'lost'], ['bad name', 'holds'], ['c.example', 'maybe'], 'x'] }
  assert.deepEqual(read({ finishedAt: 9000, proof }).proof, { at: 5000, checked: null, domains: [{ domain: 'a.example', answer: 'holds' }, { domain: 'b.example', answer: 'lost' }], refused: undefined })
  assert.equal(q.status().finishedAt, 9000)
  // When it was looked at, and what the last repair left out; sixteen names of any length.
  const names = Array.from({ length: 16 }, (_, i) => i + '.' + Array(4).fill('x'.repeat(58)).join('.') + '.example')
  const full = read({ proof: { at: 5, checked: 9, domains: names.map(name => [name, 'unknown']), refused: [['left.example', 'nginx-route-unsupported'], ['left.example', 'other']] } }).proof
  assert.equal(full.checked, 9000)
  assert.deepEqual(full.domains.map(item => item.domain), names)
  assert.deepEqual(full.refused, [{ domain: 'left.example', code: 'nginx-route-unsupported' }])
  assert.equal(read({ proof: null }).proof, null)
  // An agent of an earlier release, or one with an unusable answer.
  assert.equal(read({}).proof, undefined)
  assert.equal(read({}).finishedAt, null)
  for (const bad of ['yes', { at: 'now', domains: [] }, { at: 1, domains: 'a.example' }]) assert.equal(read({ finishedAt: 'soon', proof: bad }).proof, undefined)
  // The task service was removed: what it wrote last is not proof of today.
  clock += 60000
  assert.equal(read({ proof: null }).proof, undefined)
  assert.deepEqual(read({ proof }).proof.domains.map(item => item.answer), ['unknown', 'unknown'])
})

test('which repair the console announces', () => {
  const now = 1e12
  const done = { state: 'succeeded', operation: 'repair-ip', finishedAt: now - 1000 }
  assert.equal(repairToAnnounce(done, 0, now), 'succeeded')
  assert.equal(repairToAnnounce({ ...done, state: 'failed' }, 0, now), 'failed')
  assert.equal(repairToAnnounce(done, now - 1000, now), null, 'closed before')
  assert.equal(repairToAnnounce(done, now - 2000, now), 'succeeded', 'a later one')
  assert.equal(repairToAnnounce(done, 0, now + 25 * 3600 * 1000), null, 'long ago')
  assert.equal(repairToAnnounce({ ...done, finishedAt: null }, 0, now), null, 'an agent of an earlier release')
  assert.equal(repairToAnnounce({ ...done, operation: 'update' }, 0, now), null)
  assert.equal(repairToAnnounce({ ...done, state: 'running' }, now, now), 'running')
  assert.equal(repairToAnnounce(null, 0, now), null)
  // Repaired in the terminal after the console's repair failed: over, unless
  // that no longer holds or nobody knows.
  const later = (...answers) => ({ ...done, state: 'failed', proof: { at: now, domains: answers.map((answer, i) => ({ domain: i + '.example', answer })) } })
  assert.equal(repairToAnnounce(later('holds'), 0, now), null)
  assert.equal(repairToAnnounce(later('holds', 'lost'), 0, now), 'failed')
  assert.equal(repairToAnnounce(later('unknown'), 0, now), 'failed')
})

test('how a repair ended and what holds now are two things, for every domain', () => {
  const at = 1e12
  const done = { available: true, state: 'succeeded', operation: 'repair-ip', finishedAt: at }
  const proof = (answers, more) => ({ at, domains: answers.map((answer, i) => ({ domain: i + '.example', answer })), ...more })
  const left = [{ domain: 'left.example', code: 'nginx-route-unsupported' }]
  // The outcome stays what it was, whatever is found today.
  for (const [answers, now] of [
    [['holds', 'holds'], 'verified'],
    [['holds', 'unknown'], 'unconfirmed'],
    [['unknown', 'unknown'], 'unconfirmed'],
    [['holds', 'lost'], 'lost'],
    [['lost', 'unknown'], 'lost'],
    [['lost', 'lost'], 'lost']
  ]) {
    for (const [notRepaired, then] of [[[], 'completed'], [left, 'partial']]) {
      const found = repairState({ ...done, notRepaired, proof: proof(answers) })
      assert.deepEqual([found.then, found.now], [then, now], answers.join('+'))
      // No domain is dropped, whatever the others are.
      assert.deepEqual(found.domains.map(item => item.state), [...answers, ...notRepaired.map(() => 'left')])
    }
  }
  // Sixteen, the most a repair can have.
  assert.equal(repairState({ ...done, proof: proof(Array(16).fill('unknown')) }).domains.length, 16)
  // A host service that says nothing, or no longer runs, confirms nothing.
  assert.equal(repairState(done).now, 'unconfirmed')
  assert.deepEqual([repairState({ ...done, available: false, proof: proof(['unknown']) })].map(({ now, silent }) => [now, silent]), [['unconfirmed', true]])
  assert.deepEqual(repairState({ ...done, notRepaired: left }).domains, [{ domain: 'left.example', state: 'left', code: 'nginx-route-unsupported' }])
  // Repaired later in the terminal: the site that was left out then is covered now.
  const covered = { ...done, notRepaired: [{ domain: '1.example', code: 'nginx-route-unsupported' }] }
  assert.deepEqual(repairState({ ...covered, proof: proof(['holds', 'holds'], { refused: [] }) }), { then: 'partial', now: 'verified', domains: [{ domain: '0.example', state: 'holds' }, { domain: '1.example', state: 'holds' }], silent: false })
  // The original configuration was restored since.
  assert.deepEqual([repairState({ ...done, proof: null })].map(({ then, now }) => [then, now]), [['completed', 'undone']])
  // A failure: undone, not completely undone, or made good later.
  const failed = { ...done, state: 'failed', errorCode: 'proof-connect-failed' }
  assert.deepEqual([repairState({ ...failed, proof: null })].map(({ then, now }) => [then, now]), [['failed', null]])
  assert.equal(repairState({ ...failed, errorCode: 'rollback-incomplete', proof: null }).then, 'stuck')
  assert.deepEqual([repairState({ ...failed, proof: proof(['holds'], { at: at + 1 }) })].map(({ then, now }) => [then, now]), [['resolved', 'verified']])
  assert.deepEqual([repairState({ ...failed, proof: proof(['unknown'], { at: at + 1 }) })].map(({ then, now }) => [then, now]), [['resolved', 'unconfirmed']])
  // An earlier repair is still in force after a later one failed.
  assert.deepEqual([repairState({ ...failed, proof: proof(['holds'], { at: at - 1 }) })].map(({ then, now }) => [then, now]), [['failed', 'verified']])
})

test('repair queue shares exclusive update slot and accepts no arbitrary payload', (t) => {
  const settings = mkdtempSync(join(tmpdir(), 'captcha-proxy-update-'))
  t.after(() => rmSync(settings, { recursive: true, force: true }))
  const dir = join(settings, 'online-update')
  mkdirSync(dir, { mode: 0o700 })
  const status = join(dir, 'status.json')
  const q = createUpdateQueue(settings, { now: () => 10000 })
  writeFileSync(status, JSON.stringify({ state: 'idle', updatedAt: 10000 }), { mode: 0o600 })
  assert.throws(() => q.enqueueRepair())
  writeFileSync(status, JSON.stringify({ state: 'idle', updatedAt: 10000, repairDomain: 'fixture.example' }))
  assert.equal(q.status().repairDomain, 'fixture.example')
  assert.equal(q.status().notice, null)
  for (const [notice, expected] of [['repair-recovered', 'repair-recovered'], ['helper-upgrade-required', 'helper-upgrade-required'], ['<script>', null], [42, null]]) {
    writeFileSync(status, JSON.stringify({ state: 'idle', updatedAt: 10000, repairDomain: 'fixture.example', notice }))
    assert.equal(q.status().notice, expected)
  }
  assert.deepEqual(q.status().repairDomains, ['fixture.example'])
  writeFileSync(status, JSON.stringify({ state: 'failed', updatedAt: 10000, repairDomain: 'fixture.example', repairDomains: ['fixture.example', 'www.fixture.example', '<b>', 7], helper: 'outdated', failedDomain: 'www.fixture.example', errorCode: 'proof-tls-failed' }))
  assert.deepEqual([q.status().repairDomains, q.status().helper, q.status().failedDomain, q.status().errorCode], [['fixture.example', 'www.fixture.example'], 'outdated', 'www.fixture.example', 'proof-tls-failed'])
  writeFileSync(status, JSON.stringify({ state: 'idle', updatedAt: 10000, repairDomain: 'fixture.example', helper: 'other', failedDomain: '../x' }))
  assert.deepEqual([q.status().helper, q.status().failedDomain], [null, null])
  // A finished repair names what it left alone; nothing unknown gets through.
  writeFileSync(status, JSON.stringify({ state: 'succeeded', operation: 'repair-ip', updatedAt: 10000, repairDomain: 'fixture.example', notRepaired: [['www.fixture.example', 'nginx-route-unsupported'], ['<b>', 'nginx-route-missing'], ['fixture.example', 'other'], 7] }))
  assert.deepEqual(q.status().notRepaired, [{ domain: 'www.fixture.example', code: 'nginx-route-unsupported' }])
  const job = q.enqueueRepair()
  assert.deepEqual(JSON.parse(readFileSync(join(dir, 'request.json'), 'utf8')), { id: job.id, action: 'repair-ip' })
  assert.equal(q.status().operation, 'repair-ip')
  assert.equal(q.status().state, 'queued')
  assert.throws(() => q.enqueue('v1.0.0'))
  assert.throws(() => q.enqueueRepair())
})

test('job error codes pass through only when known and are translated', (t) => {
  const settings = mkdtempSync(join(tmpdir(), 'captcha-job-errors-'))
  t.after(() => rmSync(settings, { recursive: true, force: true }))
  const dir = join(settings, 'online-update')
  mkdirSync(dir, { mode: 0o700 })
  const status = join(dir, 'status.json')
  const q = createUpdateQueue(settings, { now: () => 10000 })
  writeFileSync(status, JSON.stringify({ state: 'failed', updatedAt: 10000, error: 'failed-install', errorCode: 'health-check-failed' }), { mode: 0o600 })
  assert.equal(q.status().errorCode, 'health-check-failed')
  writeFileSync(status, JSON.stringify({ state: 'failed', updatedAt: 10000, errorCode: '/etc/shadow' }))
  assert.equal(q.status().errorCode, null)
  for (const code of jobErrorCodes) {
    assert.ok(jobErrorText(code, 'en'), code)
    assert.ok(jobErrorText(code, 'zh'), code)
  }
  assert.equal(jobErrorText('toString', 'en'), '')
})

test('online update and the console repair are offered only as each is authorized', (t) => {
  const settings = mkdtempSync(join(tmpdir(), 'captcha-permissions-'))
  t.after(() => rmSync(settings, { recursive: true, force: true }))
  const dir = join(settings, 'online-update')
  mkdirSync(dir, { mode: 0o700 })
  const report = (capabilities, repairDomain) => writeFileSync(join(dir, 'status.json'), JSON.stringify({ state: 'idle', updatedAt: 10000, capabilities, repairDomain }), { mode: 0o600 })
  for (const deployment of ['source', 'docker']) {
    for (const update of [true, false]) {
      for (const repair of [true, false]) {
        const q = createUpdateQueue(settings, { now: () => 10000 })
        writeFileSync(join(dir, 'status.json'), JSON.stringify({ state: 'idle', updatedAt: 10000, deployment, capabilities: { update, repair: repair ? 'usable' : 'none' }, repairDomain: repair ? 'fixture.example' : null }), { mode: 0o600 })
        assert.deepEqual([q.status().capabilities.update, q.status().capabilities.repair], [update, repair ? 'usable' : 'none'])
        for (const [allowed, submit] of [[update, () => q.enqueue('v1.0.0')], [repair, () => q.enqueueRepair()]]) {
          if (allowed) {
            assert.equal(submit().state, 'queued')
            rmSync(join(dir, 'request.json'))
          } else assert.throws(submit)
        }
      }
    }
  }
  // A worker from before v0.14.2 reports no permissions: installed for updates.
  report(undefined, null)
  const old = createUpdateQueue(settings, { now: () => 10000 })
  assert.equal(old.status().capabilities, null)
  assert.equal(old.enqueue('v1.0.0').state, 'queued')
})
