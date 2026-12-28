// Independent, server-side health of each enabled CAPTCHA provider and of the
// fallback renderers (docs/architecture.md, "Availability and fallback").
//
// Only the monitor's own probes change a provider's state. A login request
// can at most ask for an earlier probe (signal), which is rate-limited and
// changes nothing by itself; a wrong answer, a rejected token or a refused
// widget is never a probe result. A provider is UNAVAILABLE only after
// `failures` consecutive conclusive probe failures and, where the monitor can
// recover it, after bounded recovery attempts failed. Probes that fail while
// this process is overloaded (which an attacker can cause) are inconclusive.
import { monitorEventLoopDelay } from 'node:perf_hooks'
import { cpus, loadavg } from 'node:os'

export const healthStates = Object.freeze(['DISABLED', 'UNKNOWN', 'HEALTHY', 'SLEEPING', 'STARTING', 'DEGRADED', 'UNAVAILABLE', 'RECOVERING', 'CONFIG_ERROR', 'RESTRICTED'])
// Probe results: ok, sleeping, starting, unavailable, config, rate-limited,
// restricted (the provider does not run in this environment, such as Tianai in
// a BaoTa-managed tree: no failure count, no recovery attempts),
// inconclusive (overload or an answer the monitor cannot interpret).
const results = new Set(['ok', 'sleeping', 'starting', 'unavailable', 'config', 'rate-limited', 'restricted', 'inconclusive'])
// What the monitor writes to the audit log, as "event:provider". The store
// (settings/store.js) accepts exactly these and the console has a text for
// each (settings/audit-text.js); a test compares the three. An entry names the
// provider only, never a visitor.
export const healthEvents = Object.freeze(['captcha-provider-unavailable', 'captcha-provider-restored', 'captcha-provider-config-error', 'captcha-provider-restricted', 'captcha-recovery-attempt', 'captcha-recovery-failed', 'captcha-failover-active', 'captcha-fallback-js-active', 'captcha-fallback-failed'])
export const healthEventProviders = Object.freeze(['tianai', 'image', 'slider', 'altcha', 'turnstile', 'hcaptcha', 'recaptcha', 'tencent', 'geetest', 'renderer:native', 'renderer:js'])
const signalSpacing = 10_000
const tickMs = 5_000
const maxConcurrent = 2

const on = value => ['1', 'true'].includes(value)
const int = (value, fallback, low, high) => {
  const n = Number.parseInt(value ?? fallback, 10)
  return Number.isInteger(n) ? Math.min(high, Math.max(low, n)) : fallback
}
// The availability settings, with their defaults (settings/schema.js) and
// ranges. Failover is off unless the administrator turns it on.
export function healthPolicy(env = {}) {
  return Object.freeze({
    monitor: env.CAPTCHA_HEALTH_MONITOR === undefined ? true : on(env.CAPTCHA_HEALTH_MONITOR),
    recovery: env.CAPTCHA_AUTO_RECOVERY === undefined ? true : on(env.CAPTCHA_AUTO_RECOVERY),
    failover: on(env.CAPTCHA_FAILOVER),
    intervalMs: int(env.CAPTCHA_HEALTH_INTERVAL_SECONDS, 60, 15, 3600) * 1000,
    timeoutMs: int(env.CAPTCHA_HEALTH_TIMEOUT_SECONDS, 10, 2, 60) * 1000,
    attempts: int(env.CAPTCHA_RECOVERY_ATTEMPTS, 3, 0, 10),
    cooldownMs: int(env.CAPTCHA_RECOVERY_COOLDOWN_SECONDS, 300, 30, 86400) * 1000,
    failures: int(env.CAPTCHA_FAILURE_THRESHOLD, 3, 2, 10),
    successes: int(env.CAPTCHA_RECOVERY_THRESHOLD, 3, 2, 20)
  })
}

// Local overload: a saturated event loop or a load average far above the
// CPU count. A timeout then says nothing about the provider.
export function createOverloadDetector() {
  const delay = monitorEventLoopDelay({ resolution: 20 })
  delay.enable()
  let last = { at: 0, value: false }
  return Object.assign(() => {
    const now = Date.now()
    if (now - last.at < 1000) return last.value
    const p99 = delay.percentile(99) / 1e6
    delay.reset()
    last = { at: now, p99, value: p99 > 250 || loadavg()[0] > Math.max(1, cpus().length) * 3 }
    return last.value
  }, {
    stop: () => delay.disable(),
    // The event loop's p99 delay (ms) over about the last second.
    delayMs() {
      if (Date.now() - last.at >= 1000) this()
      return last.p99 || 0
    }
  })
}

