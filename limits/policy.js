// The effective protection policy from the configuration fields
// (limits/catalog.js), with validation and warnings.
import { limitDefaults, limitFields, limitPairs, localResources } from './catalog.js'

const invalid = (field, message) => Object.assign(new TypeError(message), { code: 'rate-limit-invalid', field })

// Validate one field's value (a string, as stored). Throws TypeError.
export function validateLimitField(key, value) {
  const spec = limitFields[key]
  if (!spec) return
  if (spec.kind === 'flag') {
    if (!['0', '1'].includes(value)) throw invalid(key, 'Invalid rate limiting flag')
    return
  }
  // Whole decimal numbers only: no sign, exponent, fraction, NaN or Infinity.
  if (typeof value !== 'string' || !/^[0-9]{1,6}$/.test(value)) throw invalid(key, 'Invalid rate limit')
  const n = Number(value)
  const [min, max] = spec.range
  if (!Number.isSafeInteger(n) || n < min || n > max) throw invalid(key, 'Rate limit out of range')
}

// The first limit field that is invalid or contradicts another, or null.
// The console uses it to block saving with the same rules as the server.
export function invalidLimitField(env = {}) {
  try {
    values(env)
    return null
  } catch (e) { return e.field || 'RATE_LIMIT_ENABLED' }
}

// Numbers for every field: configured values, defaults for the rest.
function values(env) {
  const out = {}
  for (const key of Object.keys(limitFields)) {
    const raw = Object.hasOwn(env, key) && env[key] !== undefined && env[key] !== '' ? String(env[key]) : limitDefaults[key]
    validateLimitField(key, raw)
    out[key] = limitFields[key].kind === 'flag' ? raw === '1' : Number(raw)
  }
  for (const [small, large] of limitPairs) {
    if (out[small] > 0 && out[large] > 0 && out[small] > out[large]) {
      throw invalid(small, small + ' must not exceed ' + large)
    }
  }
  return out
}

const ceiling = key => limitFields[key].range[1]

// The policy the engine enforces. With RATE_LIMIT_ENABLED=0 every
// per-client limit is off and every global, provider and concurrency limit
// is its mandatory ceiling; queue, IPv6 aggregation, account protection and
// the health budget keep their configured values.
export function limitPolicy(env = {}) {
  const v = values(env)
  const on = v.RATE_LIMIT_ENABLED
  const pick = key => on ? v[key] : ceiling(key)
  const client = key => on ? v[key] : 0
  const rule = (second, minute) => ({ second, minute })
  const resources = {}
  for (const [name, { prefix, weight }] of Object.entries(localResources)) {
    resources[name] = { rate: rule(pick(prefix + '_PER_SECOND'), pick(prefix + '_PER_MINUTE')), concurrency: pick(prefix + '_CONCURRENCY'), weight: v[weight] }
  }
  return Object.freeze({
    enabled: on,
    audit: v.RATE_LIMIT_AUDIT,
    ipv6Prefix: v.RL_IPV6_PREFIX,
    ip: {
      issue: rule(client('RL_IP_ISSUE_PER_SECOND'), client('RL_IP_ISSUE_PER_MINUTE')),
      regenerate: rule(client('RL_IP_REGENERATE_PER_SECOND'), client('RL_IP_REGENERATE_PER_MINUTE')),
      verify: rule(client('RL_IP_VERIFY_PER_SECOND'), client('RL_IP_VERIFY_PER_MINUTE')),
      login: rule(client('RL_IP_LOGIN_PER_SECOND'), client('RL_IP_LOGIN_PER_MINUTE')),
      mfa: rule(0, client('RL_MFA_IP_PER_MINUTE')),
      emailPerHour: client('RL_EMAIL_IP_PER_HOUR'),
      issueConcurrency: pick('RL_IP_ISSUE_CONCURRENCY'),
      verifyConcurrency: pick('RL_IP_VERIFY_CONCURRENCY'),
      loginConcurrency: pick('RL_IP_LOGIN_CONCURRENCY')
    },
    session: {
      issue: rule(client('RL_SESSION_ISSUE_PER_SECOND'), client('RL_SESSION_ISSUE_PER_MINUTE')),
      verify: rule(0, client('RL_SESSION_VERIFY_PER_MINUTE'))
    },
    account: {
      enabled: v.RL_ACCOUNT_PROTECTION,
      failures: v.RL_ACCOUNT_FAILURES,
      windowMs: v.RL_ACCOUNT_WINDOW_SECONDS * 1000,
      maxDelayMs: v.RL_ACCOUNT_MAX_DELAY_SECONDS * 1000
    },
    global: {
      issue: rule(pick('RL_GLOBAL_ISSUE_PER_SECOND'), pick('RL_GLOBAL_ISSUE_PER_MINUTE')),
      regenerate: rule(pick('RL_GLOBAL_REGENERATE_PER_SECOND'), pick('RL_GLOBAL_REGENERATE_PER_MINUTE')),
      verify: rule(pick('RL_GLOBAL_VERIFY_PER_SECOND'), pick('RL_GLOBAL_VERIFY_PER_MINUTE')),
      login: rule(pick('RL_GLOBAL_LOGIN_PER_SECOND'), pick('RL_GLOBAL_LOGIN_PER_MINUTE')),
      mfa: rule(0, pick('RL_MFA_GLOBAL_PER_MINUTE')),
      recovery: rule(0, pick('RL_RECOVERY_GLOBAL_PER_MINUTE')),
      emailPerHour: pick('RL_EMAIL_GLOBAL_PER_HOUR')
    },
    concurrency: {
      generation: pick('RL_GENERATION_CONCURRENCY'),
      verification: pick('RL_VERIFICATION_CONCURRENCY'),
      login: pick('RL_LOGIN_CONCURRENCY')
    },
    render: { rate: rule(pick('RL_RENDER_PER_SECOND'), pick('RL_RENDER_PER_MINUTE')), concurrency: pick('RL_RENDER_CONCURRENCY') },
    resources,
    tianaiVerify: { rate: rule(pick('RL_TIANAI_VERIFY_PER_SECOND'), pick('RL_TIANAI_VERIFY_PER_MINUTE')), concurrency: pick('RL_TIANAI_VERIFY_CONCURRENCY') },
    commercialVerify: { rate: rule(pick('RL_COMMERCIAL_VERIFY_PER_SECOND'), pick('RL_COMMERCIAL_VERIFY_PER_MINUTE')), concurrency: pick('RL_COMMERCIAL_VERIFY_CONCURRENCY') },
    queue: { length: v.RL_QUEUE_LENGTH, waitMs: v.RL_QUEUE_WAIT_SECONDS * 1000 },
    health: { rate: rule(0, v.RL_HEALTH_PER_MINUTE), concurrency: v.RL_HEALTH_CONCURRENCY },
    eventLoopLimitMs: v.RL_EVENT_LOOP_LIMIT_MS
  })
}

