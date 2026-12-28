// The Tianai Java service CAPTCHA Plus starts itself (no TIANAI_URL), and its
// lifecycle: sleeping (no process), starting, running, stopping, error,
// restricted (the environment does not support it), disabled. One start at a time is shared by every caller; a start is ready
// only after the service announced its port, passed its health check and
// generated a challenge of each configured type (so the first visitor after a
// wake-up does not hit a cold JVM). Starts are budgeted, so a flood of
// requests or a crashing runtime cannot spawn Java processes without bound.
import { spawn } from 'node:child_process'
import { createHash, randomBytes } from 'node:crypto'
import { createReadStream, readFileSync, statSync } from 'node:fs'
import { createRuntimeVerifier, diagnoseJava, excerpt, jar, readOnlyStorage } from './java.js'
import { awaitsRegistration, currentEnvironment, environmentBlock } from './environment.js'
import { createTianai } from '../captcha/tianai.js'
import { ProviderUnavailable } from '../captcha/errors.js'
import { tianaiTypes } from '../captcha/tianai-policy.js'

// Java keeps a challenge for 120 s (services/tianai TianaiService TTL); a
// sleep never ends one that a visitor may still be solving.
export const challengeTtlMs = 150_000
export const startBudget = Object.freeze({ starts: 5, windowMs: 10 * 60_000 })
const failureBackoffMs = 3000
// A small, mostly idle service: with the serial collector and the first
// compiler tier it holds about half the memory and starts with almost a third
// less processor time than with the JVM's defaults (docs/performance.md).
const javaOptions = ['-Djava.awt.headless=true', '-Xmx192m', '-XX:ActiveProcessorCount=2', '-XX:+UseSerialGC', '-XX:TieredStopAtLevel=1']
const keepAliveDelays = [2000, 5000, 15_000, 30_000, 60_000]
// How long an environment result is reused (runtime/environment.js): checks
// are bounded, and a deployment moved out of a protected tree is picked up
// within this time without a reinstall.
export const environmentMs = 60_000
// How long after its start a container waits for the host's record of it before
// its location counts as unknown. Tianai is off during the wait.
export const registrationMs = 30_000
// Diagnoses whose remedy writes the runtime again.
const rewritten = new Set(['java-missing', 'java-permission-denied', 'directory-traversal-denied', 'runtime-wrong-owner', 'runtime-unverified', 'integrity-failed'])

// What the console reports about Tianai support (the specification's states).
const SUPPORT = {
  'environment-protected': 'protected_environment',
  'environment-unknown': 'unknown',
  'java-missing': 'runtime_missing',
  'runtime-unverified': 'integrity_failed',
  'integrity-failed': 'integrity_failed',
  'jar-checksum': 'integrity_failed',
  'directory-traversal-denied': 'permission_denied',
  'java-permission-denied': 'permission_denied',
  'runtime-wrong-owner': 'permission_denied',
  'storage-read-only': 'runtime_missing'
}
export const SUPPORT_STATES = Object.freeze(['supported', 'pending', 'protected_environment', 'restricted', 'unavailable', 'permission_denied', 'runtime_missing', 'integrity_failed', 'unknown'])
export function supportState({ enabled = true, environment, code, pending = false } = {}) {
  if (pending) return { state: 'pending', reason: 'environment-pending' }
  const blocked = environmentBlock(environment)
  if (blocked) return { state: SUPPORT[blocked], reason: environment?.reason || blocked }
  if (!enabled) return { state: 'restricted', reason: 'not-in-policy' }
  if (!code) return { state: 'supported', reason: null }
  return { state: SUPPORT[code] || 'unavailable', reason: code }
}

// The diagnosis of the Java runtime to use (runtime/java.js): on success its
// command, source and version; otherwise the failure code.
function defaultJava() {
  return diagnoseJava()
}

function residentKb(pid) {
  try {
    return Number(/VmRSS:\s+(\d+)\s+kB/.exec(readFileSync('/proc/' + pid + '/status', 'utf8'))?.[1]) || null
  } catch { return null }
}

