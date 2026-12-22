// The Tianai Java service CAPTCHA Plus starts itself (no TIANAI_URL), and its
// lifecycle: sleeping (no process), starting, running, stopping, error,
// disabled. One start at a time is shared by every caller; a start is ready
// only after the service announced its port, passed its health check and
// generated a challenge of each configured type (so the first visitor after a
// wake-up does not hit a cold JVM). Starts are budgeted, so a flood of
// requests or a crashing runtime cannot spawn Java processes without bound.
import { spawn } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { createReadStream, readFileSync, statSync } from 'node:fs'
import { findJava, jar } from './java.js'
import { createTianai } from '../captcha/tianai.js'
import { ProviderUnavailable } from '../captcha/errors.js'
import { tianaiTypes } from '../captcha/tianai-policy.js'

// Java keeps a challenge for 120 s (services/tianai TianaiService TTL); a
// sleep never ends one that a visitor may still be solving.
export const challengeTtlMs = 150_000
export const startBudget = Object.freeze({ starts: 5, windowMs: 10 * 60_000 })
const failureBackoffMs = 3000
const keepAliveDelays = [2000, 5000, 15_000, 30_000, 60_000]

function residentKb(pid) {
  try {
    return Number(/VmRSS:\s+(\d+)\s+kB/.exec(readFileSync('/proc/' + pid + '/status', 'utf8'))?.[1]) || null
  } catch { return null }
}

