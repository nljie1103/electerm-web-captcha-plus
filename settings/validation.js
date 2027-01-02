// Server-side validation of managed security settings (see schema.js).
import { parseCaptchaTypes } from '../captcha/types.js'
import { hostnameFields, parseHostnames } from '../captcha/hostnames.js'
import { parseMfaMode, parseTianaiMode, parseTianaiTypes } from '../captcha/tianai-policy.js'
import { parseWhitelist } from './ip-whitelist.js'
import { securityFields } from './schema.js'
import { validateLimitField } from '../limits/policy.js'

const flag = message => (value) => {
  if (!['0', '1'].includes(value)) throw new TypeError(message)
}
const loginGuardLimit = (key, value) => {
  const [min, max] = securityFields[key].range
  if (!/^[0-9]{1,5}$/.test(value) || +value < min || +value > max) throw new TypeError('Invalid login protection limit')
}
// A whole number of the field's range, in the unit its name says.
const inRange = (key, value) => {
  const [min, max] = securityFields[key].range
  if (!/^[0-9]{1,4}$/.test(value) || +value < min || +value > max) throw Object.assign(new TypeError('Out of range: ' + key), { code: 'out-of-range', field: key })
}
const port = (value) => {
  if (!/^[0-9]{1,5}$/.test(value) || +value < 1 || +value > 65535) throw new TypeError('Invalid port')
}

// Field-specific rules; every other field only has the generic limits below.
const rules = {
  ENABLE_LOGIN_IP_BAN: flag('Invalid login protection flag'),
  ENABLE_LOGIN_GLOBAL_PAUSE: flag('Invalid login protection flag'),
  ...Object.fromEntries(Object.keys(securityFields)
    .filter(key => securityFields[key].range && securityFields[key].group === 'guard')
    .map(key => [key, value => loginGuardLimit(key, value)])),
  // Rate limits: whole numbers in range; contradictions between fields are
  // checked on the complete policy (limits/policy.js) when it is prepared.
  ...Object.fromEntries(Object.keys(securityFields)
    .filter(key => securityFields[key].group === 'limits')
    .map(key => [key, value => validateLimitField(key, value)])),
  ENABLE_IP_WHITELIST: flag('Invalid flag'),
  IP_WHITELIST: parseWhitelist,
  CAPTCHA_TYPE: parseCaptchaTypes,
  TIANAI_TYPE: parseTianaiTypes,
  TIANAI_MODE: parseTianaiMode,
  MFA_MODE: parseMfaMode,
  ENABLE_CONSOLE_PASSWORD: flag('Invalid flag'),
  ...Object.fromEntries(Object.keys(securityFields)
    .filter(key => ['validity', 'factor'].includes(securityFields[key].group))
    .map(key => [key, value => inRange(key, value)])),
  ENABLE_EMAIL_2FA: flag('Invalid flag'),
  ENABLE_TOTP: flag('Invalid flag'),
  TIANAI_IDLE_SLEEP: flag('Invalid flag'),
  CAPTCHA_HEALTH_MONITOR: flag('Invalid flag'),
  CAPTCHA_AUTO_RECOVERY: flag('Invalid flag'),
  CAPTCHA_FAILOVER: flag('Invalid flag'),
  CAPTCHA_FAILOVER_REACHABILITY: flag('Invalid flag'),
  SMTP_PORT: port,
  ...Object.fromEntries(hostnameFields.map(key => [key, parseHostnames])),
  TENCENT_REGION: (value) => {
    if (!['cn', 'intl'].includes(value)) throw new TypeError('Invalid Tencent region')
  }
}

// Validate one login-protection field; other keys are ignored.
export function validateLoginGuardField(key, value) {
  if (securityFields[key]?.group === 'guard') rules[key](value)
}

// Validate a partial or complete set of managed settings. Throws TypeError
// (or the provider parser's error) on the first invalid field.
export function validateSettings(value) {
  if (!value || typeof value !== 'object' || Array.isArray(value)) throw new TypeError('Invalid settings')
  for (const [key, v] of Object.entries(value)) {
    if (!Object.hasOwn(securityFields, key) || typeof v !== 'string' || v.length > 4096 || /[\0\n\r]/.test(v)) {
      throw new TypeError('Invalid settings field')
    }
    rules[key]?.(v)
  }
}
