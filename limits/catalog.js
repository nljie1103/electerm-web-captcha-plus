// The configurable rate limits and resource budgets (docs/rate-limiting.md).
//
// Pure data without imports: settings/schema.js, the server and the browser
// console all read it. Every limit is a whole number. `range` is the accepted
// range and its upper end is also the mandatory safety ceiling: with the
// optional policy turned off (RATE_LIMIT_ENABLED=0) the engine still enforces
// the ceiling of every global, provider and concurrency limit. `zero` says
// what 0 means for the field: 'off' (only per-client limits: no limit on this
// dimension, global limits and ceilings still apply) or 'none' (queue length:
// no waiting). A field without `zero` rejects 0 (its range starts at 1).
//
// `level` is the console's grouping: basic fields are shown by default,
// advanced ones after "Advanced".

const flag = (value, options = {}) => Object.freeze({ default: value, kind: 'flag', ...options })
const limit = (value, range, options = {}) => Object.freeze({ default: String(value), kind: 'number', range: Object.freeze(range), ...options })
const off = { zero: 'off' }

export const limitFields = Object.freeze({
  // Basic.
  RATE_LIMIT_ENABLED: flag('1', { level: 'basic' }),
  RATE_LIMIT_AUDIT: flag('1', { level: 'basic' }),
  RL_IP_ISSUE_PER_SECOND: limit(2, [0, 20], { level: 'basic', ...off }),
  RL_IP_ISSUE_PER_MINUTE: limit(8, [0, 120], { level: 'basic', ...off }),
  RL_IP_ISSUE_CONCURRENCY: limit(1, [1, 8], { level: 'basic' }),
  RL_IP_VERIFY_PER_SECOND: limit(6, [0, 30], { level: 'basic', ...off }),
  RL_IP_VERIFY_PER_MINUTE: limit(30, [0, 300], { level: 'basic', ...off }),
  RL_IP_VERIFY_CONCURRENCY: limit(2, [1, 8], { level: 'basic' }),
  RL_IP_LOGIN_PER_SECOND: limit(2, [0, 20], { level: 'basic', ...off }),
  RL_IP_LOGIN_PER_MINUTE: limit(10, [0, 120], { level: 'basic', ...off }),
  RL_IP_LOGIN_CONCURRENCY: limit(2, [1, 8], { level: 'basic' }),
  RL_SESSION_ISSUE_PER_SECOND: limit(2, [0, 20], { level: 'basic', ...off }),
  RL_SESSION_ISSUE_PER_MINUTE: limit(8, [0, 120], { level: 'basic', ...off }),
  RL_SESSION_VERIFY_PER_MINUTE: limit(30, [0, 300], { level: 'basic', ...off }),
  RL_ACCOUNT_PROTECTION: flag('1', { level: 'basic' }),
  RL_ACCOUNT_FAILURES: limit(5, [2, 100], { level: 'basic' }),
  RL_ACCOUNT_WINDOW_SECONDS: limit(900, [60, 86400], { level: 'basic' }),
  RL_ACCOUNT_MAX_DELAY_SECONDS: limit(60, [1, 900], { level: 'basic' }),
  RL_GLOBAL_ISSUE_PER_SECOND: limit(10, [1, 100], { level: 'basic' }),
  RL_GLOBAL_ISSUE_PER_MINUTE: limit(60, [1, 3000], { level: 'basic' }),
  RL_GLOBAL_VERIFY_PER_SECOND: limit(30, [1, 300], { level: 'basic' }),
  RL_GLOBAL_VERIFY_PER_MINUTE: limit(300, [1, 6000], { level: 'basic' }),
  RL_GLOBAL_LOGIN_PER_SECOND: limit(20, [1, 200], { level: 'basic' }),
  RL_GLOBAL_LOGIN_PER_MINUTE: limit(120, [1, 3000], { level: 'basic' }),
  RL_GENERATION_CONCURRENCY: limit(4, [1, 16], { level: 'basic' }),
  RL_VERIFICATION_CONCURRENCY: limit(8, [1, 32], { level: 'basic' }),
  RL_LOGIN_CONCURRENCY: limit(8, [1, 32], { level: 'basic' }),
  RL_RENDER_PER_SECOND: limit(10, [1, 100], { level: 'basic' }),
  RL_RENDER_PER_MINUTE: limit(60, [1, 3000], { level: 'basic' }),
  RL_RENDER_CONCURRENCY: limit(4, [1, 16], { level: 'basic' }),
  RL_IPV6_PREFIX: limit(64, [32, 128], { level: 'basic' }),
  // Advanced.
  RL_IP_REGENERATE_PER_SECOND: limit(2, [0, 20], { level: 'advanced', ...off }),
  RL_IP_REGENERATE_PER_MINUTE: limit(12, [0, 120], { level: 'advanced', ...off }),
  RL_GLOBAL_REGENERATE_PER_SECOND: limit(20, [1, 200], { level: 'advanced' }),
  RL_GLOBAL_REGENERATE_PER_MINUTE: limit(120, [1, 3000], { level: 'advanced' }),
  RL_NATIVE_PER_SECOND: limit(10, [1, 100], { level: 'advanced' }),
  RL_NATIVE_PER_MINUTE: limit(60, [1, 3000], { level: 'advanced' }),
  RL_NATIVE_CONCURRENCY: limit(4, [1, 16], { level: 'advanced' }),
  RL_JS_PER_SECOND: limit(10, [1, 100], { level: 'advanced' }),
  RL_JS_PER_MINUTE: limit(60, [1, 3000], { level: 'advanced' }),
  RL_JS_CONCURRENCY: limit(4, [1, 16], { level: 'advanced' }),
  RL_SLIDER_PER_SECOND: limit(10, [1, 100], { level: 'advanced' }),
  RL_SLIDER_PER_MINUTE: limit(60, [1, 3000], { level: 'advanced' }),
  RL_SLIDER_CONCURRENCY: limit(4, [1, 16], { level: 'advanced' }),
  RL_ALTCHA_PER_SECOND: limit(20, [1, 200], { level: 'advanced' }),
  RL_ALTCHA_PER_MINUTE: limit(120, [1, 6000], { level: 'advanced' }),
  RL_ALTCHA_CONCURRENCY: limit(4, [1, 16], { level: 'advanced' }),
  RL_TIANAI_GENERATE_PER_SECOND: limit(5, [1, 50], { level: 'advanced' }),
  RL_TIANAI_GENERATE_PER_MINUTE: limit(60, [1, 1200], { level: 'advanced' }),
  RL_TIANAI_GENERATE_CONCURRENCY: limit(2, [1, 8], { level: 'advanced' }),
  RL_TIANAI_VERIFY_PER_SECOND: limit(10, [1, 100], { level: 'advanced' }),
  RL_TIANAI_VERIFY_PER_MINUTE: limit(120, [1, 2400], { level: 'advanced' }),
  RL_TIANAI_VERIFY_CONCURRENCY: limit(4, [1, 16], { level: 'advanced' }),
  RL_COMMERCIAL_VERIFY_PER_SECOND: limit(10, [1, 100], { level: 'advanced' }),
  RL_COMMERCIAL_VERIFY_PER_MINUTE: limit(120, [1, 2400], { level: 'advanced' }),
  RL_COMMERCIAL_VERIFY_CONCURRENCY: limit(4, [1, 16], { level: 'advanced' }),
  RL_WEIGHT_NATIVE: limit(1, [1, 10], { level: 'advanced' }),
  RL_WEIGHT_JS: limit(1, [1, 10], { level: 'advanced' }),
  RL_WEIGHT_SLIDER: limit(1, [1, 10], { level: 'advanced' }),
  RL_WEIGHT_ALTCHA: limit(1, [1, 10], { level: 'advanced' }),
  RL_WEIGHT_TIANAI: limit(1, [1, 10], { level: 'advanced' }),
  RL_QUEUE_LENGTH: limit(8, [0, 64], { level: 'advanced', zero: 'none' }),
  RL_QUEUE_WAIT_SECONDS: limit(2, [1, 10], { level: 'advanced' }),
  RL_MFA_IP_PER_MINUTE: limit(10, [0, 120], { level: 'advanced', ...off }),
  RL_MFA_GLOBAL_PER_MINUTE: limit(60, [1, 600], { level: 'advanced' }),
  RL_RECOVERY_GLOBAL_PER_MINUTE: limit(5, [1, 60], { level: 'advanced' }),
  RL_EMAIL_IP_PER_HOUR: limit(10, [0, 60], { level: 'advanced', ...off }),
  RL_EMAIL_GLOBAL_PER_HOUR: limit(30, [1, 600], { level: 'advanced' }),
  RL_HEALTH_PER_MINUTE: limit(30, [5, 600], { level: 'advanced' }),
  RL_HEALTH_CONCURRENCY: limit(2, [1, 4], { level: 'advanced' }),
  RL_EVENT_LOOP_LIMIT_MS: limit(1000, [200, 10000], { level: 'advanced' })
})

