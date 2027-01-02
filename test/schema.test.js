import test from 'node:test'
import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import { commercialFields, deploymentFields, emailFields, loginGuardDefaults, managedFields, secretFields, settingDefaults } from '../settings/schema.js'
import { validateLoginGuardField, validateSettings } from '../settings/validation.js'
import { emailFields as emailLabels, providerFields } from '../ui/security-form-fields.js'
import { limitDefaults, limitFieldNames } from '../limits/catalog.js'

// The field lists that were hard-coded in several modules before v0.7.3.
// The schema must keep producing exactly these sets.
const legacyManaged = [
  'ENABLE_LOGIN_IP_BAN',
  'LOGIN_IP_FAILURE_LIMIT',
  'LOGIN_IP_WINDOW_SECONDS',
  'LOGIN_IP_BAN_SECONDS',
  'ENABLE_LOGIN_GLOBAL_PAUSE',
  'LOGIN_GLOBAL_FAILURE_LIMIT',
  'LOGIN_GLOBAL_WINDOW_SECONDS',
  'LOGIN_GLOBAL_PAUSE_SECONDS',
  'ENABLE_IP_WHITELIST',
  'IP_WHITELIST',
  'CAPTCHA_TYPE',
  'ENABLE_EMAIL_2FA',
  'SMTP_HOST',
  'SMTP_PORT',
  'SMTP_USER',
  'SMTP_PASS',
  'SMTP_FROM',
  'AUTH_EMAIL',
  'ENABLE_TOTP',
  'TOTP_SECRET',
  'TENCENT_REGION',
  'TENCENT_APP_ID',
  'TENCENT_SECRET_ID',
  'TENCENT_SECRET_KEY',
  'TENCENT_APP_SECRET',
  'GEETEST_ID',
  'GEETEST_KEY',
  'TIANAI_TYPE',
  'TIANAI_MODE',
  'TIANAI_IDLE_SLEEP',
  'TIANAI_IDLE_MINUTES',
  'CAPTCHA_HEALTH_MONITOR',
  'CAPTCHA_AUTO_RECOVERY',
  'CAPTCHA_FAILOVER',
  'CAPTCHA_FAILOVER_REACHABILITY',
  'CAPTCHA_HEALTH_INTERVAL_SECONDS',
  'CAPTCHA_HEALTH_TIMEOUT_SECONDS',
  'CAPTCHA_RECOVERY_ATTEMPTS',
  'CAPTCHA_RECOVERY_COOLDOWN_SECONDS',
  'CAPTCHA_FAILURE_THRESHOLD',
  'CAPTCHA_RECOVERY_THRESHOLD',
  'MFA_MODE',
  'TURNSTILE_SITE_KEY',
  'TURNSTILE_SECRET_KEY',
  'TURNSTILE_HOSTNAME',
  'HCAPTCHA_SITE_KEY',
  'HCAPTCHA_SECRET_KEY',
  'RECAPTCHA_PROJECT_ID',
  'RECAPTCHA_SITE_KEY',
  'RECAPTCHA_API_KEY',
  'RECAPTCHA_HOSTNAME',
  'RECAPTCHA_MIN_SCORE',
  // v0.14.1: login hostnames for the providers that had no such field.
  'TENCENT_HOSTNAME',
  'GEETEST_HOSTNAME',
  'HCAPTCHA_HOSTNAME',
  // v0.15.0: CAPTCHA validity, the console's entry password, emailed codes.
  'CAPTCHA_VALIDITY_SECONDS',
  'ENABLE_CONSOLE_PASSWORD',
  'EMAIL_CODE_SECONDS',
  'EMAIL_RESEND_SECONDS',
  'MFA_MAX_ATTEMPTS',
  // v0.12.0: rate limiting and resource protection (limits/catalog.js).
  ...limitFieldNames
]
const legacySecrets = ['SMTP_PASS', 'TOTP_SECRET', 'TENCENT_SECRET_KEY', 'TENCENT_SECRET_ID', 'TENCENT_APP_SECRET', 'GEETEST_KEY', 'TURNSTILE_SECRET_KEY', 'HCAPTCHA_SECRET_KEY', 'RECAPTCHA_API_KEY']
const legacyDefaults = {
  ENABLE_LOGIN_IP_BAN: '0',
  LOGIN_IP_FAILURE_LIMIT: '10',
  LOGIN_IP_WINDOW_SECONDS: '300',
  LOGIN_IP_BAN_SECONDS: '900',
  ENABLE_LOGIN_GLOBAL_PAUSE: '0',
  LOGIN_GLOBAL_FAILURE_LIMIT: '50',
  LOGIN_GLOBAL_WINDOW_SECONDS: '60',
  LOGIN_GLOBAL_PAUSE_SECONDS: '60',
  ENABLE_IP_WHITELIST: '0',
  IP_WHITELIST: '',
  CAPTCHA_TYPE: 'none',
  TIANAI_TYPE: 'SLIDER',
  TIANAI_MODE: 'random',
  // v0.10.0: Tianai runtime and CAPTCHA availability. Failover is opt-in.
  TIANAI_IDLE_SLEEP: '1',
  TIANAI_IDLE_MINUTES: '15',
  CAPTCHA_HEALTH_MONITOR: '1',
  CAPTCHA_AUTO_RECOVERY: '1',
  CAPTCHA_FAILOVER: '0',
  CAPTCHA_FAILOVER_REACHABILITY: '0',
  CAPTCHA_HEALTH_INTERVAL_SECONDS: '60',
  CAPTCHA_HEALTH_TIMEOUT_SECONDS: '10',
  CAPTCHA_RECOVERY_ATTEMPTS: '3',
  CAPTCHA_RECOVERY_COOLDOWN_SECONDS: '300',
  CAPTCHA_FAILURE_THRESHOLD: '3',
  CAPTCHA_RECOVERY_THRESHOLD: '3',
  TENCENT_REGION: 'cn',
  ENABLE_EMAIL_2FA: '0',
  SMTP_PORT: '587',
  ENABLE_TOTP: '0',
  MFA_MODE: 'all',
  RECAPTCHA_MIN_SCORE: '0.5',
  // v0.15.0. Existing deployments get the same: two minutes as before, and
  // the password once on entering the console.
  CAPTCHA_VALIDITY_SECONDS: '120',
  ENABLE_CONSOLE_PASSWORD: '1',
  EMAIL_CODE_SECONDS: '300',
  EMAIL_RESEND_SECONDS: '60',
  MFA_MAX_ATTEMPTS: '5',
  ...limitDefaults
}
const sorted = list => [...list].sort()

