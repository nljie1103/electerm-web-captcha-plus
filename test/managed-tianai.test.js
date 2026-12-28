// The managed Tianai lifecycle with a simulated Java process (the real one is
// exercised by test/runtime-lifecycle.js and the integration scenarios).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'
import { setTimeout as delay } from 'node:timers/promises'
import { createManagedTianai, startBudget } from '../runtime/managed-tianai.js'

// Wait for a state rather than a fixed time: a start awaits the environment
// and integrity checks, which take longer on a loaded machine.
async function until(service, state, ms = 2000) {
  for (const end = Date.now() + ms; service.state() !== state && Date.now() < end;) await delay(10)
  return service.state()
}

function fakeJava({ ready = true, readyDelay = 5, failHealth = false } = {}) {
  const spawned = []
  const challenges = new Map()
  const generated = []
  const spawnProcess = () => {
    const proc = new EventEmitter()
    proc.stdin = Object.assign(new EventEmitter(), { end() {}, unref() {} })
    proc.stdout = new PassThrough()
    proc.stderr = new PassThrough()
    proc.exitCode = null
    proc.killed = false
    proc.pid = 100000 + spawned.length
    proc.unref = () => {}
    proc.kill = () => {
      if (proc.exitCode !== null) return
      proc.killed = true
      setImmediate(() => {
        proc.exitCode = 0
        proc.emit('exit', 0)
      })
    }
    proc.crash = () => {
      proc.exitCode = 1
      proc.emit('exit', 1)
    }
    spawned.push(proc)
    if (ready) setTimeout(() => proc.stdout.write('TIANAI_READY ' + (40000 + spawned.length) + '\n'), readyDelay)
    return proc
  }
  const request = async (url, init) => {
    const path = new URL(url).pathname
    const body = init.body ? JSON.parse(init.body) : {}
    const live = spawned.at(-1)
    if (!live || live.exitCode !== null) throw new TypeError('fetch failed')
    if (path === '/health') return Response.json({ ok: !failHealth })
    if (path === '/generate') {
      const id = body.type + '_' + Math.random().toString(36).slice(2)
      challenges.set(id, live)
      generated.push(body.type)
      return Response.json({ code: 200, data: { id, type: body.type, backgroundImage: 'data:image/png;base64,AA' } })
    }
    if (path === '/verify') return Response.json({ ok: challenges.get(body.id) === live && body.data?.left === 7 })
    return new Response('no', { status: 404 })
  }
  return { spawned, generated, spawnProcess, request, java: () => '/usr/bin/java', environment: () => ({ state: 'supported' }), integrity: async () => ({ ok: true }) }
}

test('cold start waits for readiness and warms up every configured type; concurrent callers share it', async () => {
  const java = fakeJava({ readyDelay: 30 })
  const service = createManagedTianai({ ...java })
  service.configure({ types: ['SLIDER', 'ROTATE'] })
  assert.equal(service.state(), 'sleeping')
  const results = await Promise.all(Array.from({ length: 8 }, () => service.generate('SLIDER')))
  assert.equal(java.spawned.length, 1)
  assert.deepEqual(java.generated.slice(0, 2), ['SLIDER', 'ROTATE'])
  assert.equal(new Set(results.map(r => r.id)).size, 8)
  assert.equal(service.state(), 'running')
  const status = service.status()
  assert.ok(status.lastReady >= status.lastStart)
  assert.equal(status.outstanding, 8)
  service.stop()
  assert.equal(service.state(), 'disabled')
})

test('stop settles when the process is gone, at once if there is none', async () => {
  await createManagedTianai({ ...fakeJava() }).stop()
  const java = fakeJava()
  const service = createManagedTianai({ ...java })
  await service.generate('SLIDER')
  let gone = false
  java.spawned[0].once('exit', () => {
    gone = true
  })
  await service.stop()
  assert.equal(gone, true)
})

test('idle sleep waits for outstanding challenges, then frees the process; the next request wakes it', async () => {
  const java = fakeJava()
  const service = createManagedTianai({ ...java, idleMs: 40, challengeTtl: 300 })
  const first = await service.generate('SLIDER')
  await delay(120)
  // The challenge may still be solved: no sleep yet, and it verifies.
  assert.equal(service.state(), 'running')
  assert.equal(await service.verify(first.id, { left: 7 }), true)
  await delay(1300)
  assert.equal(service.state(), 'sleeping')
  assert.equal(java.spawned[0].killed, true)
  assert.equal(service.status().memoryKb, null)
  assert.deepEqual(await service.probe(), { result: 'sleeping' })
  assert.equal(java.spawned.length, 1, 'a health probe never wakes a sleeping service')
  const second = await service.generate('SLIDER')
  assert.equal(java.spawned.length, 2)
  assert.notEqual(first.id, second.id)
  service.stop()
})

test('a verification after the challenge state was lost is an outage, not a wrong answer', async () => {
  const java = fakeJava()
  const service = createManagedTianai({ ...java })
  const challenge = await service.generate('SLIDER')
  java.spawned[0].crash()
  assert.equal(service.state(), 'error')
  assert.equal(service.status().lastError.code, 'exited')
  await assert.rejects(service.verify(challenge.id, { left: 7 }), { name: 'ProviderUnavailable', code: 'state-lost' })
  assert.deepEqual(await service.probe(), { result: 'unavailable', code: 'exited' })
  // Recovery on demand: no cooldown after a crash.
  await service.generate('SLIDER')
  assert.equal(java.spawned.length, 2)
  assert.equal(service.state(), 'running')
  assert.deepEqual(await service.probe(), { result: 'ok' })
  service.stop()
})

