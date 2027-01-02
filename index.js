import { fileURLToPath } from 'node:url'
import { mountClientFiles, readClientFiles } from './login/client-files.js'
import { createLoginMfa } from './login/engine.js'
import { createSessionRegister, factorsOf } from './login/sessions.js'
import { createVisitorBudget } from './login/visitor-budget.js'
import { sessionBinding } from './host-compat.js'
import { hostFacts } from './host-guard.js'
import { readManagedSettings } from './settings/managed-settings.js'
import { mountSettings } from './settings/routes.js'
import { auditEvent, openSecurityStore } from './settings/store.js'
import { existsSync } from 'node:fs'
import { findJava, jar } from './runtime/java.js'
import { createManagedTianai } from './runtime/managed-tianai.js'
import { currentEnvironment, environmentBlock } from './runtime/environment.js'
import { installGracefulStop } from './runtime/graceful-stop.js'
import { addressOf, createInstanceWatch, createTurn } from './runtime/instances.js'
import { resolve } from 'node:path'
import { createLoginGuard, loginGuardPolicy } from './settings/login-guard.js'
import { endDueChange, restorable, watchCaptchaChange } from './settings/captcha-change.js'
import { addressKind } from './settings/address-kind.js'
import { followStore } from './settings/follow-store.js'
import { createIpSource, createIpWhitelist } from './settings/ip-whitelist.js'
import { createHealthMonitor, createOverloadDetector, healthEventProviders, healthPolicy, reachabilityOnly } from './captcha/health.js'
import { healthProviders } from './captcha/health-probes.js'
import { expectedHostnames, createHostnameLog } from './captcha/hostnames.js'
import { cloudTypes } from './captcha/configuration.js'
import { diagnose } from './captcha/diagnosis.js'
import { createOutcomeLog } from './captcha/outcomes.js'
import { createTianai } from './captcha/tianai.js'
import { tianaiTypes } from './captcha/tianai-policy.js'
import { parseCaptchaTypes } from './captcha/types.js'
import { logFailure } from './failure-log.js'
import { createProtection } from './limits/engine.js'
import { createSessionKeys } from './limits/identity.js'
import { limitPolicy } from './limits/policy.js'
import { startLimitStatus, writeLimitStatus } from './limits/status-file.js'

const cookie = 'electerm_captcha_extension'
// The browser session: a value this process issued (limits/identity.js), so
// a client cannot pick its own per-session counters. Anything else counts
// as no session; the browser is then issued a fresh one.
const cookieValue = req => (req.headers.cookie || '').split(';').map(x => x.trim()).find(x => x.startsWith(cookie + '='))?.slice(cookie.length + 1)
// The managed runtime's settings for a policy (settings/schema.js defaults).
function tianaiRuntimeSettings(env) {
  const minutes = Number.parseInt(env.TIANAI_IDLE_MINUTES || '15', 10)
  return {
    enabled: (env.CAPTCHA_TYPE || '').split(',').includes('tianai'),
    sleep: env.TIANAI_IDLE_SLEEP !== '0',
    idleMs: Math.min(120, Math.max(5, Number.isInteger(minutes) ? minutes : 15)) * 60_000,
    types: String(env.TIANAI_TYPE || 'SLIDER').split(',').filter(t => tianaiTypes.includes(t))
  }
}