test('schema keeps the managed, secret and default field sets', () => {
  assert.deepEqual(sorted(managedFields), sorted(legacyManaged))
  assert.equal(new Set(managedFields).size, managedFields.length)
  assert.deepEqual(sorted(secretFields), sorted(legacySecrets))
  assert.deepEqual(settingDefaults, legacyDefaults)
  assert.deepEqual(Object.keys(loginGuardDefaults), legacyManaged.slice(0, 8))
  assert.deepEqual(emailFields, ['SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASS', 'SMTP_FROM', 'AUTH_EMAIL'])
  assert.deepEqual(commercialFields.tencent, ['TENCENT_APP_ID', 'TENCENT_APP_SECRET', 'TENCENT_SECRET_ID', 'TENCENT_SECRET_KEY', 'TENCENT_HOSTNAME'])
  assert.deepEqual(commercialFields.recaptcha, ['RECAPTCHA_PROJECT_ID', 'RECAPTCHA_SITE_KEY', 'RECAPTCHA_API_KEY', 'RECAPTCHA_HOSTNAME', 'RECAPTCHA_MIN_SCORE'])
  // Host-only fields are never managed settings.
  for (const key of [...deploymentFields.visible, ...deploymentFields.hidden]) assert.ok(!managedFields.includes(key), key)
})

test('console field labels cover exactly the schema fields and take secrecy from it', () => {
  for (const [provider, fields] of Object.entries(commercialFields)) {
    assert.deepEqual(providerFields[provider].map(([key]) => key), fields, provider)
  }
  assert.deepEqual(emailLabels.map(([key]) => key), emailFields)
  for (const [key, , , , secret] of [...Object.values(providerFields).flat(), ...emailLabels]) {
    assert.equal(secret, secretFields.includes(key), key)
  }
})

test('.env.example documents every managed field with its default', () => {
  const documented = new Map()
  for (const line of readFileSync(new URL('../.env.example', import.meta.url), 'utf8').split('\n')) {
    const match = /^# ([A-Z0-9_]+)=(.*)$/.exec(line)
    if (match) documented.set(match[1], match[2])
  }
  for (const key of managedFields) {
    assert.ok(documented.has(key), key + ' missing from .env.example')
    if (Object.hasOwn(settingDefaults, key)) assert.equal(documented.get(key), settingDefaults[key], key)
  }
})

test('validation rejects unknown, oversized and out-of-range values', () => {
  assert.doesNotThrow(() => validateSettings({ CAPTCHA_VALIDITY_SECONDS: '60', ENABLE_CONSOLE_PASSWORD: '0', SMTP_PORT: '465', LOGIN_IP_FAILURE_LIMIT: '2', TENCENT_REGION: 'intl', CAPTCHA_TYPE: 'image,altcha' }))
  for (const bad of [
    null,
    [],
    { UNKNOWN: '1' },
    { SERVER_PASS: 'x' },
    { SMTP_HOST: 1 },
    { SMTP_HOST: 'a\nb' },
    { SMTP_HOST: 'a\0' },
    { SMTP_HOST: 'x'.repeat(4097) },
    { SMTP_PORT: '0' },
    { SMTP_PORT: '65536' },
    { ENABLE_TOTP: 'true' },
    { LOGIN_IP_FAILURE_LIMIT: '1' },
    { LOGIN_IP_BAN_SECONDS: '86401' },
    { ENABLE_LOGIN_IP_BAN: '2' },
    { TENCENT_REGION: 'us' },
    { CAPTCHA_TYPE: 'image,image' },
    { TIANAI_MODE: 'some' },
    { MFA_MODE: 'none' },
    ...['', '0', '-120', '59', '601', '120.5', '1e2', ' 120', '120s', 'Infinity', '99999'].map(value => ({ CAPTCHA_VALIDITY_SECONDS: value })),
    { ENABLE_CONSOLE_PASSWORD: 'false' },
    { EMAIL_CODE_SECONDS: '601' },
    { EMAIL_RESEND_SECONDS: '0' },
    { MFA_MAX_ATTEMPTS: '100' }
  ]) assert.throws(() => validateSettings(bad), TypeError, JSON.stringify(bad))
  assert.throws(() => validateLoginGuardField('LOGIN_GLOBAL_WINDOW_SECONDS', '9'), /login protection limit/)
  assert.doesNotThrow(() => validateLoginGuardField('SMTP_PORT', 'not checked here'))
})
