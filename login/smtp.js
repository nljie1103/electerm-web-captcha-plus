import nodemailer from 'nodemailer'
import { isIP } from 'node:net'
import { mailText } from './mail-text.js'

const address = value => typeof value === 'string' && value.length <= 254 && /^[^\s,;:@<>()[\]\\"]+@[^\s,;:@<>()[\]\\"]+$/.test(value)
/** One plain address: no display name, no list, no header characters. */
export const validRecipient = address

// Checked when the console saves or tests mail settings, field by field, so
// that the console can say which one is wrong. Stored settings of earlier
// versions are not read against these rules. An empty value clears a field.
const smtpRules = {
  SMTP_HOST: value => isIP(value) !== 0 || (value.length <= 253 && /^[a-z0-9](?:[a-z0-9-]*[a-z0-9])?(?:\.[a-z0-9](?:[a-z0-9-]*[a-z0-9])?)*$/i.test(value)),
  SMTP_USER: value => value.length <= 320,
  // An address, or "Display name <address>".
  SMTP_FROM: value => address(/^[^<>,;:@\\"]{0,128}<([^<>]+)>$/.exec(value)?.[1] ?? value),
  AUTH_EMAIL: address
}
export function validateSmtpPatch(patch) {
  for (const [field, valid] of Object.entries(smtpRules)) {
    if (Object.hasOwn(patch, field) && patch[field] !== '' && !valid(patch[field])) throw Object.assign(new TypeError('Invalid ' + field), { code: 'smtp-invalid', field })
  }
}

export function smtpOptions(env) {
  if (!env.SMTP_HOST || !env.AUTH_EMAIL || !env.SMTP_FROM) throw new Error('Email MFA requires SMTP_HOST, AUTH_EMAIL and SMTP_FROM')
  // Single recipient only; no display names, address lists or header controls.
  if (typeof env.AUTH_EMAIL !== 'string' || !/^[^\s,@<>]+@[^\s,@<>]+$/.test(env.AUTH_EMAIL)
    || [0, 10, 13].some(code => String(env.SMTP_FROM).includes(String.fromCharCode(code)))) throw new Error('Invalid email configuration')
  if (!!env.SMTP_USER !== !!env.SMTP_PASS) throw new Error('SMTP_USER and SMTP_PASS must be set together')
  const port = Number(env.SMTP_PORT || 587)
  if (!Number.isInteger(port) || port < 1 || port > 65535) throw new Error('Invalid SMTP_PORT')
  const secure = port === 465
  return {
    host: env.SMTP_HOST,
    port,
    secure,
    requireTLS: !secure,
    auth: env.SMTP_USER ? { user: env.SMTP_USER, pass: env.SMTP_PASS } : undefined,
    connectionTimeout: 10000,
    greetingTimeout: 10000,
    socketTimeout: 15000,
    disableFileAccess: true,
    disableUrlAccess: true
  }
}

export function createMailer(env, createTransport = nodemailer.createTransport) {
  const options = smtpOptions(env)
  return async (subject, text) => {
    const transport = createTransport(options)
    try {
      const result = await transport.sendMail({ from: env.SMTP_FROM, to: env.AUTH_EMAIL, subject, text })
      if (!Array.isArray(result.accepted) || result.accepted.length !== 1 || result.rejected?.length) throw new Error('SMTP recipient rejected')
    } finally {
      transport.close()
    }
  }
}

export async function sendSmtpTest(env, { lang, createTransport } = {}) {
  await createMailer(env, createTransport)(...mailText('test', lang))
}

export function smtpFailure(err) {
  const code = err?.code
  const message = String(err?.message || '')
  if (code === 'EAUTH' || err?.responseCode === 535) return 'smtp-auth'
  if (code === 'EDNS' || code === 'ENOTFOUND' || code === 'EAI_AGAIN') return 'smtp-dns'
  if (code === 'ECONNREFUSED' || /ECONNREFUSED/i.test(message)) return 'smtp-refused'
  if (code === 'ETIMEDOUT' || /timeout/i.test(message)) return 'smtp-timeout'
  if (/certificate|TLS|SSL/i.test(message)) return 'smtp-tls'
  if (code === 'ESOCKET' || code === 'ECONNECTION') return 'smtp-connection'
  if (code === 'EENVELOPE' || err?.responseCode >= 500) return 'smtp-rejected'
  if (/Invalid |SMTP_USER and|Email MFA requires/.test(message)) return 'smtp-config'
  return 'smtp-unavailable'
}
