// What the security settings say, for the host terminal (health check,
// backups, Tianai removal). Read-only, and prints one line of JSON without
// any secret, address, hostname or account: fixed names, booleans, counts and
// times. Exit 0 with the summary, 3 when there is no store yet, 4 when the
// database is damaged or its key does not belong to it.
//
//   node scripts/inspect-settings.js [--dir SETTINGS_DIR] [--env-file FILE]
import { existsSync, readFileSync } from 'node:fs'
import { join } from 'node:path'
import { parseArgs, parseEnv } from 'node:util'
import { cloudTypes, credentialFields } from '../captcha/configuration.js'
import { isDue } from '../settings/captcha-change.js'
import { securityFields } from '../settings/schema.js'
import { inspectSecurityStore } from '../settings/store.js'

const { values } = parseArgs({ options: { 'dir': { type: 'string' }, 'env-file': { type: 'string' } } })
const file = values['env-file']
const env = { ...(file && existsSync(file) ? parseEnv(readFileSync(file, 'utf8')) : {}), ...process.env }
const list = value => String(value || '').split(',').map(v => v.trim()).filter(v => v && v !== 'none')
const dir = values.dir || env.CAPTCHA_SETTINGS_DIR || join(env.DB_PATH || 'data', 'captcha-plus')

if (!existsSync(join(dir, 'settings.sqlite')) && !existsSync(join(dir, 'settings.key'))) {
  console.log(JSON.stringify({ present: false, captcha: { types: list(env.CAPTCHA_TYPE), saved: false }, tianai: { external: !!String(env.TIANAI_URL || '').trim() } }))
  process.exit(3)
}
let store
try {
  store = inspectSecurityStore(dir)
} catch {
  console.log(JSON.stringify({ present: true, paired: false }))
  process.exit(4)
}
const effective = { ...env, ...store.value }
const text = name => effective[name] ?? securityFields[name]?.default
const on = name => ['1', 'true'].includes(String(text(name)))

// A provider is configured when every credential it needs is set. Which
// hostnames it allows is optional and never printed.
const providers = Object.fromEntries([...cloudTypes].map((name) => {
  const fields = credentialFields(name)
  const set = fields.filter(field => String(effective[field] ?? '').trim()).length
  return [name, set === 0 ? 'none' : set === fields.length ? 'configured' : 'incomplete']
}))
// A temporary change from the host terminal (settings/captcha-change.js): an
// earlier release would never end it.
const change = store.change?.state === 'active' && store.change.expiresAt ? { providers: store.change.providers, expiresAt: store.change.expiresAt, due: isDue(store.change) } : null
const last = events => store.audit.find(e => events.includes(e.event)) || null
const login = last(['login-success'])
console.log(JSON.stringify({
  present: true,
  paired: true,
  revision: store.revision,
  hasPrevious: store.hasPrevious,
  captcha: { types: list(effective.CAPTCHA_TYPE), saved: store.value.CAPTCHA_TYPE !== undefined },
  providers,
  temporaryCaptchaChange: change,
  failover: on('CAPTCHA_FAILOVER'),
  monitor: on('CAPTCHA_HEALTH_MONITOR'),
  tianai: { external: !!String(effective.TIANAI_URL || '').trim(), sleep: on('TIANAI_IDLE_SLEEP'), idleMinutes: Number(text('TIANAI_IDLE_MINUTES')) || null },
  mfa: {
    mode: String(text('MFA_MODE')),
    email: on('ENABLE_EMAIL_2FA'),
    emailReady: ['SMTP_HOST', 'SMTP_FROM', 'AUTH_EMAIL'].every(name => String(effective[name] ?? '').trim()),
    totp: on('ENABLE_TOTP'),
    totpReady: !!String(effective.TOTP_SECRET ?? '').trim(),
    recoveryCodes: store.recoveryCodes
  },
  guard: { ipBan: on('ENABLE_LOGIN_IP_BAN'), globalPause: on('ENABLE_LOGIN_GLOBAL_PAUSE') },
  whitelist: on('ENABLE_IP_WHITELIST'),
  // A completed sign-in proves the methods in force at that revision.
  login: login ? { at: login.at, current: login.revision === store.revision } : null,
  loginFailure: last(['login-failure'])?.at ?? null
}))
