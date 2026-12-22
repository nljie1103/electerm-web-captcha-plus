// The managed Tianai lifecycle with a simulated Java process (the real one is
// exercised by test/runtime-lifecycle.js and the integration scenarios).
import { test } from 'node:test'
import assert from 'node:assert/strict'
import { EventEmitter } from 'node:events'
import { PassThrough } from 'node:stream'
import { setTimeout as delay } from 'node:timers/promises'
import { createManagedTianai, startBudget } from '../runtime/managed-tianai.js'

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
  return { spawned, generated, spawnProcess, request, java: () => '/usr/bin/java' }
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
  await delay(80)
  assert.equal(service.state(), 'running')
  await delay(200)
  assert.equal(service.state(), 'running', 'no idle sleep')
  java.spawned[0].crash()
  await delay(150)
  assert.equal(java.spawned.length, 2)
  assert.equal(service.state(), 'running')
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
