import { createHash, randomBytes, randomInt, timingSafeEqual } from 'node:crypto'
import { mailLanguage, mailText } from '../login/mail-text.js'
import { createMailer, smtpOptions } from '../login/smtp.js'

export const mailFields = Object.freeze(['SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASS', 'SMTP_FROM', 'AUTH_EMAIL'])
const enabled = value => ['1', 'true'].includes(value)
const fingerprint = env => createHash('sha256').update(JSON.stringify(mailFields.map(key => env[key] || ''))).digest('hex')

export function needsEmailEnrollment(before, after) {
  return enabled(after.ENABLE_EMAIL_2FA) && (!enabled(before.ENABLE_EMAIL_2FA) || fingerprint(before) !== fingerprint(after))
}

export async function sendEnrollmentMail(env, code, lang) {
  await createMailer(env)(...mailText('binding', lang, code, 300))
}

export function createEmailEnrollment({ send = sendEnrollmentMail, now = Date.now } = {}) {
  let entry
  let lastSend = -Infinity
  let sending = false
  const bound = (req, revision) => entry && entry.revision === revision && entry.expires > now()
    && entry.cookie === req.headers.cookie && entry.origin === req.headers.origin && entry.ip === req.socket.remoteAddress
  return {
    async start(req, revision, effective, { lang } = {}) {
      if (sending || now() - lastSend < 60000) return { status: 429 }
      smtpOptions(effective)
      const code = String(randomInt(1000000)).padStart(6, '0')
      const id = randomBytes(32).toString('hex')
      const digest = createHash('sha256').update(id + code).digest()
      entry = null
      sending = true
      lastSend = now()
      try {
        await send(effective, code, mailLanguage(lang ?? req.headers['accept-language']))
        entry = { id, digest, revision, fingerprint: fingerprint(effective), cookie: req.headers.cookie, ip: req.socket.remoteAddress, origin: req.headers.origin, expires: now() + 300000, attempts: 0 }
        return { status: 200, id, expiresIn: 300 }
      } finally { sending = false }
    },
    verify(req, revision, effective, id, code) {
      if (!bound(req, revision) || id !== entry.id || fingerprint(effective) !== entry.fingerprint) return false
      if (++entry.attempts >= 5) {
        const current = entry
        entry = null
        return typeof code === 'string' && /^[0-9]{6}$/.test(code) && timingSafeEqual(current.digest, createHash('sha256').update(id + code).digest())
      }
      return typeof code === 'string' && /^[0-9]{6}$/.test(code) && timingSafeEqual(entry.digest, createHash('sha256').update(id + code).digest())
    },
    clear() { entry = null }
  }
}