// environment(): this deployment's environment (runtime/environment.js);
// integrity(): the bundled runtime's integrity check (runtime/java.js).
export function createManagedTianai({ idleMs = 15 * 60_000, sleep = true, startupMs = 45_000, java = defaultJava, spawnProcess = spawn, request = globalThis.fetch, now = Date.now, challengeTtl = challengeTtlMs, restartDelays = keepAliveDelays, environment = currentEnvironment, integrity = createRuntimeVerifier(), registration = { waitMs: registrationMs, pollMs: 500 } } = {}) {
  const settings = { enabled: true, sleep, idleMs, types: ['SLIDER'] }
  let state = 'sleeping'
  let child = null
  // When the last process that was stopped is gone.
  let ended = Promise.resolve()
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
  const info = { lastActivity: null, lastStart: null, lastReady: null, lastError: null, lastFailureAt: -Infinity, lastGenerated: null, lastStop: null, runtime: null, recoveries: { attempts: 0, last: null } }

  const born = now()
  let place = null
  // The environment, reused for environmentMs. Never changes a file mode.
  function where(force = false) {
    // An unknown environment is looked at again sooner, and sooner still while
    // the host may be about to record a new container.
    const age = place && place.value.state === 'unknown' ? (pending(place.value) ? registration.pollMs : 5000) : environmentMs
    if (!force && place && now() - place.at < age) return place.value
    let value
    try {
      value = environment() || { state: 'unknown', reason: 'environment-error' }
    } catch {
      value = { state: 'unknown', reason: 'environment-error' }
    }
    place = { at: now(), value }
    return value
  }
  // The host has not recorded this new container yet and still has time to.
  function pending(value = where()) {
    return !closed && awaitsRegistration(value) && now() - born < registration.waitMs
  }
  // Waits for that record, at most until its time is over. Tianai stays off.
  async function registered() {
    while (pending()) {
      await new Promise((resolve) => {
        setTimeout(resolve, registration.pollMs).unref?.()
      })
    }
  }
  // Stops Tianai in an environment that does not support it; returns the code.
  function restricted() {
    const code = environmentBlock(where())
    // Not known yet is not a restriction: nothing runs, nothing is reported.
    if (code && !child && pending()) return 'environment-pending'
    if (!code) {
      if (state === 'restricted') state = settings.enabled ? 'sleeping' : 'disabled'
      return null
    }
    if (child) halt('restricted', 'environment')
    else if (state !== 'stopping') state = 'restricted'
    if (info.lastError?.code !== code) info.lastError = { code, at: now() }
    javaPath = null
    return code
  }
  const fail = (code) => {
    info.lastError = { code, at: now() }
    return new ProviderUnavailable('tianai', code)
  }
  // Says so when the repair of this fault could not write its files.
  const explained = found => rewritten.has(found.code) && readOnlyStorage() ? { ...found, readOnly: true } : found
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
      halt('sleeping', 'idle')
    }, Math.max(1000, until - now()))
    idleTimer.unref?.()
  }
  // reason: why the process is stopped, shown to administrators (idle,
  // disabled, restart, shutdown).
  function halt(next, reason) {
    clearIdle()
    adapter = null
    outstanding.clear()
    const proc = child
    child = null
    if (proc) info.lastStop = { reason, at: now() }
    state = proc ? 'stopping' : next
    if (!proc) return
    proc.once('exit', () => {
      if (state === 'stopping') state = closed ? 'disabled' : next
    })
    if (proc.exitCode === null && !proc.signalCode) ended = new Promise(resolve => proc.once('exit', resolve))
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
    if (!javaPath) {
      // A path, or the diagnosis of why no Java runs (runtime/java.js codes).
      const found = java()
      if (typeof found === 'string' || found?.ok) {
        javaPath = typeof found === 'string' ? found : found.command
        info.java = null
        info.runtime = typeof found === 'string' ? { arch: process.arch } : { source: found.source, version: found.version, arch: process.arch, ...(found.bundled ? { bundled: found.bundled } : {}) }
      } else {
        info.runtime = null
        info.java = explained(found ? { code: found.code, source: found.source, detail: found.detail } : { code: 'java-missing' })
        throw fail(info.java.code || 'java-missing')
      }
    }
    if (!(await jarDigestOk())) throw fail('jar-checksum')
    if (info.runtime?.source === 'bundled') {
      const checked = await integrity()
      if (!checked.ok) {
        javaPath = null
        info.java = explained({ code: checked.code, source: 'bundled', detail: checked.detail })
        throw fail(checked.code)
      }
    }
    const token = randomBytes(32).toString('hex')
    const proc = spawnProcess(javaPath, [...javaOptions, '-jar', jar], {
      env: { ...Object.fromEntries(['PATH', 'HOME', 'LANG', 'LC_ALL', 'TMPDIR', 'TEMP', 'TMP', 'SystemRoot', 'WINDIR', 'USERPROFILE'].filter(k => process.env[k]).map(k => [k, process.env[k]])), TIANAI_TOKEN: token, TIANAI_BIND: '127.0.0.1', TIANAI_PORT: '0', TIANAI_MANAGED: '1', JAVA_TOOL_OPTIONS: '', JDK_JAVA_OPTIONS: '', _JAVA_OPTIONS: '' },
      stdio: ['pipe', 'pipe', 'pipe'],
      windowsHide: true
    })
    child = proc
    proc.stdin.on('error', () => {})
    // The last 2 KB of Java's own error output, for the authenticated console.
    let errors = ''
    proc.stderr.setEncoding?.('utf8')
    proc.stderr.on('data', (chunk) => {
      errors = (errors + chunk).slice(-2048)
    })
    const withOutput = (error) => {
      if (info.lastError && errors) info.lastError.detail = excerpt(errors)
      return error
    }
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
        info.lastStop = { reason: 'exited', at: now() }
        withOutput()
        keepAlive()
      }
    })
    const deadline = now() + startupMs
    const remaining = () => Math.max(1, deadline - now())
    const port = await new Promise((resolve, reject) => {
      let buffer = ''
      const timer = setTimeout(() => finish(withOutput(fail('startup-timeout'))), remaining())
      function finish(error, value) {
        clearTimeout(timer)
        proc.stdout.off('data', read)
        proc.off('exit', exited)
        proc.off('error', errored)
        if (error) reject(error)
        else resolve(value)
      }
      function exited() {
        finish(withOutput(fail('startup-exit')))
      }
      function errored() {
        finish(withOutput(fail('java-unusable')))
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
    if (adapter && running() && !restricted()) return adapter
    if (starting) return starting
    if (pending()) {
      await registered()
      return ensure()
    }
    const blocked = restricted()
    if (blocked) throw new ProviderUnavailable('tianai', blocked)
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
    registered,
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
        if (child || state !== 'disabled') halt('disabled', 'disabled')
        return
      }
      if (state === 'disabled') state = 'sleeping'
      if (settings.sleep) scheduleIdle()
      else {
        clearIdle()
        if (!running() && !starting) ensure().catch(() => keepAlive())
      }
    },
    /** For good. Settles when the process is gone. */
    stop() {
      closed = true
      clearIdle()
      clearTimeout(keepAliveTimer)
      halt('disabled', 'shutdown')
      state = 'disabled'
      return ended
    },
    // A recovery attempt (the health monitor's automatic restart).
    async restart() {
      if (child) halt(settings.sleep ? 'sleeping' : 'error', 'restart')
      info.lastFailureAt = -Infinity
      info.recoveries.attempts++
      try {
        await ensure()
        info.recoveries.last = { at: now(), ok: true }
      } catch (err) {
        info.recoveries.last = { at: now(), ok: false, code: err?.code || info.lastError?.code || 'startup-failed' }
        throw err
      }
    },
    generate: type => use(async () => {
      const result = await (await ensure()).generate(type)
      info.lastGenerated = now()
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
      if (state === 'disabled') return { result: 'sleeping' }
      const blocked = restricted()
      if (blocked === 'environment-pending') return { result: 'starting', code: blocked }
      if (blocked) return { result: 'restricted', code: blocked }
      if (state === 'sleeping') return { result: 'sleeping' }
      if (state === 'starting' || state === 'stopping') return { result: 'starting' }
      if (state === 'error' || !adapter || !running()) return { result: 'unavailable', code: info.lastError?.code || 'not-running' }
      return use(() => adapter.probe(opts), false)
    },
    status() {
      prune()
      const env = where()
      return {
        state,
        support: supportState({ enabled: settings.enabled, environment: env, pending: pending(env), code: state === 'running' ? null : info.java?.code || (state === 'error' ? info.lastError?.code : null) }),
        environment: env,
        sleep: settings.sleep,
        idleMinutes: Math.round(settings.idleMs / 60_000),
        lastActivity: info.lastActivity,
        lastStart: info.lastStart,
        lastReady: info.lastReady,
        lastError: info.lastError,
        lastGenerated: info.lastGenerated,
        lastStop: info.lastStop,
        java: info.java || null,
        runtime: info.runtime,
        recoveries: { ...info.recoveries },
        outstanding: outstanding.size,
        memoryKb: child?.pid ? residentKb(child.pid) : null
      }
    }
  }
}
