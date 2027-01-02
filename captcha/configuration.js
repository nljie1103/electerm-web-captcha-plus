// The commercial providers' adapters and what each needs before it can be
// used, judged from the saved settings alone: nothing here sends a request.
import { createHash } from 'node:crypto'
import { createGeeTest, validateTencentConfig } from './cloud.js'
import { createHCaptcha } from './hcaptcha.js'
import { createRecaptcha } from './recaptcha.js'
import { createTurnstile } from './turnstile.js'
import { securityFields } from '../settings/schema.js'

const adapters = Object.freeze({ geetest: createGeeTest, turnstile: createTurnstile, hcaptcha: createHCaptcha, recaptcha: createRecaptcha })
export const cloudTypes = new Set(['tencent', 'geetest', 'turnstile', 'hcaptcha', 'recaptcha'])

// Throws when the settings are not usable. Null for Tencent: its settings are
// checked here, its SDK is loaded with the first challenge.
export function createCloudAdapter(provider, env, request) {
  if (provider === 'tencent') {
    validateTencentConfig(env)
    return null
  }
  return adapters[provider](env, request)
}

// The credentials a provider needs. Which hostnames it allows is optional.
export const credentialFields = provider => Object.keys(securityFields)
  .filter(name => securityFields[name].provider === provider && securityFields[name].default === undefined && !name.endsWith('_HOSTNAME'))

// Names a provider's settings without showing them: what was observed or probed
// under other ones does not count (captcha/health.js, captcha/outcomes.js).
const fieldsOf = Object.fromEntries([...cloudTypes].map(provider => [provider, Object.keys(securityFields).filter(name => securityFields[name].provider === provider)]))
export const providerFingerprint = (env, provider) => createHash('sha256').update(JSON.stringify((fieldsOf[provider] || []).map(name => [name, env[name] ?? '']))).digest('hex')

// These two are not accepted without the hostnames they may be solved on.
const hostnames = { turnstile: 'TURNSTILE_HOSTNAME', recaptcha: 'RECAPTCHA_HOSTNAME' }

// { state: 'none' | 'incomplete' | 'invalid' | 'configured', missing: [field names] };
// never a value.
export function configurationState(provider, env) {
  const fields = [...credentialFields(provider), ...(hostnames[provider] ? [hostnames[provider]] : [])]
  const missing = fields.filter(name => !String(env[name] ?? '').trim())
  if (missing.length) return { state: missing.length === fields.length ? 'none' : 'incomplete', missing }
  try {
    createCloudAdapter(provider, env)
    return { state: 'configured', missing }
  } catch { return { state: 'invalid', missing } }
}