// The CAPTCHA parts one sign-in needs, by local resource, for warnings.
function partsOf(env) {
  const types = String(env.CAPTCHA_TYPE || 'none').split(',').map(t => t.trim()).filter(t => t && t !== 'none')
  const tianaiTypes = String(env.TIANAI_TYPE || 'SLIDER').split(',').filter(Boolean)
  const parts = []
  for (const type of types) {
    if (type === 'tianai') {
      const n = env.TIANAI_MODE === 'all' ? tianaiTypes.length : 1
      for (let i = 0; i < n; i++) parts.push('tianai')
    } else if (type === 'image') parts.push('native')
    else parts.push(['slider', 'altcha'].includes(type) ? type : 'commercial')
  }
  return parts
}

// Settings that are valid but may stop a legitimate sign-in with several
// CAPTCHA parts from completing. Fixed codes; the console words them.
export function limitWarnings(env = {}) {
  let p
  try {
    p = limitPolicy(env)
  } catch { return [] }
  const parts = partsOf(env)
  const warnings = []
  const local = parts.filter(part => part !== 'commercial')
  const units = local.reduce((sum, part) => sum + p.resources[part].weight, 0)
  if (units > 0 && (units > p.render.rate.minute || units > p.render.rate.second)) warnings.push({ code: 'render-budget-too-small', units })
  for (const part of new Set(local)) {
    const need = local.filter(x => x === part).length * p.resources[part].weight
    const rate = p.resources[part].rate
    if (need > rate.minute) warnings.push({ code: 'provider-budget-too-small', resource: part })
  }
  const n = parts.length
  if (n > 1 && p.ip.verify.second > 0 && p.ip.verify.second < Math.min(n, 3)) warnings.push({ code: 'verify-per-second-too-small', parts: n })
  if (n > 0 && p.ip.verify.minute > 0 && p.ip.verify.minute < n * 2) warnings.push({ code: 'verify-per-minute-too-small', parts: n })
  // Deferred parts (Tianai, slider) are generated by regeneration requests
  // that also count toward the per-client issuance minute budget.
  const deferred = parts.filter(part => part === 'tianai' || part === 'slider').length
  if (p.ip.issue.minute > 0 && p.ip.issue.minute < 1 + deferred + 1) warnings.push({ code: 'issue-per-minute-too-small', parts: n })
  if (p.ip.regenerate.minute > 0 && deferred > p.ip.regenerate.minute) warnings.push({ code: 'regenerate-per-minute-too-small', parts: n })
  if (p.session.verify.minute > 0 && p.session.verify.minute < n * 2) warnings.push({ code: 'session-verify-too-small', parts: n })
  if (!p.enabled) warnings.push({ code: 'policy-disabled' })
  return warnings
}
