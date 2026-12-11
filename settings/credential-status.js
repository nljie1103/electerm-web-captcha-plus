// An explicit allowlist: never send arbitrary process environment values.
const commercial = Object.freeze({
  tencent: ['TENCENT_APP_ID', 'TENCENT_APP_SECRET', 'TENCENT_SECRET_ID', 'TENCENT_SECRET_KEY'],
  geetest: ['GEETEST_ID', 'GEETEST_KEY'],
  turnstile: ['TURNSTILE_SITE_KEY', 'TURNSTILE_SECRET_KEY', 'TURNSTILE_HOSTNAME'],
  hcaptcha: ['HCAPTCHA_SITE_KEY', 'HCAPTCHA_SECRET_KEY'],
  recaptcha: ['RECAPTCHA_PROJECT_ID', 'RECAPTCHA_SITE_KEY', 'RECAPTCHA_API_KEY', 'RECAPTCHA_HOSTNAME', 'RECAPTCHA_MIN_SCORE']
})
const secrets = new Set(['TENCENT_APP_SECRET', 'TENCENT_SECRET_ID', 'TENCENT_SECRET_KEY', 'GEETEST_KEY', 'TURNSTILE_SECRET_KEY', 'HCAPTCHA_SECRET_KEY', 'RECAPTCHA_API_KEY', 'SMTP_PASS', 'TOTP_SECRET', 'TIANAI_TOKEN'])
const fields = ['TENCENT_REGION', ...Object.values(commercial).flat(), 'SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASS', 'SMTP_FROM', 'AUTH_EMAIL', 'TOTP_SECRET', 'TIANAI_URL', 'TIANAI_TOKEN']
const present = v => typeof v === 'string' && v.trim().length > 0

export function credentialStatus(bootstrap, saved) {
  const status = {}
  for (const key of fields) {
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
      ...(!secrets.has(key) && key !== 'TIANAI_URL' && configured ? { value } : {})
    }
  }
  return status
}

// Reveal only UI-saved credentials of one explicitly selected commercial
// provider. Host environment, authenticator seeds and mail secrets are not
// exportable via this operation.
export function savedCommercialCredentials(provider, saved) {
  if (typeof provider !== 'string' || !Object.hasOwn(commercial, provider)) throw new TypeError('Invalid provider')
  return Object.fromEntries(commercial[provider].filter(key => secrets.has(key) && Object.hasOwn(saved, key) && present(saved[key])).map(key => [key, saved[key]]))
}
