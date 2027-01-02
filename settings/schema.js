// The security settings the console manages, and the host-only deployment
// fields it may display. Each field is declared once here: its default, its
// numeric range, whether it is secret and which group or provider it belongs
// to. Every other list of fields is derived from these declarations.
//
// Pure data: the server and the browser bundles both use it. Its one import,
// limits/catalog.js, is pure data too. Server-side validation is in
// validation.js.
import { limitFields } from '../limits/catalog.js'

const field = (defaultValue, options = {}) => Object.freeze({ default: defaultValue, secret: false, ...options })
const secret = (options = {}) => field(undefined, { ...options, secret: true })

export const securityFields = Object.freeze({
  // Login protection (settings/login-guard.js).
  ENABLE_LOGIN_IP_BAN: field('0', { group: 'guard' }),
  LOGIN_IP_FAILURE_LIMIT: field('10', { group: 'guard', range: [2, 100] }),
  LOGIN_IP_WINDOW_SECONDS: field('300', { group: 'guard', range: [10, 3600] }),
  LOGIN_IP_BAN_SECONDS: field('900', { group: 'guard', range: [10, 86400] }),
  ENABLE_LOGIN_GLOBAL_PAUSE: field('0', { group: 'guard' }),
  LOGIN_GLOBAL_FAILURE_LIMIT: field('50', { group: 'guard', range: [5, 1000] }),
  LOGIN_GLOBAL_WINDOW_SECONDS: field('60', { group: 'guard', range: [10, 3600] }),
  LOGIN_GLOBAL_PAUSE_SECONDS: field('60', { group: 'guard', range: [10, 3600] }),
  // Access and CAPTCHA selection.
  ENABLE_IP_WHITELIST: field('0'),
  IP_WHITELIST: field(''),
  CAPTCHA_TYPE: field('none'),
  // How long a CAPTCHA the server accepted counts, for every provider alike
  // (login/validity.js). Never the life of a vendor's token.
  CAPTCHA_VALIDITY_SECONDS: field('120', { group: 'validity', range: [60, 600] }),
  // The password once per Electerm session before the security console opens
  // (settings/console-session.js). The Electerm session itself is always
  // required; no setting turns that off.
  ENABLE_CONSOLE_PASSWORD: field('1', { group: 'console' }),
  TIANAI_TYPE: field('SLIDER'),
  TIANAI_MODE: field('random'),
  // The managed Tianai runtime (runtime/managed-tianai.js): sleep after the
  // idle time, woken by the next login that needs it.
  TIANAI_IDLE_SLEEP: field('1', { group: 'tianai' }),
  TIANAI_IDLE_MINUTES: field('15', { group: 'tianai', range: [5, 120] }),
  // CAPTCHA availability (captcha/health.js). Failover replaces only a
  // provider the monitor confirmed down, slot by slot, and stays off unless
  // the administrator turns it on.
  CAPTCHA_HEALTH_MONITOR: field('1', { group: 'availability' }),
  CAPTCHA_AUTO_RECOVERY: field('1', { group: 'availability' }),
  CAPTCHA_FAILOVER: field('0', { group: 'availability' }),
  CAPTCHA_FAILOVER_REACHABILITY: field('0', { group: 'availability' }),
  CAPTCHA_HEALTH_INTERVAL_SECONDS: field('60', { group: 'availability', range: [15, 3600] }),
  CAPTCHA_HEALTH_TIMEOUT_SECONDS: field('10', { group: 'availability', range: [2, 60] }),
  CAPTCHA_RECOVERY_ATTEMPTS: field('3', { group: 'availability', range: [0, 10] }),
  CAPTCHA_RECOVERY_COOLDOWN_SECONDS: field('300', { group: 'availability', range: [30, 86400] }),
  CAPTCHA_FAILURE_THRESHOLD: field('3', { group: 'availability', range: [2, 10] }),
  CAPTCHA_RECOVERY_THRESHOLD: field('3', { group: 'availability', range: [2, 20] }),
  // Second factor: email one-time codes and an authenticator (TOTP).
  MFA_MODE: field('all'),
  ENABLE_EMAIL_2FA: field('0'),
  SMTP_HOST: field(undefined, { group: 'email' }),
  SMTP_PORT: field('587', { group: 'email' }),
  SMTP_USER: field(undefined, { group: 'email' }),
  SMTP_PASS: secret({ group: 'email' }),
  SMTP_FROM: field(undefined, { group: 'email' }),
  AUTH_EMAIL: field(undefined, { group: 'email' }),
  // Emailed codes (login/second-factor.js). Sending limits are among the rate
  // limits (RL_EMAIL_*); the number of attempts is for the whole second step.
  EMAIL_CODE_SECONDS: field('300', { group: 'factor', range: [60, 600] }),
  EMAIL_RESEND_SECONDS: field('60', { group: 'factor', range: [30, 600] }),
  MFA_MAX_ATTEMPTS: field('5', { group: 'factor', range: [3, 10] }),
  ENABLE_TOTP: field('0'),
  TOTP_SECRET: secret(),
  // Commercial CAPTCHA providers, each in the order the console shows its
  // credentials. TENCENT_REGION selects the API endpoint; not a credential.
  // *_HOSTNAME: the login hostnames the vendor allows (captcha/hostnames.js).
  TENCENT_REGION: field('cn'),
  TENCENT_APP_ID: field(undefined, { provider: 'tencent' }),
  TENCENT_APP_SECRET: secret({ provider: 'tencent' }),
  TENCENT_SECRET_ID: secret({ provider: 'tencent' }),
  TENCENT_SECRET_KEY: secret({ provider: 'tencent' }),
  TENCENT_HOSTNAME: field(undefined, { provider: 'tencent' }),
  GEETEST_ID: field(undefined, { provider: 'geetest' }),
  GEETEST_KEY: secret({ provider: 'geetest' }),
  GEETEST_HOSTNAME: field(undefined, { provider: 'geetest' }),
  TURNSTILE_SITE_KEY: field(undefined, { provider: 'turnstile' }),
  TURNSTILE_SECRET_KEY: secret({ provider: 'turnstile' }),
  TURNSTILE_HOSTNAME: field(undefined, { provider: 'turnstile' }),
  HCAPTCHA_SITE_KEY: field(undefined, { provider: 'hcaptcha' }),
  HCAPTCHA_SECRET_KEY: secret({ provider: 'hcaptcha' }),
  HCAPTCHA_HOSTNAME: field(undefined, { provider: 'hcaptcha' }),
  RECAPTCHA_PROJECT_ID: field(undefined, { provider: 'recaptcha' }),
  RECAPTCHA_SITE_KEY: field(undefined, { provider: 'recaptcha' }),
  RECAPTCHA_API_KEY: secret({ provider: 'recaptcha' }),
  RECAPTCHA_HOSTNAME: field(undefined, { provider: 'recaptcha' }),
  RECAPTCHA_MIN_SCORE: field('0.5', { provider: 'recaptcha' }),
  // Rate limiting and resource protection (limits/catalog.js).
  ...Object.fromEntries(Object.entries(limitFields).map(([key, spec]) => [key, field(spec.default, {
    group: 'limits',
    level: spec.level,
    ...(spec.range ? { range: spec.range } : {}),
    ...(spec.zero ? { zero: spec.zero } : {})
  })]))
})

