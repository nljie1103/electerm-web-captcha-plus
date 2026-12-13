import { normalizeIp } from './ip-whitelist.js'
import { loginGuardDefaults } from './schema.js'
import { validateLoginGuardField } from './validation.js'

export function loginGuardPolicy(env) {
  const config = { ...loginGuardDefaults }
  for (const key of Object.keys(config)) {
    if (Object.hasOwn(env, key)) config[key] = env[key]
    validateLoginGuardField(key, config[key])
  }
  return config
}
// Process-local, bounded rolling windows. Reserve attempts before awaiting
// authentication. Only actual HTTP 401 login failures consume failure quota.
// Every failure counts toward its address's ban. Toward the global pause
// count only failures that got past the CAPTCHA: a request without a solved
// CAPTCHA costs nothing to send, so counting it would let anyone pause every
// sign-in. An address on the allowlist, as verified by the trusted IP source,
// is not held by the global pause; its own ban still applies.
export function createLoginGuard(env, { clock = Date.now, audit = () => {} } = {}) {
  let policy = loginGuardPolicy(env)
  const ips = new Map()
  const global = []
  let globalUntil = 0
  let pending = 0
  const cap = 4096
  const enabled = key => policy[key] === '1'
  const seconds = key => Number(policy[key]) * 1000
  const prune = (list, now) => {
    // Retain at most the largest supported window, including across policy edits.
    while (list.length && list[0] <= now - 3600000) list.shift()
  }
  const recent = (list, now, key) => list.filter(at => at > now - seconds(key)).length
  const emit = (event) => {
    try {
      audit(event)
    } catch { /* no secrets in event */ }
  }
  function configure(next) {
    policy = loginGuardPolicy(next)
  }
  function status(ip, now = clock()) {
    const row = ips.get(ip)
    const ipUntil = enabled('ENABLE_LOGIN_IP_BAN') ? row?.until || 0 : 0
    const pauseUntil = enabled('ENABLE_LOGIN_GLOBAL_PAUSE') ? globalUntil : 0
    return { ipUntil: ipUntil > now ? ipUntil : 0, globalUntil: pauseUntil > now ? pauseUntil : 0 }
  }
  function admit(req, trustedIp, { allowlisted = false } = {}) {
    const now = clock()
    const ip = normalizeIp(trustedIp) || normalizeIp(req.socket?.remoteAddress) || 'unknown'
    if (!enabled('ENABLE_LOGIN_IP_BAN') && !enabled('ENABLE_LOGIN_GLOBAL_PAUSE')) return { finish() {}, captchaRejected() {} }
    prune(global, now)
    for (const [key, row] of ips) {
      prune(row.failures, now)
      if (!row.pending && !row.failures.length && row.until <= now) ips.delete(key)
    }
    let row = ips.get(ip)
    const blocked = status(ip, now)
    const paused = allowlisted ? 0 : blocked.globalUntil
    const until = Math.max(blocked.ipUntil, paused)
    if (until > now) return { retry: Math.max(1, Math.ceil((until - now) / 1000)), reason: paused >= blocked.ipUntil ? 'global-login-paused' : 'ip-login-banned' }
    if ((!row && ips.size >= cap) || pending >= 128) return { retry: 1, reason: 'login-busy' }
    row ??= { failures: [], pending: 0, until: 0 }
    if (enabled('ENABLE_LOGIN_IP_BAN') && recent(row.failures, now, 'LOGIN_IP_WINDOW_SECONDS') + row.pending >= +policy.LOGIN_IP_FAILURE_LIMIT && row.pending) return { retry: 1, reason: 'login-busy' }
    if (!allowlisted && enabled('ENABLE_LOGIN_GLOBAL_PAUSE') && recent(global, now, 'LOGIN_GLOBAL_WINDOW_SECONDS') + pending >= +policy.LOGIN_GLOBAL_FAILURE_LIMIT && pending) return { retry: 1, reason: 'login-busy' }
    ips.set(ip, row)
    row.pending++
    pending++
    let finished = false
    let beforeCaptcha = false
    return {
      // The request was refused before its CAPTCHA was solved.
      captchaRejected() { beforeCaptcha = true },
      finish(failed) {
        if (finished) return
        finished = true
        row.pending--
        pending--
        const at = clock()
        if (failed) {
          prune(row.failures, at)
          row.failures.push(at)
          if (row.failures.length > 100) row.failures.shift()
          if (enabled('ENABLE_LOGIN_IP_BAN') && row.until <= at && recent(row.failures, at, 'LOGIN_IP_WINDOW_SECONDS') >= +policy.LOGIN_IP_FAILURE_LIMIT) {
            row.until = at + seconds('LOGIN_IP_BAN_SECONDS')
            row.failures.length = 0
            emit('login-ip-ban')
          }
        }
        if (failed && !beforeCaptcha) {
          prune(global, at)
          global.push(at)
          if (global.length > 1000) global.shift()
          if (enabled('ENABLE_LOGIN_GLOBAL_PAUSE') && globalUntil <= at && recent(global, at, 'LOGIN_GLOBAL_WINDOW_SECONDS') >= +policy.LOGIN_GLOBAL_FAILURE_LIMIT) {
            globalUntil = at + seconds('LOGIN_GLOBAL_PAUSE_SECONDS')
            global.length = 0
            emit('login-global-pause')
          }
        }
        if (!row.pending && !row.failures.length && row.until <= at) ips.delete(ip)
      }
    }
  }
  return { configure, admit, status }
}
