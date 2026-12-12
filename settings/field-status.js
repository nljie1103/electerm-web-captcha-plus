// What the console may learn about each field: whether it is configured,
// where the value comes from, and (only for non-secret fields) the value.
// Every list is an explicit allowlist from schema.js; arbitrary process
// environment values are never sent to the browser.
import { commercialFields, deploymentFields, emailFields, hostSecretFields, isSecretField, secretFields } from './schema.js'

const present = value => typeof value === 'string' && value.trim().length > 0

// Credential status for the provider and second-factor panels.
const credentialFields = Object.freeze([
  'TENCENT_REGION',
  ...Object.values(commercialFields).flat(),
  ...emailFields,
  'TOTP_SECRET',
  'TIANAI_URL',
  ...hostSecretFields
])

export function credentialStatus(bootstrap, saved) {
  const status = {}
  for (const key of credentialFields) {
    const persisted = Object.hasOwn(saved, key)
    const value = persisted ? saved[key] : bootstrap?.[key]
    if (key === 'RECAPTCHA_MIN_SCORE' && (value === undefined || value === null || value === '')) {
      status[key] = { configured: true, source: 'default', value: '0.5' }
      continue
    }
    const configured = present(value)
    // The host-only Tianai service URL is not a browser setting.
    status[key] = {
      configured,
      source: persisted ? 'saved' : configured ? 'environment' : 'missing',
      ...(!isSecretField(key) && key !== 'TIANAI_URL' && configured ? { value } : {})
    }
  }
  return status
}

// Reveal only UI-saved credentials of one explicitly selected commercial
// provider. Host environment, authenticator seeds and mail secrets are not
// exportable via this operation.
export function savedCommercialCredentials(provider, saved) {
  if (typeof provider !== 'string' || !Object.hasOwn(commercialFields, provider)) throw new TypeError('Invalid provider')
  return Object.fromEntries(commercialFields[provider]
    .filter(key => isSecretField(key) && Object.hasOwn(saved, key) && present(saved[key]))
    .map(key => [key, saved[key]]))
}

// Resolve precisely one allowlisted configured field. Call only after session
// authentication, password reauthorization and revision validation.
export function configuredFieldValue(key, bootstrap, saved) {
  if (typeof key !== 'string') throw new TypeError('Invalid field')
  const deployment = deploymentFields.hidden.includes(key)
  if (!deployment && !secretFields.includes(key)) throw new TypeError('Invalid field')
  const value = !deployment && Object.hasOwn(saved, key)
    ? saved[key]
    : Object.hasOwn(bootstrap, key) ? bootstrap[key] : undefined
  return present(value) ? { value, deployment } : null
}

// Host-only deployment settings: visible values, and configured or missing
// for the hidden ones. Ordinary snapshots never contain private values.
export function deploymentFieldStatus(env) {
  const result = {}
  for (const key of deploymentFields.visible) {
    result[key] = { value: String(env[key] ?? ''), hostOnly: true }
  }
  for (const key of deploymentFields.hidden) {
    result[key] = { configured: present(env[key]), hostOnly: true }
  }
  return result
}
