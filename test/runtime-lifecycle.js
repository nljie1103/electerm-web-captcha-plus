// The built-in Tianai service with the real Java runtime (npm run test:runtime):
// concurrent wake-up shares one start, wrong answers are not outages, idle
// sleep waits for outstanding challenges and releases the process, crash
// recovery, keep-alive with sleep off, and no orphan processes. Timings are
// printed for the record (cold start, warm generation).
import assert from 'node:assert/strict'
import { spawn } from 'node:child_process'
import { performance } from 'node:perf_hooks'
import { setTimeout as delay } from 'node:timers/promises'
import { createManagedTianai } from '../runtime/managed-tianai.js'
import { diagnoseJava } from '../runtime/java.js'

const wrong = { bgImageWidth: 1, bgImageHeight: 1, startTime: 0, stopTime: 1, trackList: [] }
const alive = (pid) => {
  try {
    process.kill(pid, 0)
    return true
  } catch { return false }
}
async function until(check, ms, what) {
  const end = Date.now() + ms
  while (!check()) {
    if (Date.now() > end) throw new Error('timed out waiting for ' + what)
    await delay(50)
  }
}
const spawned = []
const spawnProcess = (...args) => {
  const proc = spawn(...args)
  spawned.push(proc)
  return proc
}
const timings = {}
// The bundled runtime when it is installed (tools/ci/runtime-setup.sh, which
// also checks its integrity), otherwise this machine's Java 21+.
const java = () => diagnoseJava({ env: { ...process.env, TIANAI_ALLOW_SYSTEM_JAVA: '1' } })
const service = createManagedTianai({ idleMs: 1000, challengeTtl: 2500, spawnProcess, restartDelays: [200], java, environment: () => ({ state: 'supported' }) })
const pids = () => spawned.map(p => p.pid)
try {
  service.configure({ enabled: true, sleep: true, idleMs: 1000, types: ['SLIDER', 'ROTATE'] })
  assert.equal(service.state(), 'sleeping')
  assert.deepEqual(await service.probe(), { result: 'sleeping' })
  assert.equal(spawned.length, 0, 'a health probe must not wake the service')

  // Concurrent wake-up: one Java process for every caller; each gets its own challenge.
  let t = performance.now()
  const first = await Promise.all(Array.from({ length: 6 }, (_, i) => service.generate(i % 2 ? 'ROTATE' : 'SLIDER')))
  timings.coldStartMs = Math.round(performance.now() - t)
  assert.equal(spawned.length, 1, 'concurrent callers share one start')
  assert.equal(new Set(first.map(r => r.id)).size, 6)
  assert.equal(service.state(), 'running')
  assert.ok(service.status().memoryKb > 0)
  t = performance.now()
  await service.generate('SLIDER')
  timings.warmGenerateMs = Math.round(performance.now() - t)
  assert.equal((await service.probe()).result, 'ok')

  // A wrong answer is a failed verification, never an outage.
  assert.equal(await service.verify(first[0].id, wrong), false)

  // Idle sleep waits for challenges that may still be solved, then releases the process.
  const pid = spawned[0].pid
  await delay(1500)
  assert.equal(service.state(), 'running', 'outstanding challenges keep the service awake')
  await until(() => service.state() === 'sleeping', 8000, 'idle sleep')
  await until(() => !alive(pid), 8000, 'the Java process to exit')
  assert.equal(service.status().memoryKb, null)
  assert.equal(service.status().outstanding, 0)

  // Wake-up after sleep: the first request succeeds.
  t = performance.now()
  const again = await service.generate('SLIDER')
  timings.wakeAfterSleepMs = Math.round(performance.now() - t)
  assert.equal(again.data.type, 'SLIDER')
  assert.equal(spawned.length, 2)

  // A crash: the next request starts a new process; the old challenge is reported lost, not wrong.
  spawned[1].kill('SIGKILL')
  await until(() => service.state() === 'error', 5000, 'the crash to be noticed')
  await assert.rejects(service.verify(again.id, wrong), e => e.code === 'state-lost')
  const recovered = await service.generate('SLIDER')
  assert.equal(recovered.data.type, 'SLIDER')
  assert.equal(spawned.length, 3)

  // Sleep off: kept running and restarted after a crash without a request.
  service.configure({ sleep: false })
  await delay(1500)
  assert.equal(service.state(), 'running', 'no idle sleep when sleep is off')
  spawned[2].kill('SIGKILL')
  await until(() => service.state() === 'running' && spawned.length === 4, 60_000, 'keep-alive restart')

  // Disabled: stopped, and stays stopped.
  service.configure({ enabled: false })
  await until(() => service.state() === 'disabled', 8000, 'disable')
  await until(() => pids().every(p => !alive(p)), 8000, 'every Java process to exit')
  console.log('PASS real Java: shared wake-up, wrong answer is not an outage, idle sleep after outstanding challenges, wake-up, crash recovery, keep-alive, disable')
  console.log('Timings: ' + JSON.stringify(timings))
} finally {
  service.stop()
  await delay(500)
  for (const proc of spawned) if (alive(proc.pid)) proc.kill('SIGKILL')
  assert.ok(spawned.every(p => !alive(p.pid) || p.exitCode !== null || p.signalCode), 'no orphan Java process')
}
