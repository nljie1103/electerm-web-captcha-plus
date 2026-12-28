// Where a deployment lives and whether Tianai may run there (runtime/environment.js),
// the Tianai gate in the managed runtime, the RESTRICTED health state, the
// bundled-only Java lookup and the bundled runtime's integrity check.
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'
import { chmodSync, mkdirSync, mkdtempSync, rmSync, statSync, utimesSync, writeFileSync } from 'node:fs'
import { tmpdir } from 'node:os'
import { join } from 'node:path'
import { assessDirectory, awaitsRegistration, containerId, currentEnvironment, dockerEnvironment, environmentBlock, jobsRoots, within } from '../runtime/environment.js'
import { createManagedTianai, supportState } from '../runtime/managed-tianai.js'
import { createHealthMonitor, healthPolicy } from '../captcha/health.js'
import { createRuntimeVerifier, diagnoseJava, manifestOf } from '../runtime/java.js'

const id = 'a'.repeat(64)
const marker = '/www/server/panel/class/jobs.py'
const present = { stat: () => ({ isFile: () => true }), read: () => Buffer.from('') }
const fail = error => () => {
  throw error
}
const enoent = () => Object.assign(new Error(), { code: 'ENOENT' })
const absent = { stat: fail(enoent()) }

test('jobs.py: only recursive whole-tree entries count', () => {
  const text = `m_paths.append(["/www/server/panel/data","","root",600,True])
    ["/www/server/extra/", "", "root", 600, True],
    ["/www/server/panel/vhost", "*.conf", "root", 600, True],
    ["/www/server/single", "", "root", 644, False]`
  assert.deepEqual(jobsRoots(text), ['/www/server/panel/data', '/www/server/extra'])
})

test('a protected root matches whole path components only', () => {
  assert.equal(within('/www/server/panel', '/www/server/panel'), true)
  assert.equal(within('/www/server/panel/data/x', '/www/server/panel'), true)
  assert.equal(within('/www/server/panel2/x', '/www/server/panel'), false)
  assert.equal(within('/www/server', '/www/server/panel'), false)
})

test('the canonical path decides, with BaoTa present', () => {
  const realpath = p => p
  const inside = assessDirectory('/www/server/panel/electerm', { marker, realpath, ...present })
  assert.equal(inside.state, 'protected_environment')
  assert.equal(inside.baota.root, '/www/server/panel')
  assert.equal(assessDirectory('/www/wwwroot/electerm', { marker, realpath, ...present }).state, 'supported')
  // Reached through a link: the target is what chmod -R changes.
  const into = assessDirectory('/srv/electerm', { marker, realpath: p => p === '/srv/electerm' ? '/www/backup/electerm' : p, ...present })
  assert.equal(into.state, 'protected_environment')
  assert.equal(into.symlinked, true)
  const out = assessDirectory('/www/backup/link', { marker, realpath: p => p === '/www/backup/link' ? '/srv/electerm' : p, ...present })
  assert.equal(out.state, 'supported')
  // A root that is itself a link to elsewhere protects its target too.
  const viaRoot = assessDirectory('/data/bt/backup/x', { marker, realpath: p => p === '/www/backup' ? '/data/bt/backup' : p, ...present })
  assert.equal(viaRoot.state, 'protected_environment')
})

test('without BaoTa nothing is protected; an unresolvable path is unknown', () => {
  assert.equal(assessDirectory('/www/server/panel/x', { marker, realpath: p => p, ...absent }).state, 'supported')
  const missing = assessDirectory('/nowhere', { marker, realpath: fail(new Error('ENOENT')), ...absent })
  assert.deepEqual(missing, { state: 'unknown', reason: 'path-unresolved', path: '/nowhere' })
})

test('a panel that lets only root look is a panel', () => {
  const refused = fail(Object.assign(new Error('EACCES'), { code: 'EACCES' }))
  const closed = { marker, realpath: p => p, stat: refused, read: refused }
  assert.equal(assessDirectory('/www/server/panel/x', closed).state, 'protected_environment')
  const beside = assessDirectory('/srv/electerm', closed)
  assert.equal(beside.state, 'supported')
  assert.deepEqual(beside.baota, { present: true, source: 'builtin', root: null })
})

test('roots from jobs.py are added to the built-in list', () => {
  const read = () => Buffer.from('["/opt/custom","","root",600,True]')
  const result = assessDirectory('/opt/custom/app', { marker, realpath: p => p, stat: present.stat, read })
  assert.equal(result.state, 'protected_environment')
  assert.equal(result.baota.source, 'jobs.py')
})

