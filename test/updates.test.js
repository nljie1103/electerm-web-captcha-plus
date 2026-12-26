import test from 'node:test'
import { jobErrorCodes, jobErrorText } from '../settings/job-errors.js'
import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync, symlinkSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { stableRelease, newerVersion, createReleaseChecker } from '../settings/updates.js'
import { createUpdateQueue } from '../settings/update-queue.js'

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