/**
 * providers(): [{ id, probe({ timeoutMs, signal }) -> { result, code }, recover?(), commercial? }]
 * policy(): healthPolicy of the active settings. audit(event, detail): bounded audit sink.
 * pressure(): true while login issuance is saturated (treated as overload).
 * admit(): the probes' own protected budget (limits/engine.js health()); a
 * release function, or null to skip this probe until a later tick.
 */
export function createHealthMonitor({ providers, policy, audit = () => {}, overloaded = () => false, pressure = () => false, admit = () => () => {}, now = Date.now, timers = { setInterval, clearInterval } } = {}) {
  const status = new Map()
  const noted = new Map()
  let running = 0
  let timer = null
  const entry = (id) => {
    if (!status.has(id)) status.set(id, { state: 'UNKNOWN', since: now(), failures: 0, successes: 0, attempts: 0, windowStart: 0, nextAt: 0, inflight: false, signalAt: -Infinity })
    return status.get(id)
  }
  const move = (id, s, state, code) => {
    if (s.state === state && s.code === code) return
    const from = s.state
    s.state = state
    s.code = code
    s.since = now()
    // A confirmed outage stays confirmed (failover continues) until the
    // recovery threshold of healthy probes: no flapping on one good answer.
    if (state === 'UNAVAILABLE') s.confirmed = true
    if (state === 'HEALTHY') s.confirmed = false
    if (state === 'UNAVAILABLE') audit('captcha-provider-unavailable', { provider: id, code })
    else if (from === 'UNAVAILABLE' || from === 'RECOVERING') {
      if (state === 'HEALTHY') audit('captcha-provider-restored', { provider: id })
    }
    if (state === 'CONFIG_ERROR' && from !== 'CONFIG_ERROR') audit('captcha-provider-config-error', { provider: id, code })
    // Once when a restriction begins and once when it is over, whatever its
    // reason changes to in between.
    if (state === 'RESTRICTED' && from !== 'RESTRICTED') audit('captcha-provider-restricted', { provider: id, code })
    if (from === 'RESTRICTED' && ['HEALTHY', 'SLEEPING'].includes(state)) audit('captcha-provider-restored', { provider: id })
  }
  async function recover(id, s, provider, p) {
    const t = now()
    if (t - s.windowStart >= p.cooldownMs) {
      s.windowStart = t
      s.attempts = 0
    }
    if (!provider.recover || !p.recovery || s.attempts >= p.attempts) return false
    s.attempts++
    s.lastRecoveryAttempt = t
    move(id, s, 'RECOVERING', s.code)
    audit('captcha-recovery-attempt', { provider: id, attempt: s.attempts })
    try {
      await provider.recover()
      s.lastRecovery = now()
      // Confirmed only by later probes.
      s.nextAt = now() + 2000
      return true
    } catch (e) {
      audit('captcha-recovery-failed', { provider: id, code: String(e?.code || 'recovery-failed').slice(0, 40) })
      return false
    }
  }
  function apply(id, s, provider, p, { result, code }) {
    const t = now()
    s.lastCheck = t
    if (!results.has(result)) result = 'inconclusive'
    if (result === 'ok') {
      s.lastOk = t
      s.failures = 0
      s.successes++
      if (['UNAVAILABLE', 'RECOVERING'].includes(s.state) && s.successes < p.successes) return move(id, s, 'RECOVERING', undefined)
      return move(id, s, 'HEALTHY', undefined)
    }
    s.successes = 0
    if (result === 'sleeping') return move(id, s, ['UNAVAILABLE', 'RECOVERING'].includes(s.state) ? s.state : 'SLEEPING', code)
    if (result === 'starting') return move(id, s, ['UNAVAILABLE', 'RECOVERING'].includes(s.state) ? s.state : 'STARTING', code)
    if (result === 'config') {
      s.failures = 0
      return move(id, s, 'CONFIG_ERROR', code)
    }
    if (result === 'restricted') {
      s.failures = 0
      return move(id, s, 'RESTRICTED', code)
    }
    if (result === 'rate-limited') return move(id, s, s.state === 'UNAVAILABLE' ? 'UNAVAILABLE' : 'DEGRADED', code)
    if (result === 'inconclusive') return move(id, s, s.state === 'HEALTHY' ? 'DEGRADED' : s.state, code || 'inconclusive')
    s.failures++
    s.lastFailure = t
    if (s.failures < p.failures && s.state !== 'UNAVAILABLE') return move(id, s, 'DEGRADED', code)
    return 'confirm'
  }
  async function check(provider, p, release) {
    const s = entry(provider.id)
    s.inflight = true
    running++
    try {
      let outcome
      try {
        const controller = new AbortController()
        let timeout
        const limit = new Promise((resolve) => {
          timeout = setTimeout(() => {
            controller.abort()
            resolve({ result: 'unavailable', code: 'timeout' })
          }, p.timeoutMs)
          timeout.unref?.()
        })
        outcome = await Promise.race([Promise.resolve(provider.probe({ timeoutMs: p.timeoutMs, signal: controller.signal })), limit])
        clearTimeout(timeout)
      } catch (e) {
        outcome = { result: 'unavailable', code: String(e?.code || 'probe-error').slice(0, 40) }
      }
      if (outcome?.result === 'unavailable' && (overloaded() || pressure())) outcome = { result: 'inconclusive', code: 'local-overload' }
      if (apply(provider.id, s, provider, p, outcome || {}) === 'confirm') {
        if (!(await recover(provider.id, s, provider, p))) move(provider.id, s, 'UNAVAILABLE', outcome.code)
      }
    } finally {
      release()
      s.inflight = false
      running--
      const interval = provider.commercial ? Math.max(p.intervalMs, 300_000) : p.intervalMs
      s.nextAt = Math.max(s.nextAt, now() + (['DEGRADED', 'RECOVERING', 'STARTING'].includes(s.state) ? Math.min(interval, 15_000) : interval))
    }
  }
  // Starts the probes that are due; resolves when they finish.
  function tick() {
    const p = policy()
    const jobs = []
    const list = providers()
    const ids = new Set(list.map(x => x.id))
    for (const id of status.keys()) if (!ids.has(id)) status.delete(id)
    if (!p.monitor) {
      for (const { id } of list) move(id, entry(id), 'UNKNOWN', 'not-monitored')
      return Promise.resolve()
    }
    for (const provider of list) {
      const s = entry(provider.id)
      // Commercial providers are probed only for failover: their checks call
      // the vendor's verification API and may count against a quota.
      if (provider.commercial && !p.failover) {
        move(provider.id, s, 'UNKNOWN', 'not-probed')
        continue
      }
      if (!provider.probe) {
        move(provider.id, s, 'UNKNOWN', 'no-health-signal')
        continue
      }
      if (s.inflight || s.nextAt > now() || running >= maxConcurrent) continue
      // A probe refused by its budget is not a provider failure: it waits.
      const release = admit()
      if (!release) continue
      jobs.push(check(provider, p, release))
    }
    return Promise.all(jobs)
  }
  return {
    start() {
      if (timer) return
      tick()
      timer = timers.setInterval(tick, tickMs)
      timer.unref?.()
    },
    stop() {
      if (timer) timers.clearInterval(timer)
      timer = null
    },
    tick,
    // An earlier probe, no sooner than every signalSpacing per provider.
    signal(id) {
      const s = status.get(id)
      if (!s || now() - s.signalAt < signalSpacing) return
      s.signalAt = now()
      s.nextAt = Math.min(s.nextAt, Math.max(now(), (s.lastCheck || 0) + signalSpacing))
    },
    state: id => status.get(id)?.state || 'UNKNOWN',
    // A fallback challenge was issued (renderer 'native' or 'js'), or none
    // could be (null). Audited at most once per provider and outcome per 10 min.
    noteFallback(id, renderer) {
      const key = id + ':' + renderer
      const t = now()
      if (t - (noted.get(key) || -Infinity) < 600_000) return
      if (noted.size > 64) noted.clear()
      noted.set(key, t)
      audit(renderer === null ? 'captcha-fallback-failed' : renderer === 'js' ? 'captcha-fallback-js-active' : 'captcha-failover-active', { provider: id })
    },
    // Failover for one provider: authorized, monitored and confirmed down.
    failoverActive(id) {
      const p = policy()
      const s = status.get(id)
      return !!(p.monitor && p.failover && s && (s.state === 'UNAVAILABLE' || s.state === 'RESTRICTED' || (s.state === 'RECOVERING' && s.confirmed)))
    },
    // The first healthy fallback renderer: the native character renderer,
    // then the pure JavaScript one. None: fail closed.
    fallbackRenderer() {
      if (status.get('image')?.state === 'HEALTHY' || status.get('renderer:native')?.state === 'HEALTHY') return 'native'
      if (status.get('renderer:js')?.state === 'HEALTHY') return 'js'
      return null
    },
    snapshot() {
      const p = policy()
      return Object.fromEntries([...status].map(([id, s]) => [id, {
        state: s.state,
        since: s.since,
        code: s.code || null,
        lastCheck: s.lastCheck || null,
        lastOk: s.lastOk || null,
        lastFailure: s.lastFailure || null,
        lastRecovery: s.lastRecovery || null,
        recoveryAttempts: s.attempts,
        failover: !!(p.monitor && p.failover && (s.state === 'UNAVAILABLE' || s.state === 'RESTRICTED' || (s.state === 'RECOVERING' && s.confirmed)))
      }]))
    }
  }
}