test('Docker: the host record counts only for the container it was written for', () => {
  const record = { version: 1, state: 'supported', path: '/srv/electerm', canonical: '/srv/electerm', checkedAt: 1, container: id, mounts: [{ source: '/srv/a', destination: '/opt/a' }] }
  const read = () => JSON.stringify(record)
  assert.equal(dockerEnvironment({ read, id }).state, 'supported')
  assert.deepEqual(dockerEnvironment({ read, id }).mounts, record.mounts)
  const stale = dockerEnvironment({ read, id: 'b'.repeat(64) })
  assert.equal(stale.state, 'unknown')
  assert.equal(stale.reason, 'environment-stale')
  assert.equal(dockerEnvironment({ read, id: null }).state, 'unknown')
  assert.equal(dockerEnvironment({ read: fail(enoent()), id }).reason, 'environment-not-recorded')
  assert.equal(dockerEnvironment({ read: () => '{"version":2}', id }).reason, 'environment-unreadable')
  assert.equal(dockerEnvironment({ read: () => JSON.stringify({ ...record, state: 'protected_environment' }), id }).state, 'protected_environment')
  assert.equal(currentEnvironment({ env: { PLUS_DEPLOYMENT: 'docker' }, read, id }).mode, 'docker')
})

test('the container id comes from the mounts Docker adds', () => {
  const mountinfo = `1 2 0:1 / / rw - overlay overlay rw\n3 1 8:1 /var/lib/docker/containers/${id}/hostname /etc/hostname rw - ext4 /dev/sda1 rw\n`
  assert.equal(containerId({ read: () => mountinfo }), id)
  assert.equal(containerId({ read: () => '1 2 0:1 / / rw\n' }), null)
})

test('only a supported environment lets Tianai run', () => {
  assert.equal(environmentBlock({ state: 'supported' }), null)
  assert.equal(environmentBlock({ state: 'protected_environment' }), 'environment-protected')
  assert.equal(environmentBlock({ state: 'unknown' }), 'environment-unknown')
  assert.equal(environmentBlock(undefined), 'environment-unknown')
  assert.deepEqual(supportState({ environment: { state: 'protected_environment' } }), { state: 'protected_environment', reason: 'environment-protected' })
  assert.equal(supportState({ environment: { state: 'supported' }, code: 'java-permission-denied' }).state, 'permission_denied')
  assert.equal(supportState({ environment: { state: 'supported' }, code: 'integrity-failed' }).state, 'integrity_failed')
  assert.equal(supportState({ environment: { state: 'supported' }, code: 'java-missing' }).state, 'runtime_missing')
  assert.equal(supportState({ environment: { state: 'supported' }, enabled: false }).state, 'restricted')
  assert.equal(supportState({ environment: { state: 'supported' } }).state, 'supported')
})

function fakeJava() {
  const spawned = []
  const spawnProcess = () => {
    const proc = new EventEmitter()
    proc.stdin = Object.assign(new EventEmitter(), { end() {}, unref() {} })
    proc.stdout = new PassThrough()
    proc.stderr = new PassThrough()
    proc.exitCode = null
    proc.killed = false
    proc.unref = () => {}
    proc.kill = () => {
      if (proc.exitCode !== null) return
      proc.killed = true
      setImmediate(() => {
        proc.exitCode = 0
        proc.emit('exit', 0)
      })
    }
    spawned.push(proc)
    setTimeout(() => proc.stdout.write('TIANAI_READY 40000\n'), 5)
    return proc
  }
  const request = async (url) => {
    const path = new URL(url).pathname
    if (path === '/health') return Response.json({ ok: true })
    if (path === '/generate') return Response.json({ code: 200, data: { id: 'SLIDER_1', type: 'SLIDER', backgroundImage: 'data:image/png;base64,AA' } })
    return Response.json({ ok: true })
  }
  return { spawned, spawnProcess, request }
}

test('Tianai stays disabled in a protected environment and comes back without a reinstall', async () => {
  const java = fakeJava()
  let clock = 1_000_000
  let place = { state: 'protected_environment', reason: undefined }
  const service = createManagedTianai({ ...java, java: () => '/usr/bin/java', now: () => clock, environment: () => place, integrity: async () => ({ ok: true }) })
  await assert.rejects(service.ensure(), e => e.code === 'environment-protected')
  assert.equal(java.spawned.length, 0, 'no Java process in a protected tree, whatever its permissions')
  assert.equal(service.state(), 'restricted')
  assert.deepEqual(await service.probe(), { result: 'restricted', code: 'environment-protected' })
  assert.equal(service.status().support.state, 'protected_environment')
  // Moved out of the tree: picked up at the next check, no reinstall.
  place = { state: 'supported' }
  clock += 61_000
  assert.deepEqual(await service.probe(), { result: 'sleeping' })
  await service.ensure()
  assert.equal(java.spawned.length, 1)
  assert.equal(service.status().support.state, 'supported')
  // An environment that becomes protected while Tianai runs stops it.
  place = { state: 'protected_environment' }
  clock += 61_000
  assert.equal((await service.probe()).result, 'restricted')
  await new Promise(resolve => setImmediate(resolve))
  assert.equal(java.spawned[0].killed, true)
  service.stop()
})