const keysWhere = test => Object.freeze(Object.keys(securityFields).filter(key => test(securityFields[key])))

// Every field the console may save, in a stable order.
export const managedFields = Object.freeze(Object.keys(securityFields))
// Encrypted at rest and never returned by ordinary API responses.
export const secretFields = keysWhere(spec => spec.secret)
export const settingDefaults = Object.freeze(Object.fromEntries(
  Object.entries(securityFields).filter(([, spec]) => spec.default !== undefined).map(([key, spec]) => [key, spec.default])
))
export const loginGuardDefaults = Object.freeze(Object.fromEntries(
  Object.entries(securityFields).filter(([, spec]) => spec.group === 'guard').map(([key, spec]) => [key, spec.default])
))
export const emailFields = keysWhere(spec => spec.group === 'email')
// What a verified CAPTCHA's validity may be, in seconds.
export const validity = Object.freeze({
  default: Number(securityFields.CAPTCHA_VALIDITY_SECONDS.default),
  min: securityFields.CAPTCHA_VALIDITY_SECONDS.range[0],
  max: securityFields.CAPTCHA_VALIDITY_SECONDS.range[1]
})
// The mail server itself, and the recipient of sign-in codes: saved, tested
// and switched on separately.
export const smtpFields = Object.freeze(emailFields.filter(key => key.startsWith('SMTP_')))
export const factorFields = keysWhere(spec => spec.group === 'factor')
export const availabilityFields = keysWhere(spec => spec.group === 'availability')
export const tianaiRuntimeFields = keysWhere(spec => spec.group === 'tianai')
export const rateLimitFields = keysWhere(spec => spec.group === 'limits')

// Credentials per commercial provider, in declaration order.
export const commercialFields = Object.freeze(Object.fromEntries(
  ['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'].map(provider => [provider, keysWhere(spec => spec.provider === provider)])
))

// Host-only deployment settings. They come from the host environment, are
// never editable in the browser, and the hidden ones are shown only as
// configured or missing.
export const deploymentFields = Object.freeze({
  visible: Object.freeze(['HOST', 'PORT', 'BASE_PATH', 'PUBLIC_ORIGIN', 'ENABLE_AUTH', 'DISABLE_LOCAL_TERMINAL', 'PLUS_LOGIN_IP_SOURCE']),
  hidden: Object.freeze(['SERVER_PASS', 'SERVER_USER', 'DB_PATH', 'CAPTCHA_SETTINGS_DIR', 'PLUS_TRUSTED_PROXY_IPS', 'TIANAI_URL', 'TIANAI_TOKEN'])
})
// Host-only secrets that may appear in credential status, never their value.
export const hostSecretFields = Object.freeze(['TIANAI_TOKEN'])

export const isSecretField = key => secretFields.includes(key) || hostSecretFields.includes(key)
