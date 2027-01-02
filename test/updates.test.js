import test from 'node:test'
import { jobErrorCodes, jobErrorText } from '../settings/job-errors.js'
import assert from 'node:assert/strict'
import { mkdtempSync, mkdirSync, writeFileSync, readFileSync, rmSync, symlinkSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { stableRelease, newerVersion, createReleaseChecker } from '../settings/updates.js'
import { createUpdateQueue } from '../settings/update-queue.js'
import { repairState, repairToAnnounce } from '../settings/host-job.js'
import { repairOutcome } from '../settings/repair-outcome.js'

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
  // An agent of an earlier release: one date for everything, no reasons.
  const each = (domain, answer, why = null) => ({ domain, answer, why })
  assert.deepEqual(read({ finishedAt: 9000, proof }).proof, { state: 'in-force', at: 5000, checked: null, full: undefined, domains: [each('a.example', 'holds'), each('b.example', 'lost')], refused: undefined, listed: false, untouched: false })
  assert.equal(q.status().finishedAt, 9000)
  // When it was looked at, and what the last repair left out; sixteen names of any length.
  const names = Array.from({ length: 16 }, (_, i) => i + '.' + Array(4).fill('x'.repeat(58)).join('.') + '.example')
  const full = read({ proof: { at: 5, checked: 9, domains: names.map(name => [name, 'unknown']), refused: [['left.example', 'nginx-route-unsupported'], ['left.example', 'other']] } }).proof
  assert.equal(full.checked, 9000)
  assert.deepEqual(full.domains.map(item => item.domain), names)
  assert.deepEqual(full.refused, [{ domain: 'left.example', code: 'nginx-route-unsupported' }])
  // Null was said of a restore, of another trust and of a check without any
  // answer alike: it claims none of them.
  assert.deepEqual([read({ proof: null }).proof].map(({ state, domains }) => [state, domains]), [['unrecorded', []]])
  // This release: what the rest stands for, a reason for a missing answer, and
  // the last complete verification with the domains it was true for.
  const now = { state: 'in-force', at: 5, checked: 9, full: { at: 4, domains: ['a.example', 'bad name'] }, domains: [['a.example', 'holds'], ['b.example', 'unknown', 'http-502'], ['c.example', 'unknown', '<b>'], ['d.example', 'unchecked'], ['e.example', 'gone']], refused: [], listed: true, untouched: true }
  assert.deepEqual(read({ proof: now }).proof, { state: 'in-force', at: 5000, checked: 9000, full: { at: 4000, domains: ['a.example'] }, domains: [each('a.example', 'holds'), each('b.example', 'unknown', 'http-502'), each('c.example', 'unknown'), each('d.example', 'unchecked'), each('e.example', 'gone')], refused: [], listed: true, untouched: true })
  // Exactly the statuses that prove nothing, as the host writes them.
  const why = (reason, answer = 'unknown') => read({ proof: { ...now, domains: [['b.example', answer, reason]] } }).proof.domains[0].why
  for (const code of [429, ...Array.from({ length: 100 }, (_, i) => 500 + i)]) assert.equal(why('http-' + code), 'http-' + code)
  for (const bad of ['http-200', 'http-404', 'http-428', 'http-430', 'http-499', 'http-600', 'http-5000', 'http-50', 'http-5٠٠', 'http-500 ', 'http-500\n', ' http-500', 'HTTP-500', 'http-500<b>', 'https-500', 'http-', 500, ['http-500'], { toString: () => 'http-500' }, true, 'proof-other', 'proof-not-distinct']) assert.equal(why(bad), null, String(bad))
  // Two visitors that were not told apart: an answer, not a missing one.
  assert.equal(why('proof-not-distinct', 'lost'), 'proof-not-distinct')
  for (const [reason, answer] of [['http-500', 'lost'], ['http-500', 'holds'], ['proof-not-distinct', 'holds'], ['proxy-proof-failed', 'lost']]) assert.equal(why(reason, answer), null)
  assert.equal(read({ proof: { ...now, full: null } }).proof.full, null)
  for (const state of ['restored', 'off', 'changed', 'unrecorded']) assert.equal(read({ proof: { ...now, state, at: null, domains: [] } }).proof.state, state)
  assert.equal(read({ proof: { ...now, state: 'fine' } }).proof, undefined)
  // An agent of an earlier release, or one with an unusable answer.
  assert.equal(read({}).proof, undefined)
  assert.equal(read({}).finishedAt, null)
  for (const bad of ['yes', { at: 'now', domains: [] }, { at: 1, domains: 'a.example' }]) assert.equal(read({ finishedAt: 'soon', proof: bad }).proof, undefined)
  // The task service was removed: what it wrote last is not proof of today.
  clock += 60000
  assert.equal(read({ proof: null }).proof, undefined)
  assert.equal(read({ proof: { ...now, state: 'restored', domains: [] } }).proof, undefined)
  assert.deepEqual(read({ proof }).proof.domains.map(item => item.answer), ['unknown', 'unknown'])
  const old = read({ proof: now }).proof
  assert.deepEqual([old.checked, old.listed, [...new Set(old.domains.map(item => item.answer + item.why))]], [null, false, ['unknownnull']])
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
    [['holds', 'unchecked'], 'unconfirmed'],
    [['holds', 'gone'], 'unconfirmed'],
    [['unknown', 'unknown'], 'unconfirmed'],
    [['holds', 'lost'], 'lost'],
    [['lost', 'unknown'], 'lost'],
    [['lost', 'lost'], 'lost']
  ]) {
    for (const [notRepaired, then] of [[[], 'completed'], [left, 'partial']]) {
      const found = repairState({ ...done, notRepaired, proof: proof(answers) })
      // A site that was left out is never part of an all-clear.
      assert.deepEqual([found.then, found.now], [then, now === 'verified' && notRepaired.length ? 'partial' : now], answers.join('+'))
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
  assert.deepEqual(repairState({ ...covered, proof: proof(['holds', 'holds'], { refused: [] }) }), { then: 'partial', now: 'verified', domains: [{ domain: '0.example', state: 'holds' }, { domain: '1.example', state: 'holds' }], silent: false, untouched: false })
  // Nothing in force any more, or nothing known: four different things.
  for (const state of ['restored', 'off', 'changed', 'unrecorded']) {
    const none = { state, at: null, full: null, domains: [], refused: [] }
    assert.deepEqual([repairState({ ...done, proof: none })].map(({ then, now }) => [then, now]), [['completed', state]])
    assert.deepEqual([repairState({ ...done, state: 'failed', errorCode: 'proof-timeout', proof: none })].map(({ then, now }) => [then, now]), [['failed', null]])
  }
  // A failure: undone, not completely undone, or made good later.
  const failed = { ...done, state: 'failed', errorCode: 'proof-connect-failed' }
  assert.deepEqual([repairState({ ...failed, proof: proof([]) })].map(({ then, now }) => [then, now]), [['failed', null]])
  for (const errorCode of ['rollback-incomplete', 'repair-pending', 'site-edited']) assert.equal(repairState({ ...failed, errorCode, proof: proof([]) }).then, 'stuck', errorCode)
  // Or nothing had been changed yet, so that nothing was undone.
  const early = { ...failed, errorCode: 'helper-check-failed' }
  assert.deepEqual(['checking', 'backup', 'install', null].map(phase => repairState({ ...early, phase, proof: proof([]) }).untouched), [true, true, false, false])
  assert.equal(repairState({ ...early, phase: 'install', proof: proof([], { untouched: true }) }).untouched, true)
  assert.equal(repairState({ ...done, phase: 'checking', proof: proof(['holds'], { untouched: true }) }).untouched, false, 'it did not fail')
  assert.deepEqual([repairState({ ...failed, proof: proof(['holds'], { at: at + 1 }) })].map(({ then, now }) => [then, now]), [['resolved', 'verified']])
  assert.deepEqual([repairState({ ...failed, proof: proof(['unknown'], { at: at + 1 }) })].map(({ then, now }) => [then, now]), [['resolved', 'unconfirmed']])
  // Some of them proved since is not all of them.
  assert.equal(repairState({ ...failed, proof: proof(['holds', 'unknown'], { at: at + 1, full: { at: at - 9, domains: ['0.example'] } }) }).then, 'failed')
  assert.equal(repairState({ ...failed, proof: proof(['holds', 'holds'], { at: at + 1, full: { at: at + 1, domains: ['0.example', '1.example'] } }) }).then, 'resolved')
  // An earlier repair is still in force after a later one failed.
  assert.deepEqual([repairState({ ...failed, proof: proof(['holds'], { at: at - 1 }) })].map(({ then, now }) => [then, now]), [['failed', 'verified']])
})