test('an unknown environment is never treated as safe', async () => {
  const java = fakeJava()
  const service = createManagedTianai({ ...java, java: () => '/usr/bin/java', environment: fail(new Error('boom')), integrity: async () => ({ ok: true }) })
  await assert.rejects(service.ensure(), e => e.code === 'environment-unknown')
  assert.equal(java.spawned.length, 0)
  service.stop()
})

test('a container the host has not recorded yet is waited for, a little while, with Tianai off', async () => {
  const waiting = { mode: 'docker', state: 'unknown', reason: 'environment-stale' }
  assert.equal(awaitsRegistration(waiting), true)
  assert.equal(awaitsRegistration({ ...waiting, reason: 'environment-not-recorded' }), true)
  assert.equal(awaitsRegistration({ ...waiting, reason: 'environment-unreadable' }), false)
  assert.equal(awaitsRegistration({ mode: 'source', state: 'unknown', reason: 'path-unresolved' }), false)
  const java = fakeJava()
  let place = waiting
  const service = createManagedTianai({ ...java, java: () => '/usr/bin/java', environment: () => place, registration: { waitMs: 5000, pollMs: 5 } })
  const started = Promise.all([service.generate('SLIDER'), service.ensure()])
  assert.deepEqual(await service.probe(), { result: 'starting', code: 'environment-pending' })
  assert.deepEqual(service.status().support, { state: 'pending', reason: 'environment-pending' })
  assert.notEqual(service.state(), 'restricted')
  assert.equal(service.status().lastError, null)
  await new Promise(resolve => setTimeout(resolve, 40))
  assert.equal(java.spawned.length, 0, 'nothing runs before the location is known')
  place = { mode: 'docker', state: 'supported' }
  await started
  assert.equal(java.spawned.length, 1)
  assert.equal(service.status().support.state, 'supported')
  service.stop()
  // Recorded, and really not supported there.
  place = waiting
  const refused = createManagedTianai({ ...java, java: () => '/usr/bin/java', environment: () => place, registration: { waitMs: 5000, pollMs: 5 } })
  const wait = refused.ensure()
  setTimeout(() => {
    place = { mode: 'docker', state: 'protected_environment' }
  }, 20)
  await assert.rejects(wait, e => e.code === 'environment-protected')
  refused.stop()
  // Never recorded: the wait ends and the location counts as unknown.
  const lost = createManagedTianai({ ...java, java: () => '/usr/bin/java', environment: () => waiting, registration: { waitMs: 50, pollMs: 5 } })
  const before = Date.now()
  await assert.rejects(lost.ensure(), e => e.code === 'environment-unknown')
  assert.ok(Date.now() - before < 2000)
  assert.deepEqual(await lost.probe(), { result: 'restricted', code: 'environment-unknown' })
  assert.equal(lost.status().support.state, 'unknown')
  // Stopped while waiting: no start afterwards.
  const closing = createManagedTianai({ ...java, java: () => '/usr/bin/java', environment: () => waiting, registration: { waitMs: 5000, pollMs: 5 } })
  const pending = closing.ensure()
  closing.stop()
  await assert.rejects(pending, e => e.code === 'stopped')
  lost.stop()
  assert.equal(java.spawned.length, 1)
})

test('one audit entry when a restriction begins and one when it is over; none while a container is being recorded', async () => {
  let clock = 0
  let answer = { result: 'starting', code: 'environment-pending' }
  const audits = []
  const health = createHealthMonitor({ providers: () => [{ id: 'tianai', probe: () => answer }], policy: () => healthPolicy({}), now: () => clock, audit: (event, detail) => audits.push(event + ':' + detail.provider) })
  const next = async (result, code) => {
    answer = { result, code }
    clock += 61_000
    await health.tick()
    return health.state('tianai')
  }
  await health.tick()
  assert.equal(health.state('tianai'), 'STARTING')
  clock += 16_000
  answer = { result: 'sleeping' }
  await health.tick()
  assert.equal(health.state('tianai'), 'SLEEPING', 'looked at again soon')
  assert.deepEqual(audits, [])
  assert.equal(await next('restricted', 'environment-unknown'), 'RESTRICTED')
  await next('restricted', 'environment-protected')
  await next('restricted', 'environment-protected')
  assert.deepEqual(audits, ['captcha-provider-restricted:tianai'])
  assert.equal(await next('sleeping'), 'SLEEPING')
  await next('ok')
  assert.deepEqual(audits, ['captcha-provider-restricted:tianai', 'captcha-provider-restored:tianai'])
  await next('restricted', 'environment-protected')
  assert.equal(audits.length, 3, 'a new restriction is a new entry')
})

