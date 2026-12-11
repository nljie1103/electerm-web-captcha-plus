import { normalizeIp } from './ip-whitelist.js'

export const loginGuardDefaults = Object.freeze({
  ENABLE_LOGIN_IP_BAN: '0',
  LOGIN_IP_FAILURE_LIMIT: '10',
  LOGIN_IP_WINDOW_SECONDS: '300',
  LOGIN_IP_BAN_SECONDS: '900',
  ENABLE_LOGIN_GLOBAL_PAUSE: '0',
  LOGIN_GLOBAL_FAILURE_LIMIT: '50',
  LOGIN_GLOBAL_WINDOW_SECONDS: '60',
  LOGIN_GLOBAL_PAUSE_SECONDS: '60'
})
const bounds = {
  LOGIN_IP_FAILURE_LIMIT: [2, 100],
  LOGIN_IP_WINDOW_SECONDS: [10, 3600],
  LOGIN_IP_BAN_SECONDS: [10, 86400],
  LOGIN_GLOBAL_FAILURE_LIMIT: [5, 1000],
  LOGIN_GLOBAL_WINDOW_SECONDS: [10, 3600],
  LOGIN_GLOBAL_PAUSE_SECONDS: [10, 3600]
}
export function validateLoginGuardField(key, value) {
  if (!Object.hasOwn(loginGuardDefaults, key)) return
  if (key.startsWith('ENABLE_')) {
    if (!['0', '1'].includes(value)) throw new TypeError('Invalid login protection flag')
    return
  }
  const [min, max] = bounds[key]
  if (!/^[0-9]{1,5}$/.test(value) || +value < min || +value > max) throw new TypeError('Invalid login protection limit')
}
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
  function admit(req, trustedIp) {
    const now = clock()
    const ip = normalizeIp(trustedIp) || normalizeIp(req.socket?.remoteAddress) || 'unknown'
    if (!enabled('ENABLE_LOGIN_IP_BAN') && !enabled('ENABLE_LOGIN_GLOBAL_PAUSE')) return { finish() {} }
    prune(global, now)
    for (const [key, row] of ips) {
      prune(row.failures, now)
      if (!row.pending && !row.failures.length && row.until <= now) ips.delete(key)
    }
    let row = ips.get(ip)
    const blocked = status(ip, now)
    const until = Math.max(blocked.ipUntil, blocked.globalUntil)
    if (until > now) return { retry: Math.max(1, Math.ceil((until - now) / 1000)), reason: blocked.globalUntil >= blocked.ipUntil ? 'global-login-paused' : 'ip-login-banned' }
    if ((!row && ips.size >= cap) || pending >= 128) return { retry: 1, reason: 'login-busy' }
    row ??= { failures: [], pending: 0, until: 0 }
    if (enabled('ENABLE_LOGIN_IP_BAN') && recent(row.failures, now, 'LOGIN_IP_WINDOW_SECONDS') + row.pending >= +policy.LOGIN_IP_FAILURE_LIMIT && row.pending) return { retry: 1, reason: 'login-busy' }
    if (enabled('ENABLE_LOGIN_GLOBAL_PAUSE') && recent(global, now, 'LOGIN_GLOBAL_WINDOW_SECONDS') + pending >= +policy.LOGIN_GLOBAL_FAILURE_LIMIT && pending) return { retry: 1, reason: 'login-busy' }
    ips.set(ip, row)
    row.pending++
    pending++
    let finished = false
    return { finish(failed) {
      if (finished) return
      finished = true
      row.pending--
      pending--
      const at = clock()
      if (failed) {
        prune(row.failures, at)
        prune(global, at)
        row.failures.push(at)
        global.push(at)
        if (row.failures.length > 100) row.failures.shift()
        if (global.length > 1000) global.shift()
        if (enabled('ENABLE_LOGIN_IP_BAN') && row.until <= at && recent(row.failures, at, 'LOGIN_IP_WINDOW_SECONDS') >= +policy.LOGIN_IP_FAILURE_LIMIT) {
          row.until = at + seconds('LOGIN_IP_BAN_SECONDS')
          row.failures.length = 0
          emit('login-ip-ban')
        }
        if (enabled('ENABLE_LOGIN_GLOBAL_PAUSE') && globalUntil <= at && recent(global, at, 'LOGIN_GLOBAL_WINDOW_SECONDS') >= +policy.LOGIN_GLOBAL_FAILURE_LIMIT) {
          globalUntil = at + seconds('LOGIN_GLOBAL_PAUSE_SECONDS')
          global.length = 0
          emit('login-global-pause')
        }
      }
      if (!row.pending && !row.failures.length && row.until <= at) ips.delete(ip)
    } }
  }
  return { configure, admit, status }
}