export const limitFieldNames = Object.freeze(Object.keys(limitFields))
export const limitDefaults = Object.freeze(Object.fromEntries(limitFieldNames.map(key => [key, limitFields[key].default])))

// Pairs that must not contradict each other: a per-second limit above its
// per-minute limit, or a per-client concurrency above the global one.
export const limitPairs = Object.freeze([
  ['RL_IP_ISSUE_PER_SECOND', 'RL_IP_ISSUE_PER_MINUTE'],
  ['RL_IP_VERIFY_PER_SECOND', 'RL_IP_VERIFY_PER_MINUTE'],
  ['RL_IP_LOGIN_PER_SECOND', 'RL_IP_LOGIN_PER_MINUTE'],
  ['RL_IP_REGENERATE_PER_SECOND', 'RL_IP_REGENERATE_PER_MINUTE'],
  ['RL_SESSION_ISSUE_PER_SECOND', 'RL_SESSION_ISSUE_PER_MINUTE'],
  ['RL_GLOBAL_ISSUE_PER_SECOND', 'RL_GLOBAL_ISSUE_PER_MINUTE'],
  ['RL_GLOBAL_VERIFY_PER_SECOND', 'RL_GLOBAL_VERIFY_PER_MINUTE'],
  ['RL_GLOBAL_LOGIN_PER_SECOND', 'RL_GLOBAL_LOGIN_PER_MINUTE'],
  ['RL_GLOBAL_REGENERATE_PER_SECOND', 'RL_GLOBAL_REGENERATE_PER_MINUTE'],
  ['RL_RENDER_PER_SECOND', 'RL_RENDER_PER_MINUTE'],
  ['RL_NATIVE_PER_SECOND', 'RL_NATIVE_PER_MINUTE'],
  ['RL_JS_PER_SECOND', 'RL_JS_PER_MINUTE'],
  ['RL_SLIDER_PER_SECOND', 'RL_SLIDER_PER_MINUTE'],
  ['RL_ALTCHA_PER_SECOND', 'RL_ALTCHA_PER_MINUTE'],
  ['RL_TIANAI_GENERATE_PER_SECOND', 'RL_TIANAI_GENERATE_PER_MINUTE'],
  ['RL_TIANAI_VERIFY_PER_SECOND', 'RL_TIANAI_VERIFY_PER_MINUTE'],
  ['RL_COMMERCIAL_VERIFY_PER_SECOND', 'RL_COMMERCIAL_VERIFY_PER_MINUTE'],
  ['RL_IP_ISSUE_CONCURRENCY', 'RL_GENERATION_CONCURRENCY'],
  ['RL_IP_VERIFY_CONCURRENCY', 'RL_VERIFICATION_CONCURRENCY'],
  ['RL_IP_LOGIN_CONCURRENCY', 'RL_LOGIN_CONCURRENCY']
])

// Local CAPTCHA work that shares the parent generation budget
// (RL_RENDER_*), with its own provider budget and weight.
export const localResources = Object.freeze({
  native: Object.freeze({ prefix: 'RL_NATIVE', weight: 'RL_WEIGHT_NATIVE' }),
  js: Object.freeze({ prefix: 'RL_JS', weight: 'RL_WEIGHT_JS' }),
  slider: Object.freeze({ prefix: 'RL_SLIDER', weight: 'RL_WEIGHT_SLIDER' }),
  altcha: Object.freeze({ prefix: 'RL_ALTCHA', weight: 'RL_WEIGHT_ALTCHA' }),
  tianai: Object.freeze({ prefix: 'RL_TIANAI_GENERATE', weight: 'RL_WEIGHT_TIANAI' })
})

// Fixed ceilings of internal state (not configurable).
export const stateCeilings = Object.freeze({
  trackedClients: 8192,
  trackedSessions: 4096,
  queued: 64,
  recentEvents: 50
})
