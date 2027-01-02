// The unified rate limiting and resource protection engine
// (docs/rate-limiting.md). It knows operations, identities and resources,
// not HTTP or Electerm: login/captcha.js, login/second-factor.js and
// index.js call it before any expensive work.
//
// Admission is all-or-nothing and synchronous: every rule that applies to an
// operation (per client, per session, global, provider, shared parent
// budget) is checked first and only then recorded, with no await in
// between, so concurrent requests cannot oversubscribe a budget and one
// available budget never overrides an exhausted one. Concurrency permits are
// taken after the rate check; a wait for a global permit is bounded
// (limits/gate.js) and gives back the reservations of work that never ran.
import { performance } from 'node:perf_hooks'
import { stateCeilings } from './catalog.js'
import { createGate, createKeyedGate, LimitError } from './gate.js'
import { clientKey } from './identity.js'
import { CANCELLED, CONCURRENCY_LIMITED, LOCAL_OVERLOAD, RATE_LIMITED, RESOURCE_BUDGET_EXHAUSTED, httpAnswer } from './outcomes.js'
import { limitPolicy } from './policy.js'
import { createStats } from './stats.js'
import { SlidingWindow, WindowMap } from './window.js'

const SECOND = 1000
const MINUTE = 60_000
const HOUR = 3_600_000
const commercialProviders = ['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha']
const auditSpacing = 5 * MINUTE

// A rejection: never an exception, never a provider failure.
function rejection(outcome, reason, retryMs, operation, resource) {
  return { ok: false, outcome, reason, retryMs, operation, ...(resource ? { resource } : {}), ...httpAnswer(outcome, retryMs) }
}