export function createManagedTianai({ idleMs = 15 * 60_000, sleep = true, startupMs = 45_000, java = findJava, spawnProcess = spawn, request = globalThis.fetch, now = Date.now, challengeTtl = challengeTtlMs, restartDelays = keepAliveDelays } = {}) {
  const settings = { enabled: true, sleep, idleMs, types: ['SLIDER'] }
  let state = 'sleeping'
  let child = null
  let adapter = null
  let starting = null
  let closed = false
  let idleTimer = null
  let keepAliveTimer = null
  let keepAliveFailures = 0
  let active = 0
  let javaPath = null
  let verifiedJar = null
  const starts = []
  const outstanding = new Map()
  const info = { lastActivity: null, lastStart: null, lastReady: null, lastError: null, lastFailureAt: -Infinity }

  const fail = (code) => {
    info.lastError = { code, at: now() }
    return new ProviderUnavailable('tianai', code)
  }
  function clearIdle() {
    clearTimeout(idleTimer)
    idleTimer = null
  }
  function prune() {
    const t = now()
    for (const [id, expires] of outstanding) if (expires <= t) outstanding.delete(id)
  }
  // Sleep after the idle time, never while a call is running, a start is in
  // progress or an issued challenge may still be verified.
  function scheduleIdle() {
    clearIdle()
    if (closed || !settings.sleep || active || starting || !child || state !== 'running') return
    prune()
    const latest = Math.max(info.lastActivity || 0, info.lastReady || 0) + settings.idleMs
    const until = Math.max(latest, ...outstanding.values())
    idleTimer = setTimeout(() => {
      idleTimer = null
      if (active || starting || state !== 'running') return
      prune()
      if (Math.max(latest, ...outstanding.values()) > now() || (info.lastActivity || 0) + settings.idleMs > now()) return scheduleIdle()
      halt('sleeping')
    }, Math.max(1000, until - now()))
    idleTimer.unref?.()
  }
  function halt(next) {
    clearIdle()
    adapter = null
    outstanding.clear()
    const proc = child
    child = null
    state = proc ? 'stopping' : next
    if (!proc) return
    proc.once('exit', () => {
      if (state === 'stopping') state = closed ? 'disabled' : next
    })
    proc.stdin.end()
    proc.kill()
    // A process that ignores SIGTERM is killed after 5 s.
    const force = setTimeout(() => proc.exitCode === null && proc.kill('SIGKILL'), 5000)
    force.unref?.()
  }
  function running() {
    return !!child && child.exitCode === null && !child.killed && state === 'running'
  }
  async function jarDigestOk() {
    const stat = statSync(jar)
    const stamp = stat.size + ':' + stat.mtimeMs
    if (verifiedJar === stamp) return true
    const expected = readFileSync(new URL('./SHA256SUMS', import.meta.url), 'utf8').split(/\s+/)[0]
    const hash = createHash('sha256')
    for await (const chunk of createReadStream(jar)) hash.update(chunk)
    if (hash.digest('hex') !== expected) return false
    verifiedJar = stamp
    return true
  }
  function keepAlive() {
    clearTimeout(keepAliveTimer)
    keepAliveTimer = null
    if (closed || settings.sleep || !settings.enabled || running() || starting) return
    const delay = restartDelays[Math.min(keepAliveFailures, restartDelays.length - 1)]
    keepAliveTimer = setTimeout(() => {
      keepAliveTimer = null
      ensure().then(() => {
        keepAliveFailures = 0
      }, () => {
        keepAliveFailures++
        keepAlive()
      })
    }, delay)
    keepAliveTimer.unref?.()
  }
  async function start() {
    const t = now()
    while (starts.length && starts[0] <= t - startBudget.windowMs) starts.shift()
    if (starts.length >= startBudget.starts) throw fail('start-budget')
    starts.push(t)
    state = 'starting'
    info.lastStart = t
    javaPath ||= java()
    if (!javaPath) throw fail('java-missing')
    if (!(await jarDigestOk())) throw fail('jar-checksum')
    const token = randomBytes(32).toString('hex')
    const proc = spawnProcess(javaPath, ['-Djava.awt.headless=true', '-Xmx192m', '-XX:ActiveProcessorCount=2', '-jar', jar], {
      env: { ...Object.fromEntries(['PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'TEMP', 'TMP', 'SystemRoot', 'WINDIR', 'USERPROFILE'].filter(k => process.env[k]).map(k => [k, process.env[k]])), TIANAI_TOKEN: token, TIANAI_BIND: '127.0.0.1', TIANAI_PORT: '0', TIANAI_MANAGED: '1', JAVA_TOOL_OPTIONS: '', JDK_JAVA_OPTIONS: '', _JAVA_OPTIONS: '' },
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true
    })
    child = proc
    proc.stdin.on('error', () => {})
    proc.stderr.resume()
    proc.on('error', (e) => {
      // A Java that cannot be executed (removed, replaced): look it up again next time.
      if (e?.code === 'ENOENT' || e?.code === 'EACCES') javaPath = null
    })
    proc.on('exit', () => {
      if (child !== proc) return
      // Unexpected exit while running or starting.
      child = null
      adapter = null
      outstanding.clear()
      if (state === 'running') {
        state = 'error'
        info.lastError = { code: 'exited', at: now() }
        keepAlive()
      }
    })
    const deadline = now() + startupMs
    const remaining = () => Math.max(1, deadline - now())
    const port = await new Promise((resolve, reject) => {
      let buffer = ''
      const timer = setTimeout(() => finish(fail('startup-timeout')), remaining())
      function finish(error, value) {
        clearTimeout(timer)
        proc.stdout.off('data', read)
        proc.off('exit', exited)
        proc.off('error', errored)
        if (error) reject(error)
        else resolve(value)
      }
      function exited() {
        finish(fail('startup-exit'))
      }
      function errored() {
        finish(fail('java-unusable'))
      }
      function read(chunk) {
        buffer = (buffer + chunk).slice(-4096)
        const match = /TIANAI_READY (\d+)\r?\n/.exec(buffer)
        if (match) finish(null, Number(match[1]))
      }
      proc.stdout.on('data', read)
      proc.once('error', errored)
      proc.once('exit', exited)
    })
    proc.stdout.resume()
    const url = 'http://127.0.0.1:' + port
    let health
    try {
      health = await request(url + '/health', { method: 'POST', headers: { Authorization: 'Bearer ' + token }, signal: AbortSignal.timeout(Math.min(10_000, remaining())), redirect: 'error' })
    } catch { throw fail('health-unreachable') }
    if (!health.ok || !(await health.json()).ok || child !== proc || closed) throw fail('health-failed')
    const next = createTianai({ TIANAI_URL: url, TIANAI_TOKEN: token, TIANAI_TYPE: tianaiTypes.join(',') }, request)
    // Warm-up: one challenge per configured type, inside the startup budget.
    for (const type of settings.types) {
      let timer
      const limit = new Promise((resolve) => {
        timer = setTimeout(resolve, remaining(), 'timeout')
      })
      const outcome = await Promise.race([next.generate(type, { timeoutMs: remaining() }).then(() => 'ok', () => 'failed'), limit])
      clearTimeout(timer)
      if (outcome !== 'ok') throw fail(outcome === 'timeout' ? 'warmup-timeout' : 'warmup-failed')
      if (child !== proc || closed) throw fail('startup-exit')
    }
    // The parent pipe also closes on abrupt parent death.
    proc.unref()
    proc.stdin.unref?.()
    proc.stdout.unref?.()
    proc.stderr.unref?.()
    adapter = next
    state = 'running'
    info.lastReady = now()
    info.lastError = null
    return adapter
  }
  async function ensure() {
    if (closed) throw fail('stopped')
    if (adapter && running()) return adapter
    if (starting) return starting
    if (now() - info.lastFailureAt < failureBackoffMs) throw new ProviderUnavailable('tianai', info.lastError?.code || 'start-backoff')
    clearIdle()
    starting = start().catch((err) => {
      info.lastFailureAt = now()
      if (!(err instanceof ProviderUnavailable)) err = fail('startup-failed')
      const proc = child
      child = null
      adapter = null
      proc?.stdin.end()
      proc?.kill()
      state = 'error'
      throw err
    }).finally(() => {
      starting = null
      scheduleIdle()
    })
    return starting
  }
  async function use(fn, activity = true) {
    active++
    clearIdle()
    if (activity) info.lastActivity = now()
    try {
      return await fn()
    } finally {
      active--
      if (activity) info.lastActivity = now()
      scheduleIdle()
    }
  }
  return {
    ensure,
    running,
    sleeping: () => state === 'sleeping',
    state: () => state,
    // enabled: Tianai is in the CAPTCHA policy; sleep/idleMs: the console's
    // runtime settings; types: subtypes to warm up.
    configure(next = {}) {
      Object.assign(settings, Object.fromEntries(Object.entries(next).filter(([, v]) => v !== undefined)))
      settings.types = settings.types.filter(t => tianaiTypes.includes(t)).slice(0, tianaiTypes.length)
      if (!settings.types.length) settings.types = ['SLIDER']
      if (!settings.enabled) {
        clearTimeout(keepAliveTimer)
        if (child || state !== 'disabled') halt('disabled')
        return
      }
      if (state === 'disabled') state = 'sleeping'
      if (settings.sleep) scheduleIdle()
      else {
        clearIdle()
        if (!running() && !starting) ensure().catch(() => keepAlive())
      }
    },
    stop() {
      closed = true
      clearIdle()
      clearTimeout(keepAliveTimer)
      halt('disabled')
      state = 'disabled'
    },
    async restart() {
      if (child) halt(settings.sleep ? 'sleeping' : 'error')
      info.lastFailureAt = -Infinity
      await ensure()
    },
    generate: type => use(async () => {
      const result = await (await ensure()).generate(type)
      prune()
      if (outstanding.size < 1024) outstanding.set(result.id, now() + challengeTtl)
      return result
    }),
    verify: (id, proof) => use(async () => {
      // After a crash or a restart the challenge no longer exists in Java.
      if (!adapter || !running()) throw new ProviderUnavailable('tianai', 'state-lost')
      try {
        return await adapter.verify(id, proof)
      } finally { outstanding.delete(id) }
    }),
    // For the health monitor: never wakes a sleeping service and does not
    // count as visitor activity.
    async probe(opts) {
      if (state === 'sleeping' || state === 'disabled') return { result: 'sleeping' }
      if (state === 'starting' || state === 'stopping') return { result: 'starting' }
      if (state === 'error' || !adapter || !running()) return { result: 'unavailable', code: info.lastError?.code || 'not-running' }
      return use(() => adapter.probe(opts), false)
    },
    status() {
      prune()
      return {
        state,
        sleep: settings.sleep,
        idleMinutes: Math.round(settings.idleMs / 60_000),
        lastActivity: info.lastActivity,
        lastStart: info.lastStart,
        lastReady: info.lastReady,
        lastError: info.lastError,
        outstanding: outstanding.size,
        memoryKb: child?.pid ? residentKb(child.pid) : null
      }
    }
  }
}
