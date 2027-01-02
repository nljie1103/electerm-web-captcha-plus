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
//
// Tencent and GeeTest have no documented check of a verification without a
// visitor's proof. For them the monitor knows one thing: whether this server
// gets an answer from the verification interface (REACHABLE, never HEALTHY).
// Replacing them is a choice of its own (CAPTCHA_FAILOVER_REACHABILITY). Not
// observable here, and no reason for a fallback: a widget that fails in the
// browser only, and a verification that fails while its server answers.
import { monitorEventLoopDelay } from 'node:perf_hooks'
import { cpus, loadavg } from 'node:os'

export const healthStates = Object.freeze(['DISABLED', 'UNKNOWN', 'HEALTHY', 'REACHABLE', 'SLEEPING', 'STARTING', 'DEGRADED', 'UNAVAILABLE', 'RECOVERING', 'CONFIG_ERROR', 'RESTRICTED'])
// Probe results: ok, reachable (an answer, which proves no more), sleeping, starting, unavailable, config, rate-limited,
// restricted (the provider does not run in this environment, such as Tianai in
// a BaoTa-managed tree: no failure count, no recovery attempts),
// inconclusive (overload or an answer the monitor cannot interpret).
const results = new Set(['ok', 'reachable', 'sleeping', 'starting', 'unavailable', 'config', 'rate-limited', 'restricted', 'inconclusive'])
// What the monitor writes to the audit log, as "event:provider". The store
// (settings/store.js) accepts exactly these and the console has a text for
// each (settings/audit-text.js); a test compares the three. An entry names the
// provider only, never a visitor.
export const healthEvents = Object.freeze(['captcha-provider-unavailable', 'captcha-provider-restored', 'captcha-provider-config-error', 'captcha-provider-restricted', 'captcha-recovery-attempt', 'captcha-recovery-failed', 'captcha-failover-active', 'captcha-fallback-js-active', 'captcha-fallback-failed', 'captcha-failover-suspended'])
export const healthEventProviders = Object.freeze(['tianai', 'image', 'slider', 'altcha', 'turnstile', 'hcaptcha', 'recaptcha', 'tencent', 'geetest', 'renderer:native', 'renderer:js'])
const signalSpacing = 10_000
const tickMs = 5_000
const maxConcurrent = 2
export const reachabilityOnly = Object.freeze(['tencent', 'geetest'])
// Requests of the monitor to one vendor's verification interface, whatever the
// reason (observation, a failure, a recovery, a sign-in that asked). observeMs is
// the average in the long run, not a minimum: up to `burst` of them may come
// early, so that an outage and its end are settled within minutes. The minimum
// between two of them is followMs.
// After "too many requests" it waits observeMs, doubled each time up to an hour.
// Assessments that may be billed have less: about 4,500 in a month of 31 days.
export const probeBudget = Object.freeze({
  followMs: 60_000,
  maxWaitMs: 3_600_000,
  standard: Object.freeze({ observeMs: 300_000, burst: 8 }),
  chargeable: Object.freeze({ observeMs: 600_000, burst: 6 })
})
// A commercial CAPTCHA is replaced for so long after the last failed probe and no
// longer, whatever interval is set. Nothing else counts as evidence of an outage:
// not an answer that proves nothing, not "too many requests", not a failure while
// this process is overloaded, and not a good answer. The services on this machine
// are checked at the interval itself and have at least three of them.
export const evidenceMs = 1_800_000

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
    // Tencent and GeeTest as well; an earlier choice never included them.
    failoverReachability: on(env.CAPTCHA_FAILOVER) && on(env.CAPTCHA_FAILOVER_REACHABILITY),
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
 * providers(): [{ id, probe({ timeoutMs, signal }) -> { result, code }, recover?(), commercial?, chargeable?, settings? }]
 *   settings names what the provider is configured with: a result for other
 *   settings is dropped, and so is everything known under them.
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
  // When the vendors were asked; kept when settings or states change.
  const asked = new Map()
  const entry = (id) => {
    if (!status.has(id)) status.set(id, { state: 'UNKNOWN', since: now(), failures: 0, successes: 0, attempts: 0, windowStart: 0, nextAt: 0, inflight: false, signalAt: -Infinity, limited: 0, notBefore: 0 })
    return status.get(id)
  }
  // Nothing known any more: other settings, or no longer watched.
  const forget = (s) => {
    Object.assign(s, { failures: 0, successes: 0, confirmed: false, limited: 0, lastResult: null, evidenceAt: 0, failedAt: 0 })
  }
  const budgetOf = provider => provider.chargeable ? probeBudget.chargeable : probeBudget.standard
  // What is left of a vendor's budget now, and when it was last asked.
  const left = (provider) => {
    const { observeMs, burst } = budgetOf(provider)
    const spent = asked.get(provider.id)
    return spent ? { last: spent.last, count: Math.min(burst, spent.count + (now() - spent.last) / observeMs) } : { last: -Infinity, count: burst }
  }
  const affordable = (provider) => {
    const { last, count } = left(provider)
    return now() - last >= probeBudget.followMs && count > 0.999
  }
  const spend = provider => asked.set(provider.id, { last: now(), count: left(provider).count - 1 })
  const mayReplace = (id, p) => p.failover && (!reachabilityOnly.includes(id) || p.failoverReachability)
  const current = s => s.commercial
    ? now() - (s.failedAt || 0) <= evidenceMs
    : now() - (s.evidenceAt || 0) <= Math.max(evidenceMs, 3 * policy().intervalMs)
  const move = (id, s, state, code) => {
    if (s.state === state && s.code === code) return
    const from = s.state
    s.state = state
    s.code = code
    s.since = now()
    // A confirmed outage stays confirmed (failover continues) until the
    // recovery threshold of healthy probes: no flapping on one good answer.
    const known = s.confirmed
    if (state === 'UNAVAILABLE') s.confirmed = true
    const fine = ['HEALTHY', 'REACHABLE'].includes(state)
    if (fine) s.confirmed = false
    if (state === 'UNAVAILABLE') {
      if (!known) audit('captcha-provider-unavailable', { provider: id, code })
    } else if (from === 'UNAVAILABLE' || from === 'RECOVERING') {
      if (fine) audit('captcha-provider-restored', { provider: id })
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
  // An outage that is too old to stand: the original CAPTCHA is back, and only as
  // many new failures as for any other outage replace it again.
  function expire(id, s, p) {
    if (!s.confirmed || current(s)) return
    forget(s)
    move(id, s, 'UNKNOWN', 'stale-evidence')
    if (mayReplace(id, p)) audit('captcha-failover-suspended', { provider: id })
  }
  function apply(id, s, provider, p, { result, code }) {
    const t = now()
    // The time may have run out while this probe was under way.
    if (s.commercial) expire(id, s, p)
    s.lastCheck = t
    if (!results.has(result)) result = 'inconclusive'
    s.lastResult = result
    s.limited = result === 'rate-limited' ? s.limited + 1 : 0
    const stale = (s.commercial ? s.failedAt : s.evidenceAt) && !current(s)
    if (['ok', 'reachable', 'unavailable', 'restricted'].includes(result)) s.evidenceAt = t
    if (result === 'unavailable') s.failedAt = t
    if (result === 'ok' || result === 'reachable') {
      if (result === 'ok') s.lastOk = t
      s.failures = 0
      s.successes++
      if (['UNAVAILABLE', 'RECOVERING'].includes(s.state) && s.successes < p.successes) return move(id, s, 'RECOVERING', undefined)
      return move(id, s, result === 'ok' ? 'HEALTHY' : 'REACHABLE', undefined)
    }
    s.successes = 0
    if (result === 'sleeping') return move(id, s, ['UNAVAILABLE', 'RECOVERING'].includes(s.state) ? s.state : 'SLEEPING', code)
    if (result === 'starting') return move(id, s, ['UNAVAILABLE', 'RECOVERING'].includes(s.state) ? s.state : 'STARTING', code)
    if (result === 'config') {
      s.failures = 0
      s.confirmed = false
      return move(id, s, 'CONFIG_ERROR', code)
    }
    if (result === 'restricted') {
      s.failures = 0
      return move(id, s, 'RESTRICTED', code)
    }
    // Neither ends an outage nor begins one: only conclusive results do.
    if (result === 'rate-limited') return move(id, s, s.confirmed ? s.state : 'DEGRADED', code)
    if (result === 'inconclusive') return move(id, s, ['HEALTHY', 'REACHABLE'].includes(s.state) ? 'DEGRADED' : s.state, code || 'inconclusive')
    s.failures = stale ? 1 : s.failures + 1
    s.lastFailure = t
    // Not reached is weaker evidence than a failed check: never fewer than three.
    const needed = reachabilityOnly.includes(id) ? Math.max(3, p.failures) : p.failures
    if (s.failures < needed && !(s.confirmed && !stale)) return move(id, s, 'DEGRADED', code)
    return 'confirm'
  }
  function schedule(provider, s, p) {
    const follow = ['DEGRADED', 'RECOVERING', 'STARTING'].includes(s.state)
    if (!provider.commercial) s.nextAt = Math.max(s.nextAt, now() + (follow ? Math.min(p.intervalMs, 15_000) : p.intervalMs))
    else {
      const observe = Math.max(p.intervalMs, budgetOf(provider).observeMs)
      if (s.limited) s.notBefore = now() + Math.min(probeBudget.maxWaitMs, observe * 2 ** (s.limited - 1))
      // A failure or a recovery that is not settled is followed up sooner.
      s.nextAt = Math.max(s.notBefore, now() + (follow && (s.failures || s.successes) ? probeBudget.followMs : observe))
    }
  }
  async function check(provider, p, release) {
    const s = entry(provider.id)
    s.inflight = true
    running++
    if (provider.commercial) spend(provider)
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
      // Meanwhile other settings were saved, or nobody asks any more.
      if (status.get(provider.id) !== s || s.settings !== provider.settings || s.unwatched) return
      if (outcome?.result === 'unavailable' && (overloaded() || pressure())) outcome = { result: 'inconclusive', code: 'local-overload' }
      if (apply(provider.id, s, provider, p, outcome || {}) === 'confirm') {
        if (!(await recover(provider.id, s, provider, p))) move(provider.id, s, 'UNAVAILABLE', outcome.code)
      }
    } finally {
      release()
      s.inflight = false
      running--
      if (s.settings === provider.settings) schedule(provider, s, p)
    }
  }
  // Brings the states in line with the settings in force, without a probe.
  function sync() {
    const p = policy()
    const list = providers()
    const ids = new Set(list.map(x => x.id))
    for (const id of status.keys()) if (!ids.has(id)) status.delete(id)
    for (const provider of list) {
      const { id } = provider
      const s = entry(id)
      s.commercial = !!provider.commercial
      if (s.settings !== provider.settings) {
        forget(s)
        Object.assign(s, { settings: provider.settings, nextAt: 0, notBefore: 0 })
        move(id, s, 'UNKNOWN', 'not-probed')
      }
      // Commercial providers are probed only for failover: their checks call
      // the vendor's verification API and may count against a quota.
      const why = !p.monitor ? 'not-monitored' : provider.commercial && !mayReplace(id, p) ? 'not-probed' : !provider.probe ? 'no-health-signal' : null
      s.unwatched = !!why
      if (why) {
        forget(s)
        move(id, s, 'UNKNOWN', why)
      } else expire(id, s, p)
    }
    return list
  }
  // Starts the probes that are due; resolves when they finish.
  function tick() {
    const p = policy()
    const jobs = []
    const list = sync()
    for (const provider of list) {
      const s = entry(provider.id)
      if (s.unwatched) continue
      if (s.inflight || s.nextAt > now() || running >= maxConcurrent) continue
      if (provider.commercial && !affordable(provider)) continue
      // A probe refused by its budget is not a provider failure: it waits.
      const release = admit()
      if (!release) continue
      jobs.push(check(provider, p, release))
    }
    return Promise.all(jobs)
  }
  // A confirmed outage or restriction with evidence that is not too old at this
  // very moment: asked for every challenge, whenever the last tick was.
  const replaced = s => (s.state === 'UNAVAILABLE' || s.state === 'RESTRICTED' || (s.state === 'RECOVERING' && !!s.confirmed)) && current(s)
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
    sync,
    // An earlier probe, no sooner than every signalSpacing per provider, within
    // a vendor's budget, and not while it asks for patience.
    signal(id) {
      const s = status.get(id)
      if (!s || now() - s.signalAt < signalSpacing) return
      s.signalAt = now()
      s.nextAt = Math.min(s.nextAt, Math.max(now(), s.notBefore, (s.lastCheck || 0) + signalSpacing))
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
      return !!(p.monitor && mayReplace(id, p) && s && replaced(s))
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
        lastResult: s.lastResult || null,
        failover: !!(p.monitor && mayReplace(id, p) && replaced(s))
      }]))
    }
  }
}