export function createProtection({ env = {}, clock = () => performance.now(), loopDelay = () => 0, audit = () => {}, timers } = {}) {
  let policy = limitPolicy(env)
  const stats = createStats({ capacity: stateCeilings.recentEvents })
  const keyed = span => new WindowMap(stateCeilings.trackedClients, span)
  const windows = {
    'ip:issue': keyed(MINUTE),
    'ip:regenerate': keyed(MINUTE),
    'ip:verify': keyed(MINUTE),
    'ip:login': keyed(MINUTE),
    'ip:mfa': keyed(MINUTE),
    'ip:email': keyed(HOUR),
    'session:issue': new WindowMap(stateCeilings.trackedSessions, MINUTE),
    'session:verify': new WindowMap(stateCeilings.trackedSessions, MINUTE),
    'commercial': new WindowMap(commercialProviders.length, MINUTE)
  }
  const single = {
    'global:issue': new SlidingWindow(),
    'global:regenerate': new SlidingWindow(),
    'global:verify': new SlidingWindow(),
    'global:login': new SlidingWindow(),
    'global:mfa': new SlidingWindow(),
    'global:recovery': new SlidingWindow(),
    'global:email': new SlidingWindow(),
    'render': new SlidingWindow(),
    'tianai-verify': new SlidingWindow(),
    'health': new SlidingWindow(),
    ...Object.fromEntries(Object.keys(policy.resources).map(name => ['resource:' + name, new SlidingWindow()]))
  }
  const queue = () => Math.min(policy.queue.length, stateCeilings.queued)
  const waitMs = () => policy.queue.waitMs
  const gate = (name, limit, queued = true) => createGate(name, { limit, queue: queued ? queue : () => 0, waitMs, timers })
  const gates = {
    'generation': gate('generation', () => policy.concurrency.generation),
    'verification': gate('verification', () => policy.concurrency.verification),
    'login': gate('login', () => policy.concurrency.login, false),
    'render': gate('render', () => policy.render.concurrency),
    'tianai-verify': gate('tianai-verify', () => policy.tianaiVerify.concurrency),
    'health': gate('health', () => policy.health.concurrency, false),
    ...Object.fromEntries(Object.keys(policy.resources).map(name => ['resource:' + name, gate('resource:' + name, () => policy.resources[name].concurrency)])),
    ...Object.fromEntries(commercialProviders.map(name => ['commercial:' + name, gate('commercial:' + name, () => policy.commercialVerify.concurrency)]))
  }
  const perClient = {
    issue: createKeyedGate('ip:issue', { limit: () => policy.ip.issueConcurrency, capacity: stateCeilings.trackedClients }),
    verify: createKeyedGate('ip:verify', { limit: () => policy.ip.verifyConcurrency, capacity: stateCeilings.trackedClients }),
    login: createKeyedGate('ip:login', { limit: () => policy.ip.loginConcurrency, capacity: stateCeilings.trackedClients }),
    session: createKeyedGate('session:issue', { limit: () => 1, capacity: stateCeilings.trackedSessions })
  }
  const account = { failures: [], nextAt: 0 }
  let lastAudit = -Infinity

  const key = ip => clientKey(ip, policy.ipv6Prefix)
  const loopOverloaded = () => loopDelay() > policy.eventLoopLimitMs

  function note(now, result) {
    stats.rejected(now, result.operation, result.reason, result.outcome, result.resource)
    if (!policy.audit || now - lastAudit < auditSpacing) return
    lastAudit = now
    try {
      audit(result.outcome === LOCAL_OVERLOAD || result.reason === 'queue' ? 'resource-overload' : 'rate-limit-engaged')
    } catch { /* the audit log must never decide admission */ }
  }
  function refuse(now, outcome, reason, retryMs, operation, resource) {
    const result = rejection(outcome, reason, retryMs, operation, resource)
    note(now, result)
    return result
  }

  // A step: one window and its rule. A rule's limits are per second, per
  // minute and per hour; 0 is no limit on that span.
  function step(window, rule, cost, reason, outcome = RATE_LIMITED, resource) {
    return { window, rule, cost, reason, outcome, resource }
  }
  function client(name, id, now) {
    const map = windows[name]
    const found = map.get(id, now)
    return { window: found.window, touch: () => map.touch(found.key) }
  }
  // Check every step, then record all of them. Returns null when admitted,
  // or the first refusal (with the longest wait among its spans).
  function reserve(steps, now, operation) {
    for (const s of steps) {
      const { second = 0, minute = 0, hour = 0 } = s.rule
      const w = s.window.window || s.window
      w.prune(now, hour ? HOUR : MINUTE)
      let wait = 0
      if (second > 0) wait = Math.max(wait, w.wait(now, SECOND, second, s.cost))
      if (minute > 0) wait = Math.max(wait, w.wait(now, MINUTE, minute, s.cost))
      if (hour > 0) wait = Math.max(wait, w.wait(now, HOUR, hour, s.cost))
      if (wait > 0) return refuse(now, s.outcome, s.reason, wait, operation, s.resource)
    }
    const records = []
    for (const s of steps) {
      if (s.cost <= 0) continue
      const w = s.window.window || s.window
      w.add(now, s.cost)
      s.window.touch?.()
      records.push({ window: w, at: now, cost: s.cost, resource: s.resource })
    }
    return { records }
  }
  const refundAll = records => records.forEach(r => r.window.refund(r.at, r.cost))

  function renderSteps(resources) {
    const steps = []
    let units = 0
    for (const name of resources) {
      const spec = policy.resources[name]
      if (!spec) continue
      units += spec.weight
      steps.push(step(single['resource:' + name], spec.rate, 1, 'provider', RESOURCE_BUDGET_EXHAUSTED, name))
    }
    if (units) steps.push(step(single.render, policy.render.rate, units, 'render-budget', RESOURCE_BUDGET_EXHAUSTED))
    return { steps, units }
  }

  // Acquire a global permit, waiting in its bounded queue. Classified
  // LimitError on refusal.
  async function permit(name, signal) {
    return gates[name].acquire({ signal })
  }

  // CAPTCHA issuance (operation 'issue') or the regeneration of one part
  // ('regenerate'). `resources` are the local generations this request will
  // perform at once (eager parts); deferred and commercial parts render
  // nothing now. Resolves to a ticket or a rejection.
  // renewal: a commercial part whose verification expired or failed. This
  // server generates nothing for it, so it spends the regeneration budget
  // (per client and global) but not the budget of new local challenges:
  // with every provider enabled, all of them expire within one minute, and
  // the last ones could otherwise not be repeated in time.
  async function issue({ ip, session, resources = [], regenerate = false, renewal = false, signal } = {}) {
    const operation = regenerate ? 'regenerate' : 'issue'
    const now = clock()
    stats.received(now, operation)
    if (resources.length && loopOverloaded()) return refuse(now, LOCAL_OVERLOAD, 'overload', 5 * SECOND, operation)
    const id = key(ip)
    const held = []
    const releaseAll = () => held.splice(0).reverse().forEach(release => release())
    const ipPermit = perClient.issue.tryAcquire(id)
    if (!ipPermit) return refuse(now, CONCURRENCY_LIMITED, 'concurrency', SECOND, operation)
    held.push(ipPermit)
    if (session) {
      const sessionPermit = perClient.session.tryAcquire(session)
      if (!sessionPermit) {
        releaseAll()
        return refuse(now, CONCURRENCY_LIMITED, 'session', SECOND, operation)
      }
      held.push(sessionPermit)
    }
    const steps = regenerate
      ? [
          step(client('ip:regenerate', id, now), policy.ip.regenerate, 1, 'ip'),
          // Regeneration also spends the client's issuance minute budget,
          // as before v0.12.0 (one shared count of new challenges).
          ...(renewal
            ? []
            : [
                step(client('ip:issue', id, now), { minute: policy.ip.issue.minute }, 1, 'ip'),
                ...(session ? [step(client('session:issue', session, now), { minute: policy.session.issue.minute }, 1, 'session')] : [])
              ]),
          step(single['global:regenerate'], policy.global.regenerate, 1, 'global')
        ]
      : [
          step(client('ip:issue', id, now), policy.ip.issue, 1, 'ip'),
          ...(session ? [step(client('session:issue', session, now), policy.session.issue, 1, 'session')] : []),
          step(single['global:issue'], policy.global.issue, 1, 'global')
        ]
    const render = renderSteps(resources)
    const reserved = reserve([...steps, ...render.steps], now, operation)
    if (!reserved.records) {
      releaseAll()
      return reserved
    }
    try {
      held.push(await permit('generation', signal))
    } catch (e) {
      releaseAll()
      refundAll(reserved.records)
      const outcome = e instanceof LimitError ? e.outcome : CANCELLED
      return refuse(clock(), outcome, waitReason(outcome), e.retryMs || SECOND, operation)
    }
    stats.accepted(now, operation)
    // Reservations per resource that no generation has used yet.
    const unused = new Map()
    for (const record of reserved.records) {
      if (!record.resource) continue
      unused.set(record.resource, [...(unused.get(record.resource) || []), record])
    }
    const parent = reserved.records.find(r => r.window === single.render)
    let parentLeft = parent ? parent.cost : 0
    let released = false
    return {
      ok: true,
      // Wait for something that is not this request's own work (a service
      // another caller is starting) without holding its permits. The counts
      // stay; the permits are taken again before it goes on, or it is refused.
      async wait(fn) {
        releaseAll()
        await fn()
        if (released) return
        const again = [() => perClient.issue.tryAcquire(id), ...(session ? [() => perClient.session.tryAcquire(session)] : [])]
        for (const acquire of again) {
          const release = acquire()
          if (!release) {
            const refusal = refuse(clock(), CONCURRENCY_LIMITED, 'concurrency', SECOND, operation)
            releaseAll()
            throw new LimitError(refusal.outcome, refusal.reason, refusal.retryMs)
          }
          held.push(release)
        }
        held.push(await permit('generation', signal))
      },
      // Run one local generation of `resource` under its provider and shared
      // concurrency limits. A generation without a reservation from
      // admission (for example a fallback renderer chosen later) is admitted
      // now against the same budgets. The cost of a generation that ran,
      // successful or not, is never refunded.
      async render(resource, fn) {
        if (unused.get(resource)?.shift()) parentLeft -= policy.resources[resource]?.weight || 0
        else if (policy.resources[resource]) {
          const t = clock()
          const r = reserve(renderSteps([resource]).steps, t, operation)
          if (!r.records) throw new LimitError(r.outcome, r.reason, r.retryMs)
        }
        let releaseResource = null
        let releaseRender = null
        try {
          if (policy.resources[resource]) {
            releaseResource = await gates['resource:' + resource].acquire({ signal })
            releaseRender = await gates.render.acquire({ signal })
          }
          stats.generated(clock(), resource, 1)
          return await fn()
        } catch (e) {
          if (e instanceof LimitError) note(clock(), rejection(e.outcome, waitReason(e.outcome), e.retryMs, operation, resource))
          throw e
        } finally {
          releaseRender?.()
          releaseResource?.()
        }
      },
      // End of the request: permits back, unused reservations refunded.
      release() {
        if (released) return
        released = true
        releaseAll()
        for (const list of unused.values()) {
          for (const record of list) {
            record.window.refund(record.at, record.cost)
            const weight = policy.resources[record.resource]?.weight || 0
            if (parent && parentLeft >= weight && weight) {
              parent.window.refund(parent.at, weight)
              parentLeft -= weight
            }
          }
        }
        unused.clear()
      }
    }
  }

  // Verification of one CAPTCHA part (or a legacy whole proof). `resource`
  // is 'tianai', 'altcha', a commercial provider name, or null for local
  // answers checked in memory (character, slider).
  async function verify({ ip, session, resource = null, signal } = {}) {
    const operation = 'verify'
    const now = clock()
    stats.received(now, operation)
    const id = key(ip)
    const held = []
    const releaseAll = () => held.splice(0).reverse().forEach(release => release())
    const ipPermit = perClient.verify.tryAcquire(id)
    if (!ipPermit) return refuse(now, CONCURRENCY_LIMITED, 'concurrency', SECOND, operation)
    held.push(ipPermit)
    const commercial = commercialProviders.includes(resource)
    const statResource = commercial ? 'commercial' : resource
    const steps = [
      step(client('ip:verify', id, now), policy.ip.verify, 1, 'ip'),
      ...(session ? [step(client('session:verify', session, now), policy.session.verify, 1, 'session')] : []),
      step(single['global:verify'], policy.global.verify, 1, 'global'),
      ...(resource === 'tianai' ? [step(single['tianai-verify'], policy.tianaiVerify.rate, 1, 'provider', RESOURCE_BUDGET_EXHAUSTED, 'tianai')] : []),
      ...(commercial ? [step(client('commercial', resource, now), policy.commercialVerify.rate, 1, 'provider', RESOURCE_BUDGET_EXHAUSTED, 'commercial')] : [])
    ]
    const reserved = reserve(steps, now, operation)
    if (!reserved.records) {
      releaseAll()
      return reserved
    }
    try {
      held.push(await permit('verification', signal))
      if (resource === 'tianai') held.push(await permit('tianai-verify', signal))
      if (commercial) held.push(await permit('commercial:' + resource, signal))
    } catch (e) {
      releaseAll()
      refundAll(reserved.records)
      const outcome = e instanceof LimitError ? e.outcome : CANCELLED
      return refuse(clock(), outcome, waitReason(outcome), e.retryMs || SECOND, operation, statResource)
    }
    stats.accepted(now, operation)
    if (statResource) stats.verified(now, statResource)
    let released = false
    return {
      ok: true,
      release() {
        if (released) return
        released = true
        releaseAll()
      }
    }
  }

  // A password submission (beforePassword). Account protection is a
  // bounded backoff of the host's single account after failures that got
  // past the CAPTCHA; allowlisted addresses are exempt from it, never from
  // the per-client and global limits.
  // verified: the address is the visitor's own (trusted IP source). One such
  // visitor cannot make everybody wait: it adds only a part of the failures the
  // account needs, so that several have to fail, and its further ones count for
  // its own delay (limits/visitor-backoff.js) and ban alone.
  function login({ ip, allowlisted = false, verified = false } = {}) {
    const operation = 'login'
    const now = clock()
    stats.received(now, operation)
    if (policy.account.enabled && !allowlisted && account.nextAt > now) return refuse(now, RATE_LIMITED, 'account', account.nextAt - now, operation)
    const id = key(ip)
    const held = []
    const releaseAll = () => held.splice(0).reverse().forEach(release => release())
    const ipPermit = perClient.login.tryAcquire(id)
    if (!ipPermit) return refuse(now, CONCURRENCY_LIMITED, 'concurrency', SECOND, operation)
    held.push(ipPermit)
    const globalPermit = gates.login.tryAcquire()
    if (!globalPermit) {
      releaseAll()
      return refuse(now, CONCURRENCY_LIMITED, 'concurrency', SECOND, operation)
    }
    held.push(globalPermit)
    const reserved = reserve([
      step(client('ip:login', id, now), policy.ip.login, 1, 'ip'),
      step(single['global:login'], policy.global.login, 1, 'global')
    ], now, operation)
    if (!reserved.records) {
      releaseAll()
      return reserved
    }
    stats.accepted(now, operation)
    let finished = false
    return {
      ok: true,
      // failed: an actual 401; counted: the failure got past the CAPTCHA.
      finish({ failed = false, counted = true, succeeded = false } = {}) {
        if (finished) return
        finished = true
        releaseAll()
        const at = clock()
        if (succeeded) {
          account.failures.length = 0
          account.nextAt = 0
          return
        }
        if (!failed || !counted || allowlisted || !policy.account.enabled) return
        while (account.failures.length && account.failures[0].at <= at - policy.account.windowMs) account.failures.shift()
        const share = Math.max(1, Math.floor((policy.account.failures - 1) / 2))
        if (verified && account.failures.filter(f => f.id === id).length >= share) return
        account.failures.push({ at, id: verified ? id : null })
        if (account.failures.length > 200) account.failures.shift()
        const over = account.failures.length - policy.account.failures
        if (over >= 0) account.nextAt = Math.max(account.nextAt, at + Math.min(policy.account.maxDelayMs, SECOND * 2 ** Math.min(over, 20)))
      }
    }
  }

  // A second-factor code (TOTP, email code or recovery code).
  function mfa({ ip, recovery = false } = {}) {
    const operation = 'mfa'
    const now = clock()
    stats.received(now, operation)
    const result = reserve([
      step(client('ip:mfa', key(ip), now), policy.ip.mfa, 1, 'ip'),
      step(single['global:mfa'], policy.global.mfa, 1, 'global'),
      ...(recovery ? [step(single['global:recovery'], policy.global.recovery, 1, 'global')] : [])
    ], now, operation)
    if (!result.records) return result
    stats.accepted(now, operation)
    return { ok: true }
  }

  // Sending an email code.
  function email({ ip } = {}) {
    const operation = 'email'
    const now = clock()
    stats.received(now, operation)
    const result = reserve([
      step(client('ip:email', key(ip), now), { hour: policy.ip.emailPerHour }, 1, 'ip'),
      step(single['global:email'], { hour: policy.global.emailPerHour }, 1, 'global')
    ], now, operation)
    if (!result.records) return result
    stats.accepted(now, operation)
    return { ok: true }
  }

  // The health monitor's own protected budget. User traffic never spends
  // it. Returns a release function, or null when the budget or the
  // absolute ceiling refuses (the probe is then inconclusive).
  function health() {
    const now = clock()
    stats.received(now, 'health')
    const permitted = gates.health.tryAcquire()
    if (!permitted) return null
    if (loopOverloaded()) {
      permitted()
      return null
    }
    const result = reserve([step(single.health, policy.health.rate, 1, 'overload', LOCAL_OVERLOAD)], now, 'health')
    if (!result.records) {
      permitted()
      return null
    }
    stats.accepted(now, 'health')
    return permitted
  }

  // True while issuance is saturated: probe failures may then be caused by
  // this process, not the provider (captcha/health.js treats them as
  // inconclusive, never as an outage).
  function pressure() {
    const now = clock()
    const g = gates.generation
    if (g.active >= g.limit && g.queued > 0) return true
    if (loopOverloaded()) return true
    if (stats.recent(now, ['global', 'render-budget', 'provider', 'queue', 'overload'], 10 * SECOND) > 0) return true
    const issued = single['global:issue'].count(now, MINUTE)
    return policy.global.issue.minute > 0 && issued >= 0.8 * policy.global.issue.minute
  }

  function snapshot() {
    const now = clock()
    const use = (w, rule) => ({ lastSecond: w.count(now, SECOND), lastMinute: w.count(now, MINUTE), perSecond: rule.second || 0, perMinute: rule.minute || 0 })
    const gateView = g => ({ active: g.active, limit: g.limit, queued: g.queued })
    return {
      enabled: policy.enabled,
      scope: 'process',
      policy,
      utilization: {
        issue: use(single['global:issue'], policy.global.issue),
        regenerate: use(single['global:regenerate'], policy.global.regenerate),
        verify: use(single['global:verify'], policy.global.verify),
        login: use(single['global:login'], policy.global.login),
        render: use(single.render, policy.render.rate),
        resources: Object.fromEntries(Object.keys(policy.resources).map(name => [name, use(single['resource:' + name], policy.resources[name].rate)])),
        tianaiVerify: use(single['tianai-verify'], policy.tianaiVerify.rate),
        // Each provider has this budget to itself.
        commercialVerify: Object.fromEntries(commercialProviders.map(name => [name, use(client('commercial', name, now).window, policy.commercialVerify.rate)]))
      },
      concurrency: Object.fromEntries(Object.entries(gates).map(([name, g]) => [name, gateView(g)])),
      tracked: {
        clients: windows['ip:issue'].size,
        sessions: windows['session:issue'].size,
        capacity: { clients: stateCeilings.trackedClients, sessions: stateCeilings.trackedSessions }
      },
      account: { backoff: account.nextAt > now ? Math.ceil((account.nextAt - now) / 1000) : 0, recentFailures: account.failures.length },
      pressure: { saturated: pressure(), eventLoopDelayMs: Math.round(loopDelay()), eventLoopLimitMs: policy.eventLoopLimitMs },
      stats: stats.view(now)
    }
  }

  return {
    configure(next) {
      // Validated before anything changes: an invalid policy leaves the
      // active one (and every counter) as it was.
      policy = limitPolicy(next)
    },
    policy: () => policy,
    issue,
    verify,
    login,
    mfa,
    email,
    health,
    pressure,
    snapshot,
    // Counts a rejection decided outside the engine (the existing login
    // ban and global pause), so the statistics include it.
    noteRejection(operation, reason) {
      const now = clock()
      stats.received(now, operation)
      stats.rejected(now, operation, reason, RATE_LIMITED)
    }
  }
}

// The statistics reason for a refused wait on a concurrency permit.
function waitReason(outcome) {
  return outcome === CONCURRENCY_LIMITED || outcome === CANCELLED ? 'concurrency' : 'queue'
}