test('the repair result in Chinese: no all-clear while a domain is missing, silent, lost or left out', () => {
  const at = Date.UTC(2026, 11, 30, 8, 0)
  const said = (proof, more) => {
    const agent = { available: true, state: 'succeeded', operation: 'repair-ip', finishedAt: at, notRepaired: [], proof: proof && { state: 'in-force', at, checked: at + 3600e3, full: { at, domains: ['a.example'] }, refused: [], listed: true, ...proof }, ...more }
    const { type, title, now, lines } = repairOutcome(agent, (en, zh) => zh, 'zh')
    return { type, title, now: now?.text, state: now?.state, text: lines.join('\n') }
  }
  const a = { domain: 'a.example', answer: 'holds' }
  const b = (answer, why) => ({ domain: 'b.example', answer, why })
  const whole = said({ domains: [a] })
  assert.deepEqual([whole.type, whole.state], ['success', 'verified'])
  assert.match(whole.now, /^当前：全部域名已验证（检查时间：/)
  assert.match(whole.text, /\n上次完整验证：[^，]+$/)
  // Nginx could not be read: only what was checked is meant.
  assert.match(said({ domains: [a], listed: false }).now, /已检查的域名全部已验证/)
  // The four times and facts are told apart: the repair, the last complete
  // verification with its scope, the check now, and each domain.
  const silent = said({ domains: [a, b('unknown', 'proof-timeout')] })
  assert.deepEqual([silent.type, silent.state], ['warning', 'unconfirmed'])
  assert.match(silent.title, /^代理修复完成（/)
  assert.match(silent.now, /^当前：1 个已验证，1 个无法确认（检查时间：/)
  assert.match(silent.text, /^a\.example：已在宿主上经 HTTPS 验证\nb\.example：当前无法确认，它没有在规定时间内应答\n没有应答本身不代表需要重新修复/)
  assert.match(silent.text, /上次完整验证：.+，当时只包括 a\.example$/)
  for (const [answer, why, words, count] of [
    ['unknown', 'proof-connect-failed', '在宿主上无法通过 HTTPS 连接到它', '1 个无法确认'],
    ['unknown', 'proof-tls-failed', '无法与它建立 TLS 连接', '1 个无法确认'],
    ...[429, 500, 501, 502, 503, 504, 505, 599].map(code => ['unknown', 'http-' + code, '当前无法确认，Nginx 返回 HTTP ' + code, '1 个无法确认']),
    ['unknown', null, '没有应答', '1 个无法确认'],
    ['unchecked', null, '尚未检查。请在宿主运行“检测与验证”', '1 个尚未检查'],
    ['gone', null, '已没有以此域名指向本部署的站点', '1 个已没有站点'],
    ['lost', null, '能够应答，但不再有有效的私有证明', '1 个已失效'],
    ['lost', 'proof-not-distinct', '真实访客 IP 验证未通过，未能确认两个来源可以被正确区分，需要修复。', '1 个已失效']
  ]) {
    const found = said({ domains: [a, b(answer, why)] })
    assert.equal(found.type, 'warning')
    assert.ok(found.now.includes('1 个已验证，' + count), found.now)
    assert.equal(found.text.split('\n').filter(line => line.startsWith('b.example：')).length, 1)
    assert.ok(found.text.includes(words), found.text)
    assert.equal(/需要修复|请重新修复/.test(found.text), answer === 'lost')
    if (why === 'proof-not-distinct') assert.doesNotMatch(found.text, /面板|没有带上|不再|已回滚/)
  }
  // Verified together before the repair ended; that date is no all-clear.
  const half = said({ domains: [a, b('unknown', 'http-502')], full: { at, domains: ['a.example', 'b.example'] } })
  assert.match(half.title, /^代理修复完成（/)
  assert.match(half.now, /^当前：1 个已验证，1 个无法确认（检查时间：/)
  assert.match(half.text, /\n上次完整验证：[^，]+$/)
  const left = said({ domains: [a], refused: [{ domain: 'b.example', code: 'proxy-proof-failed' }] })
  assert.deepEqual([left.type, left.state], ['warning', 'partial'])
  assert.match(left.text, /b\.example：站点能够应答，但没有有效的私有证明，需要修复。/)
  const alike = said({ domains: [a], refused: [{ domain: 'b.example', code: 'proof-not-distinct' }] })
  assert.match(alike.text, /b\.example：真实访客 IP 验证未通过，未能确认两个来源可以被正确区分，需要修复。/)
  assert.doesNotMatch(alike.text, /面板|没有带上|已回滚/)
  assert.doesNotMatch(left.text, /已回滚/, 'nothing was rolled back')
  assert.match(said({ domains: [b('unknown')], full: null }).text, /这些域名尚未全部通过过完整验证/)
  // Only a restore on record is called one.
  const none = state => said({ state, domains: [], at: at + 60e3 })
  const restored = none('restored')
  assert.match(restored.title, /^上一次代理修复已不再生效/)
  assert.match(restored.now, /^当前：已恢复原始代理配置（.+）$/)
  for (const state of ['off', 'changed', 'unrecorded']) {
    const found = none(state)
    assert.match(found.title, /^代理修复完成（/, state)
    assert.doesNotMatch(found.now, /已恢复/, state)
    assert.notEqual(found.type, 'success')
  }
  // A service that stopped: its last words are not today's.
  const stopped = said({ domains: [{ ...a, answer: 'unknown' }], checked: null, listed: false }, { available: false })
  assert.match(stopped.text, /因为没有进行检查/)
  assert.doesNotMatch(stopped.now, /检查时间/)
  assert.equal(said(undefined).now, '当前：无法确认')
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
