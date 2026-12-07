import nodemailer from 'nodemailer'

export function smtpOptions (env) {
  if (!env.SMTP_HOST || !env.AUTH_EMAIL || !env.SMTP_FROM) throw new Error('Email MFA requires SMTP_HOST, AUTH_EMAIL and SMTP_FROM')
  // Single recipient only; no display names, address lists or header controls.
  if (typeof env.AUTH_EMAIL !== 'string' || !/^[^\s,@<>]+@[^\s,@<>]+$/.test(env.AUTH_EMAIL) ||
    [0, 10, 13].some(code => String(env.SMTP_FROM).includes(String.fromCharCode(code)))) throw new Error('Invalid email configuration')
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

export function createMailer (env, createTransport = nodemailer.createTransport) {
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

export async function sendSmtpTest (env) {
  await createMailer(env)('Electerm Web Plus email test', 'This is a requested configuration test. No login code is included.')
}

export function smtpFailure (err) {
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
