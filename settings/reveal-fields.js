import { hiddenDeploymentFields } from './deployment-fields.js'

const hiddenCredentialFields = new Set([
  'TENCENT_APP_SECRET',
  'TENCENT_SECRET_ID',
  'TENCENT_SECRET_KEY',
  'GEETEST_KEY',
  'TURNSTILE_SECRET_KEY',
  'HCAPTCHA_SECRET_KEY',
  'RECAPTCHA_API_KEY',
  'SMTP_PASS',
  'TOTP_SECRET'
])
const present = value => typeof value === 'string' && value.trim().length > 0

// Resolve precisely one allowlisted configured field. Call only after session
// authentication, password reauthorization and revision validation.
export function configuredFieldValue(key, bootstrap, saved) {
  if (typeof key !== 'string') throw new TypeError('Invalid field')
  const deployment = hiddenDeploymentFields.includes(key)
  if (!deployment && !hiddenCredentialFields.has(key)) throw new TypeError('Invalid field')
  const value = !deployment && Object.hasOwn(saved, key)
    ? saved[key]
    : Object.hasOwn(bootstrap, key) ? bootstrap[key] : undefined
  return present(value) ? { value, deployment } : null
}