export function createExtension(env = process.env, options) {
  const bootstrap = { ...env }
  if (env === process.env && ['1', 'true'].includes(bootstrap.ENABLE_AUTH) && !bootstrap.CAPTCHA_SETTINGS_DIR) {
    bootstrap.CAPTCHA_SETTINGS_DIR = resolve(bootstrap.DB_PATH || 'data', 'captcha-plus')
  }
  // The login page's built files, read once; a missing build stops the start.
  let built = null
  const clientFiles = () => built ??= readClientFiles()
  const external = !!(bootstrap.TIANAI_URL || bootstrap.TIANAI_TOKEN)
  const local = !external && !options?.tianaiProvider ? options?.managedTianai || createManagedTianai() : null
  options = { ...options, ...(local ? { tianaiProvider: local } : {}) }
  const managed = readManagedSettings(bootstrap, options)
  const securityState = options?.securityState || {}
  const sessions = securityState.sessionKeys ??= createSessionKeys()
  const browserKey = (req) => {
    const value = cookieValue(req)
    return sessions.valid(value) ? value : undefined
  }
  // An external Tianai service is probed through its own adapter, rebuilt
  // when the subtypes change.
  let externalAdapter = null
  const externalTianai = (env) => {
    if (!external) return null
    if (!externalAdapter || externalAdapter.types !== env.TIANAI_TYPE) {
      try {
        externalAdapter = { types: env.TIANAI_TYPE, adapter: createTianai(env) }
      } catch { externalAdapter = { types: env.TIANAI_TYPE, adapter: null } }
    }
    return externalAdapter.adapter
  }
  // One monitor for the process: it outlives policy changes and reads the
  // active policy on every tick (current is set below, before it starts).
  const overload = createOverloadDetector()
  // The rate limiting and resource protection engine: one per process, its
  // counters kept across policy changes (docs/rate-limiting.md).
  const protection = securityState.protection ??= createProtection({
    env: managed.env,
    loopDelay: () => overload.delayMs(),
    audit: event => audit(event)
  })
  const health = createHealthMonitor({
    policy: () => healthPolicy(current.env),
    providers: () => healthProviders(current.env, { tianai: local || (options.tianaiProvider?.probe ? options.tianaiProvider : null) || externalTianai(current.env), failover: healthPolicy(current.env).failover, request: options.vendorRequest }),
    audit: (event, detail) => {
      if (!healthEventProviders.includes(detail?.provider)) return
      try {
        audit(event + ':' + detail.provider)
      } catch (e) { logFailure('settings', 'audit-write-failed', e) }
    },
    overloaded: overload,
    // Issuance near its global budget: probe failures may be self-inflicted.
    pressure: () => protection.pressure(),
    // Probes have their own budget; user traffic never spends it.
    admit: () => protection.health()
  })
  const ipSource = createIpSource(bootstrap)
  // Hostnames the vendors confirmed or that were refused, for the console.
  const hostnameLog = createHostnameLog()
  // What became of the commercial CAPTCHAs, for the console and the terminal.
  const outcomeLog = createOutcomeLog(options.now)
  // Verified visitor address for per-client limits; behind an unrepaired
  // reverse proxy every visitor shares the proxy's peer address.
  const clientKey = req => ipSource.resolve(req) || req.socket?.remoteAddress
  // Audit entries from the sign-in path are written after the current turn
  // of the event loop, all those of one turn in one transaction: each write
  // waits for the disk (about 1.4 ms on ext4, tools/bench/login-path.js), so
  // a burst of attempts no longer stalls every connection once per attempt.
  // An unknown event is refused at once, as before.
  let auditQueue = []
  let auditsLost = 0
  const flushAudit = () => {
    const entries = auditQueue
    auditQueue = []
    try {
      const store = openSecurityStore(bootstrap.CAPTCHA_SETTINGS_DIR)
      try {
        store.recordAudits(entries, store.read().revision)
      } finally { store.close() }
    } catch (e) {
      auditsLost += entries.length
      logFailure('settings', 'audit-write-failed', e)
    }
  }
  const audit = (event) => {
    if (managed.revision === null) return
    if (!auditEvent(event)) throw new TypeError('Invalid audit event')
    if (!auditQueue.length) setImmediate(flushAudit)
    auditQueue.push({ event, at: Date.now() })
    // A long burst is written in bounded transactions.
    if (auditQueue.length >= 256) flushAudit()
  }
  const guard = createLoginGuard(managed.env, { audit })
  const budget = createVisitorBudget({ password: bootstrap.SERVER_PASS, source: ipSource, hostFacts: options.hostFacts || hostFacts, prefix: () => protection.policy().ipv6Prefix, clock: options.now })
  // The sessions the host issued in this process, and what they showed.
  const signedIn = createSessionRegister({
    signOut: options.signOut,
    onResult({ ended, failed }) {
      if (ended) audit('sessions-ended')
      if (failed) audit('session-end-failed')
    }
  })
  const acting = (req, policy, shown = {}) => {
    const factors = factorsOf(policy.env)
    return { id: sessionBinding(req), address: ipSource.resolve(req), factors: Object.fromEntries(Object.entries(factors).filter(([name]) => shown[name])) }
  }
  const prepare = (effective, revision) => {
    loginGuardPolicy(effective)
    limitPolicy(effective)
    const consumeRecoveryCode = revision === null
      ? options?.consumeRecoveryCode
      : (code, secret) => {
          const store = openSecurityStore(bootstrap.CAPTCHA_SETTINGS_DIR)
          try {
            if (store.read().revision !== revision) return false
            return store.consumeRecoveryCode(secret, code)
          } finally { store.close() }
        }
    const consumeTotpStep = revision === null
      ? options?.consumeTotpStep
      : (secret, step) => {
          const store = openSecurityStore(bootstrap.CAPTCHA_SETTINGS_DIR)
          try {
            if (store.read().revision !== revision) return false
            return store.consumeTotpStep(secret, step)
          } finally { store.close() }
        }
    const mfa = createLoginMfa(effective, { ...options, securityState, consumeRecoveryCode, consumeTotpStep, clientKey, health, hostnameLog, outcomeLog, tianaiFrame: () => clientFiles().frame })
    if (mfa.totp && revision === null) throw new Error('TOTP requires persistent CAPTCHA_SETTINGS_DIR')
    return { env: effective, revision, whitelist: createIpWhitelist(effective, ipSource), mfa }
  }
  let current = prepare(managed.env, managed.revision)
  const managedMode = managed.revision !== null
  const active = managedMode || current.mfa.active || ['ENABLE_IP_WHITELIST', 'ENABLE_LOGIN_IP_BAN', 'ENABLE_LOGIN_GLOBAL_PAUSE'].some(k => ['1', 'true'].includes(managed.env[k]))
  if (!active) {
    overload.stop()
    local?.stop()
    return {}
  }
  clientFiles()
  // Two processes on one settings directory (runtime/instances.js): noticed, or,
  // with PLUS_SINGLE_ACTIVE=1, one after the other. Nothing runs here before
  // this process has its turn.
  const instances = managedMode ? createInstanceWatch(bootstrap.CAPTCHA_SETTINGS_DIR) : null
  let several = false
  const turn = managedMode && bootstrap.PLUS_SINGLE_ACTIVE === '1'
    ? createTurn(bootstrap.CAPTCHA_SETTINGS_DIR, { address: addressOf(bootstrap), lost: () => {
        // Somebody else answers now: end, and let systemd or Docker start it
        // again to wait. Its sessions end with it.
        console.error('[CAPTCHA Plus] Another process took over these settings; this one ends')
        ;(options.endProcess || (() => process.kill(process.pid, 'SIGTERM')))()
      } })
    : null
  const startWork = () => {
    local?.configure(tianaiRuntimeSettings(current.env))
    health.start()
  }
  if (!turn) startWork()
  // The same figures for the console and, through a file, for the host terminal
  // (`electerm-captcha limits`): the engine's own and the sign-in guard's.
  const limitView = () => ({ severalProcesses: several, ...protection.snapshot(), bans: guard.overview(), hostDelay: budget.status(), sessions: signedIn.status() })
  // Five facts about each commercial provider in use (captcha/diagnosis.js).
  const commercialView = () => {
    const { env } = current
    const policy = healthPolicy(env)
    const states = health.snapshot()
    return Object.fromEntries(parseCaptchaTypes(env.CAPTCHA_TYPE).filter(type => cloudTypes.has(type)).map((provider) => {
      const state = states[provider]
      const fallback = !policy.monitor || !policy.failover
        ? 'off'
        : reachabilityOnly.includes(provider) && !policy.failoverReachability
          ? 'not-included'
          : !expectedHostnames(env, provider).names.length
              ? 'no-hostname'
              : !state?.failover ? 'waiting' : health.fallbackRenderer() ? 'active' : 'no-renderer'
      const seen = outcomeLog.report(env, provider)
      return [provider, { ...diagnose({ seen, state, fallback }), last: seen?.last || null, lastProblem: seen?.lastProblem || null, since: seen?.since || null, counts: seen?.counts || {} }]
    }))
  }
  // Read by the host terminal: numbers and fixed state names (limits/status-file.js).
  const hostStatus = () => ({
    instance: instances?.id,
    ...limitView(),
    // The CAPTCHAs this process enforces, which are not always the saved ones:
    // a change waits for the restart, an expired one may not be written yet.
    signIn: { revision: current.revision, captcha: parseCaptchaTypes(current.env.CAPTCHA_TYPE) },
    providers: Object.fromEntries(Object.entries(health.snapshot()).map(([id, s]) => [id, { state: s.state, lastOk: s.lastOk, lastFailure: s.lastFailure }])),
    commercial: commercialView(),
    tianai: local ? { state: local.state() } : { state: 'external' }
  })
  const startStatus = () => startLimitStatus(bootstrap.CAPTCHA_SETTINGS_DIR, () => {
    const now = instances.look()
    if (now && !several) logFailure('runtime', 'several-processes-on-one-settings-directory')
    several = now
    return hostStatus()
  })
  if (managedMode && !turn) startStatus()
  const base = (bootstrap.BASE_PATH || '').replace(/\/$/, '')
  // Java lookup for the console: at most once a minute (it starts a JVM).
  let javaCheck = { at: 0, value: false }
  const javaAvailable = () => {
    if (Date.now() - javaCheck.at > 60_000) javaCheck = { at: Date.now(), value: existsSync(jar) && !!findJava() }
    return javaCheck.value
  }
  const requestPolicy = new WeakMap()
  const publish = (next) => {
    guard.configure(next.env)
    protection.configure(next.env)
    current = next
    // What was known under other settings is no evidence any more.
    health.sync()
    local?.configure(tianaiRuntimeSettings(next.env))
    if (managedMode) writeLimitStatus(bootstrap.CAPTCHA_SETTINGS_DIR, hostStatus())
  }
  // A temporary change from the host terminal ends in this process, without a
  // restart: sessions stay, and challenges issued under it no longer count.
  const readSettings = (now) => {
    const store = openSecurityStore(bootstrap.CAPTCHA_SETTINGS_DIR)
    try {
      return endDueChange(store, bootstrap, now)
    } finally { store.close() }
  }
  const temporary = managedMode
    ? watchCaptchaChange({
        read: readSettings,
        apply({ value, revision = current.revision, change }) {
          const effective = value ? { ...bootstrap, ...value } : { ...current.env, CAPTCHA_TYPE: restorable(change, current.env).types.join(',') }
          if (revision === current.revision && effective.CAPTCHA_TYPE === current.env.CAPTCHA_TYPE) return
          publish(prepare(effective, revision))
          signedIn.enforce(current).catch(e => logFailure('login', 'session-end-failed', e))
          runtime.ready(effective).catch(e => logFailure('captcha', 'tianai-start-failed', e))
        }
      })
    : null
  temporary?.follow(managed.settings)
  // What another process saved, before the next sign-in and every ten seconds.
  const follow = managedMode
    ? followStore({ dir: bootstrap.CAPTCHA_SETTINGS_DIR, revision: () => current.revision, read: () => readSettings(Date.now()), apply: () => temporary.refresh() })
    : null
  const upToDate = () => {
    temporary?.check()
    follow?.check()
  }
  if (managedMode) setInterval(upToDateQuietly, 10_000).unref()
  const runtime = {
    revision: () => current.revision,
    prepare,
    // Before a policy with Tianai is saved or tested, Tianai must start. In a
    // location that does not support it (docs/compatibility.md), adding Tianai
    // is refused with its own reason; a policy that already has it can still
    // be saved, and Tianai stays restricted while the other providers work.
    ready: async (effective, before) => {
      const has = env => (env?.CAPTCHA_TYPE || '').split(',').includes('tianai')
      if (!local || !has(effective)) return
      // A container the host has not recorded yet is not "not supported".
      await local.registered()
      if (environmentBlock(local.status().environment)) {
        if (before && has(before)) return
        throw Object.assign(new Error('tianai not supported here'), { code: 'tianai-not-supported-here' })
      }
      await local.ensure()
    },
    proxyProbe: req => ipSource.mode === 'trusted-proxy' && ipSource.diagnose(req).authenticatedProxy && ipSource.resolve(req) === '127.0.0.2',
    // Whether this process trusts a proxy at all: not after a repair was undone.
    proxyTrusted: () => ipSource.mode === 'trusted-proxy',
    ipStatus: (req) => {
      const currentIp = ipSource.resolve(req)
      return { source: ipSource.mode, ...ipSource.diagnose(req), currentIp, kind: addressKind(currentIp), matched: !!current.whitelist.matches(req) }
    },
    testEngine: effective => createLoginMfa(effective, { ...options, securityState: { usedProofs: securityState.usedProofs }, hostnameLog, outcomeLog, tianaiFrame: () => clientFiles().frame }),
    tianaiMode: local ? 'managed' : 'external',
    // Where this deployment lives (canonical path, BaoTa result and, for
    // Docker, the host's record of the container), for the console.
    environment: () => local ? local.status().environment : currentEnvironment(),
    tianaiStatus: () => {
      if (!local) return { mode: 'external', available: !!bootstrap.TIANAI_TOKEN || !!options.tianaiProvider }
      const status = local.status()
      // No Java lookup where Tianai is not supported.
      return { mode: 'embedded', available: !['protected_environment', 'unknown'].includes(status.support.state) && javaAvailable(), running: local.running(), ...status }
    },
    health: () => ({ policy: healthPolicy(current.env), providers: health.snapshot(), commercial: commercialView(), tianai: local ? local.status() : null }),
    limits: limitView,
    // Whether the console asks for the password once per session. Only an
    // explicit '0' in the active policy turns it off.
    consolePassword: () => current.env.ENABLE_CONSOLE_PASSWORD !== '0',
    hostnames: () => hostnameLog.report(current.env, parseCaptchaTypes(current.env.CAPTCHA_TYPE)),
    // A temporary change that is due ends before the console reads or saves.
    endTemporary: () => temporary?.check(),
    // Signed-in browsers and a changed policy (login/sessions.js).
    sessionRefused: req => signedIn.refused(sessionBinding(req)),
    previewSessions: (req, effective, shown) => {
      const policy = { env: effective, whitelist: createIpWhitelist(effective, ipSource) }
      return signedIn.preview(policy, acting(req, policy, shown))
    },
    enforceSessions: (req, shown) => signedIn.enforce(current, acting(req, current, shown)),
    endingSessions: () => ({ ended: 0, failed: signedIn.status().notEnded, own: false }),
    endOwnSession: req => signedIn.endHeld(sessionBinding(req)),
    activate: (next) => {
      publish(next)
      // The administrator may just have made another choice of CAPTCHAs.
      try {
        temporary?.refresh()
      } catch (e) { logFailure('settings', 'storage-unavailable', e) }
    }
  }
  function upToDateQuietly() {
    try {
      upToDate()
    } catch (e) { logFailure('settings', 'captcha-restore-failed', e) }
  }
  // A process whose turn is over answers no sign-in, even if it has not noticed.
  function refusedWithoutTurn(res) {
    if (!turn || turn.held()) return false
    res.set('Retry-After', '5').status(503).json({ error: 'not-active' })
    return true
  }
  // The two sign-in hooks. They return true, false (refused) or, when they have
  // answered with another step, nothing (the host's contract for verify).
  async function admitSignIn(req, signal) {
    if (refusedWithoutTurn(req.res)) return
    upToDate()
    const policy = current
    const res = req.res
    const delay = budget.admit(req)
    if (delay) {
      protection.noteRejection('login', 'login-backoff')
      res.set('Retry-After', String(delay)).status(429).json({ error: 'rate-limited' })
      return false
    }
    const trustedIp = ipSource.resolve(req)
    const allowlisted = !!policy.whitelist.matches(req)
    const attempt = guard.admit(req, trustedIp, { allowlisted })
    if (attempt.retry) {
      protection.noteRejection('login', attempt.reason === 'ip-login-banned' ? 'ip-ban' : 'login-backoff')
      res.set('Retry-After', String(attempt.retry)).status(429).json({ error: attempt.reason })
      return false
    }
    // Per-client, global and concurrency limits and the account's
    // bounded backoff, before any CAPTCHA or password work.
    const admitted = protection.login({ ip: clientKey(req), allowlisted, verified: !!trustedIp })
    if (!admitted.ok) {
      attempt.finish(false)
      res.set('Retry-After', String(admitted.retryAfter)).status(admitted.status).json({ error: admitted.error })
      return false
    }
    let completed = false
    let pastCaptcha = true
    const finish = () => {
      if (completed) return
      completed = true
      const failed = res.writableFinished && res.statusCode === 401
      attempt.finish(failed)
      const succeeded = res.writableFinished && res.statusCode === 200
      admitted.finish({ failed, counted: pastCaptcha, succeeded })
      if (succeeded) budget.succeeded(req)
      // Also when the browser went away meanwhile: the host keeps the session.
      const { factors = {}, bypass: exempt } = requestPolicy.get(req) || {}
      const issued = res.statusCode === 200 && signedIn.issued(req, res, { address: trustedIp, exempt: !!exempt, factors })
      if (issued && current !== policy) signedIn.enforce(current).catch(e => logFailure('login', 'session-end-failed', e))
      try {
        if (failed) audit('login-failure')
        else if (succeeded && res.getHeader('Set-Cookie')) audit(requestPolicy.get(req)?.bypass ? 'login-whitelist-success' : 'login-success')
      } catch { /* host owns session issuance */ }
    }
    res.once('finish', finish)
    res.once('close', finish)
    const bypass = req.body?.challengeId === undefined && req.body?.mfaAction === undefined && allowlisted
    requestPolicy.set(req, { policy, bypass })
    const { mfa } = policy
    if (!bypass) {
      const ready = req.body?.challengeId !== undefined
        ? mfa.hasPending(req, Date.now())
        : await mfa.verifyCaptcha(req, Date.now(), browserKey(req))
      if (ready?.limited) {
        pastCaptcha = false
        res.set('Retry-After', String(ready.limited.retryAfter)).status(ready.limited.status).json({ error: ready.limited.error })
        return false
      }
      if (req.body?.challengeId !== undefined && !ready) {
        res.status(401).json({ error: 'mfa-expired' })
      } else if (!ready) {
        pastCaptcha = false
        attempt.captchaRejected()
        // Not a wrong password: the page repeats what expired.
        const state = mfa.captchaState(req, Date.now(), browserKey(req))
        if (req.body?.captchaId !== undefined) res.status(401).json({ error: state?.expiredParts?.length ? 'captcha-expired' : 'captcha-required', ...state })
      }
      if (ready !== true || current !== policy) return false
    }
    if (signal?.aborted) return false
    // The host checks the password next, for every visitor.
    return !budget.wrongPassword(req)
  }
  async function completeSignIn(req, res, signal) {
    const { policy, bypass } = requestPolicy.get(req) || {}
    if (policy !== current || signal?.aborted) return false
    if (bypass) return !!policy.whitelist.matches(req)
    const { mfa } = policy
    if (req.body?.mfaAction !== undefined) return mfa.sendAlternativeEmail(req, res, Date.now())
    if (req.body?.challengeId !== undefined) {
      if (!mfa.verify(req, Date.now(), res)) return false
      const factors = factorsOf(policy.env)
      // With alternatives only the one that was given counts.
      requestPolicy.set(req, { policy, bypass, factors: mfa.email && mfa.totp && policy.env.MFA_MODE === 'any' ? { [req.body.mfaMethod]: factors[req.body.mfaMethod] } : factors })
      return true
    }
    if (mfa.email || mfa.totp) return mfa.start(req, res, Date.now())
    return true
  }
  return {
    // Official Settings extension API (#43). Older hosts ignore this metadata.
    // Only advertise a page when the authenticated management routes exist.
    ...(managedMode
      ? {
          settings: [{
            id: 'captcha-plus',
            title: { en: 'Login Security', zh: '登录安全' },
            path: '/captcha-settings/'
          }]
        }
      : {}),
    ...(active
      ? {
          login: {
            clientFile: fileURLToPath(new URL('form.js', import.meta.url)),
            async challenge(req, res) {
              // All public actions pass through the host's origin check.
              res.set('Cache-Control', 'no-store')
              if (refusedWithoutTurn(res)) return
              upToDate()
              if (current.whitelist.matches(req)) return res.json({ type: 'none', ipWhitelisted: true })
              const { mfa, env } = current
              const key = browserKey(req)
              if (req.body?.action === 'verify') {
                const result = await mfa.verifyCaptchaPart(req, Date.now(), key)
                const { status, ...data } = result
                return res.status(status).json(data)
              }
              if (req.body?.retryPart !== undefined) return mfa.challenge(req, res, key)
              if (req.body?.browser === true && !['none', ''].includes(env.CAPTCHA_TYPE || 'none')) {
                const fresh = key || sessions.issue()
                res.cookie(cookie, fresh, { httpOnly: true, sameSite: 'strict', secure: req.headers.origin?.startsWith('https://') === true, path: base || '/', maxAge: 30 * 60 * 1000 })
                return mfa.challenge(req, res, fresh)
              }
              return mfa.challenge(req, res)
            },
            beforePassword: (req, signal) => budget.hook(req, req.res, () => admitSignIn(req, signal)),
            verify: (req, res, signal) => budget.hook(req, res, () => completeSignIn(req, res, signal))
          }
        }
      : {}),
    async appExtend(app, requireSession) {
      budget.mount(app)
      // Only now it is known whose sign-in delays can be told apart.
      if (managedMode && !turn) writeLimitStatus(bootstrap.CAPTCHA_SETTINGS_DIR, hostStatus())
      // Entries lost from the signal on, be it by the write that is queued
      // with them, make the stop an unclean one.
      let known = null
      installGracefulStop(() => {
        known ??= auditsLost
        if (auditQueue.length) flushAudit()
        if (auditsLost === known) return
        known = auditsLost
        throw Object.assign(new Error('Audit entries were not written'), { code: 'audit-write-failed' })
      })
      installGracefulStop(() => local?.stop())
      if (turn) {
        installGracefulStop(() => turn.release())
        // The host listens only after this.
        await turn.wait()
        // It may have been hours: the settings of today.
        temporary.refresh()
        startWork()
        startStatus()
      }
      // Tianai starts beside the host, never before it: a slow or failing
      // Java must not delay sign-in with the other providers or the console.
      // Logins that need it wait for this start or fail closed, and the
      // health monitor takes over.
      runtime.ready(current.env).catch(e => logFailure('captcha', 'tianai-start-failed', e))
      mountSettings(app, requireSession, bootstrap, runtime, options)
      mountClientFiles(app, clientFiles())
    }
  }
}