test('a bundled runtime that fails its integrity check does not start', async () => {
  const java = fakeJava()
  const service = createManagedTianai({ ...java, java: () => ({ ok: true, command: '/x/java', source: 'bundled', version: 21 }), environment: () => ({ state: 'supported' }), integrity: async () => ({ ok: false, code: 'integrity-failed', detail: 'changed bin/java' }) })
  await assert.rejects(service.ensure(), e => e.code === 'integrity-failed')
  assert.equal(java.spawned.length, 0)
  assert.equal(service.status().support.state, 'integrity_failed')
  service.stop()
})

test('a restricted provider is RESTRICTED: no failures, no recovery; failover only when allowed', async () => {
  let clock = 0
  let recovered = 0
  const audits = []
  const providers = () => [{ id: 'tianai', probe: () => ({ result: 'restricted', code: 'environment-protected' }), recover: async () => {
    recovered++
  } }]
  const health = createHealthMonitor({ providers, policy: () => healthPolicy({ CAPTCHA_FAILOVER: '1' }), now: () => clock, audit: e => audits.push(e) })
  for (let i = 0; i < 5; i++) {
    await health.tick()
    clock += 120_000
  }
  assert.equal(health.state('tianai'), 'RESTRICTED')
  assert.equal(recovered, 0)
  assert.equal(audits.filter(e => e === 'captcha-provider-restricted').length, 1)
  assert.equal(health.failoverActive('tianai'), true)
  const strict = createHealthMonitor({ providers, policy: () => healthPolicy({}), now: () => clock })
  await strict.tick()
  assert.equal(strict.failoverActive('tianai'), false, 'no silent downgrade without failover')
})

test('only the bundled Java is used unless system Java is allowed', () => {
  const run = command => command === 'java' ? { status: 0, stderr: 'openjdk version "21.0.13"' } : { error: Object.assign(new Error(), { code: 'ENOENT' }) }
  const strict = diagnoseJava({ run, env: {} })
  assert.equal(strict.ok, false)
  assert.equal(strict.source, 'bundled')
  const allowed = diagnoseJava({ run, env: { TIANAI_ALLOW_SYSTEM_JAVA: '1' } })
  assert.equal(allowed.ok, true)
  assert.equal(allowed.source, 'system')
})

test('the bundled runtime is checked against its manifest without changing modes', async () => {
  const dir = mkdtempSync(join(tmpdir(), 'jre-'))
  try {
    const jre = join(dir, 'jre')
    mkdirSync(join(jre, 'bin'), { recursive: true })
    writeFileSync(join(jre, 'bin', 'java'), '#!/bin/sh\n')
    chmodSync(join(jre, 'bin', 'java'), 0o755)
    writeFileSync(join(jre, 'release'), 'JAVA_VERSION="21"\n')
    const manifest = join(dir, 'jre.manifest.json')
    const verify = createRuntimeVerifier({ dir: jre, manifest })
    assert.equal((await verify()).code, 'runtime-unverified')
    writeFileSync(manifest, JSON.stringify(await manifestOf(jre)))
    assert.deepEqual(await verify(), { ok: true })
    // Same size, other content.
    writeFileSync(join(jre, 'release'), 'JAVA_VERSION="22"\n')
    utimesSync(join(jre, 'release'), new Date(), new Date(Date.now() + 5000))
    assert.equal((await verify()).code, 'integrity-failed')
    writeFileSync(join(jre, 'release'), 'JAVA_VERSION="21"\n')
    assert.deepEqual(await verify(), { ok: true })
    if (process.getuid?.() !== 0) {
      // What BaoTa's chmod -R 600 does: reported, never repaired.
      chmodSync(join(jre, 'bin', 'java'), 0o600)
      assert.equal((await verify()).code, 'java-permission-denied')
      assert.equal(statSync(join(jre, 'bin', 'java')).mode & 0o777, 0o600)
      chmodSync(join(jre, 'bin', 'java'), 0o755)
    }
    rmSync(join(jre, 'release'))
    assert.equal((await verify()).code, 'integrity-failed')
  } finally {
    rmSync(dir, { recursive: true, force: true })
  }
})