test('with sleep disabled the runtime stays up and restarts after a crash', async () => {
  const java = fakeJava()
  const service = createManagedTianai({ ...java, idleMs: 30, restartDelays: [20] })
  service.configure({ sleep: false })
  assert.equal(await until(service, 'running'), 'running')
  await delay(200)
  assert.equal(service.state(), 'running', 'no idle sleep')
  java.spawned[0].crash()
  await delay(20)
  assert.equal(await until(service, 'running'), 'running')
  assert.equal(java.spawned.length, 2)
  // Turning sleep back on lets it sleep again.
  service.configure({ sleep: true, idleMs: 30 })
  await delay(1200)
  assert.equal(service.state(), 'sleeping')
  service.configure({ enabled: false })
  assert.equal(service.state(), 'disabled')
  service.stop()
})

test('startup failures are bounded and explained; starts are budgeted', async () => {
  const silent = fakeJava({ ready: false })
  const service = createManagedTianai({ ...silent, startupMs: 50 })
  await assert.rejects(service.generate('SLIDER'), { name: 'ProviderUnavailable', code: 'startup-timeout' })
  assert.equal(service.state(), 'error')
  assert.equal(silent.spawned[0].killed, true, 'a process that never became ready is not left behind')
  await assert.rejects(service.generate('SLIDER'), { code: 'startup-timeout' })
  assert.equal(silent.spawned.length, 1, 'backoff: no immediate second start')
  service.stop()

  const unhealthy = createManagedTianai({ ...fakeJava({ failHealth: true }) })
  await assert.rejects(unhealthy.generate('SLIDER'), { code: 'health-failed' })
  unhealthy.stop()
  const missing = createManagedTianai({ ...fakeJava(), java: () => null })
  await assert.rejects(missing.generate('SLIDER'), { code: 'java-missing' })
  missing.stop()

  let clock = 0
  const java = fakeJava()
  const budgeted = createManagedTianai({ ...java, now: () => clock })
  for (let i = 0; i < startBudget.starts; i++) {
    await budgeted.generate('SLIDER')
    java.spawned.at(-1).crash()
    clock += 1000
  }
  await assert.rejects(budgeted.generate('SLIDER'), { code: 'start-budget' })
  assert.equal(java.spawned.length, startBudget.starts)
  clock += startBudget.windowMs
  await budgeted.generate('SLIDER')
  assert.equal(java.spawned.length, startBudget.starts + 1)
  budgeted.stop()
})

test('restart replaces the process for the health monitor\'s recovery', async () => {
  const java = fakeJava()
  const service = createManagedTianai({ ...java })
  await service.generate('SLIDER')
  await service.restart()
  assert.equal(java.spawned.length, 2)
  assert.equal(service.state(), 'running')
  service.stop()
})

test('a Java that cannot run is reported with its own reason, and recovers once it can', async () => {
  const java = fakeJava()
  let diagnosis = { ok: false, code: 'java-permission-denied', source: 'bundled' }
  let clock = 0
  const now = () => (clock += 10_000)
  const service = createManagedTianai({ ...java, java: () => (diagnosis ? diagnosis : '/usr/bin/java'), now })
  await assert.rejects(service.generate('SLIDER'), error => error.code === 'java-permission-denied')
  assert.equal(service.status().lastError.code, 'java-permission-denied')
  assert.deepEqual(service.status().java, { code: 'java-permission-denied', source: 'bundled', detail: undefined })
  assert.equal(java.spawned.length, 0)
  // The host agent restored the permissions: the next start runs Java.
  diagnosis = null
  const challenge = await service.generate('SLIDER')
  assert.ok(challenge.id)
  assert.equal(service.status().java, null)
  service.stop()
})

test('Java\'s own error output is kept, bounded, when it exits during startup', async () => {
  const java = fakeJava({ ready: false })
  const service = createManagedTianai({ ...java, startupMs: 2000 })
  const failed = service.generate('SLIDER')
  failed.catch(() => {})
  for (let i = 0; i < 200 && !java.spawned.length; i++) await delay(10)
  java.spawned[0].stderr.write('Error: Could not find or load main class\n'.repeat(200))
  await delay(20)
  java.spawned[0].crash()
  await assert.rejects(failed, error => error.code === 'startup-exit')
  const { detail } = service.status().lastError
  assert.match(detail, /Could not find or load main class/)
  assert.ok(detail.length <= 300)
  service.stop()
})

test('the status explains the runtime: Java version and source, last generation, why it stopped, recovery attempts', async () => {
  const java = fakeJava()
  const service = createManagedTianai({ ...java, java: () => ({ ok: true, command: '/usr/bin/java', source: 'bundled', version: 21 }), idleMs: 40, challengeTtl: 10 })
  assert.equal(service.status().lastGenerated, null)
  await service.generate('SLIDER')
  let status = service.status()
  assert.deepEqual(status.runtime, { source: 'bundled', version: 21, arch: process.arch })
  assert.ok(status.lastGenerated >= status.lastReady)
  await delay(1300)
  assert.equal(service.state(), 'sleeping')
  assert.equal(service.status().lastStop.reason, 'idle')
  await service.generate('SLIDER')
  java.spawned.at(-1).crash()
  assert.equal(service.status().lastStop.reason, 'exited')
  await service.restart()
  status = service.status()
  assert.equal(status.recoveries.attempts, 1)
  assert.equal(status.recoveries.last.ok, true)
  service.stop()
  assert.equal(service.status().lastStop.reason, 'shutdown')
})
