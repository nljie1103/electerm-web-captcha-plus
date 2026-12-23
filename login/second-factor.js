// The second sign-in step after a correct password: an emailed one-time
// code, an authenticator (TOTP) code or a recovery code, required together
// or as alternatives (MFA_MODE).
import { randomInt } from 'node:crypto'
import { parseMfaMode } from '../captcha/tianai-policy.js'
import { bound, clean, equal, flag, maxEntries, minute, token } from './shared.js'
import { logFailure } from '../failure-log.js'
import { createMailer, smtpOptions } from './smtp.js'
import { createTotp } from './totp.js'
import { createProtection } from '../limits/engine.js'

export function parseSecondFactorPolicy(env) {
  const email = flag(env.ENABLE_EMAIL_2FA)
  const totp = flag(env.ENABLE_TOTP)
  const mfaMode = parseMfaMode(env.MFA_MODE)
  const alternativeMfa = email && totp && mfaMode === 'any'
  return { email, totp, mfaMode, alternativeMfa }
}

export function createSecondFactor(env, { email, totp, alternativeMfa }, { sendEmail, consumeRecoveryCode, consumeTotpStep, securityState = {}, clientKey = req => req.socket.remoteAddress } = {}) {
  // One engine per process (limits/engine.js), shared with the CAPTCHA.
  const limits = securityState.protection ??= createProtection({ env })
  const limitedBy = (res, refused, extra = {}) => res.set('Retry-After', String(refused.retryAfter)).status(refused.status).json({ error: refused.error, ...extra })
  const authenticator = totp ? createTotp(env.TOTP_SECRET) : null
  let mail = sendEmail
  if (email) {
    smtpOptions(env)
    if (!mail) {
      const send = createMailer(env)
      mail = code => send('Electerm Web sign-in code', 'Your sign-in code: ' + code + '. It expires in 5 minutes.')
    }
  }
  const pending = new Map()
  securityState.lastMail ??= 0
  securityState.lastTotpStep ??= -1
  securityState.verificationWindow ??= 0
  securityState.verificationFailures ??= 0
  function pendingResponse(id, entry, res) {
    res.status(202).json({
      challengeId: id,
      expiresInMs: Math.max(0, entry.expires - Date.now()),
      email,
      totp,
      recovery: totp && typeof consumeRecoveryCode === 'function',
      ...(alternativeMfa ? { mode: 'any', emailSent: entry.emailSent === true } : {})
    })
  }
  async function sendAlternativeEmail(req, res, now) {
    if (!alternativeMfa || req.body?.mfaAction !== 'send-email') return res.sendStatus(400)
    const id = req.body?.challengeId
    const entry = pending.get(id)
    if (!bound(entry, req, now) || !entry.ready) return res.sendStatus(401)
    if (entry.emailSent) return pendingResponse(id, entry, res)
    if (entry.sending || now - securityState.lastMail < minute) return res.set('Retry-After', '60').sendStatus(429)
    const allowed = limits.email({ ip: clientKey(req) })
    if (!allowed.ok) return limitedBy(res, allowed)
    entry.sending = true
    securityState.lastMail = now
    const code = String(randomInt(1000000)).padStart(6, '0')
    try {
      await mail(code)
      if (pending.get(id) !== entry || entry.expires <= Date.now()) return res.sendStatus(401)
      entry.code = code
      entry.emailSent = true
      return pendingResponse(id, entry, res)
    } catch (e) {
      logFailure('login', 'email-unavailable', e)
      return res.sendStatus(503)
    } finally {
      entry.sending = false
    }
  }
  async function start(req, res, now) {
    clean(pending, now)
    if (pending.size >= maxEntries || (email && !alternativeMfa && now - securityState.lastMail < minute)) {
      res.set('Retry-After', '60').status(429).json({ error: 'mfa-rate-limited', captchaConsumed: true })
      return
    }
    if (email && !alternativeMfa) {
      const allowed = limits.email({ ip: clientKey(req) })
      if (!allowed.ok) return limitedBy(res, allowed, { captchaConsumed: true })
    }
    const id = token()
    const code = email && !alternativeMfa ? String(randomInt(1000000)).padStart(6, '0') : null
    const entry = { ip: req.socket.remoteAddress, origin: req.headers.origin, expires: now + 5 * minute, code, attempts: 0, ready: !email || alternativeMfa }
    pending.set(id, entry)
    if (email && !alternativeMfa) {
      securityState.lastMail = now
      try {
        await mail(code)
        if (pending.get(id) !== entry || entry.expires <= Date.now()) {
          pending.delete(id)
          res.status(401).json({ error: 'mfa-expired' })
          return
        }
        entry.ready = true
      } catch (e) {
        logFailure('login', 'email-unavailable', e)
        pending.delete(id)
        res.status(503).json({ error: 'email-unavailable', captchaConsumed: true })
        return
      }
    }
    pendingResponse(id, entry, res)
  }
  function hasPending(req, now) {
    const entry = pending.get(req.body?.challengeId)
    return !!(bound(entry, req, now) && entry.ready)
  }
  // Every code check is admitted by the engine first (per client, global,
  // and a stricter global budget for recovery codes); a refusal answers 429
  // and spends none of the challenge's attempts.
  function verify(req, now, res) {
    const id = req.body?.challengeId
    const entry = pending.get(id)
    if (!bound(entry, req, now) || !entry.ready) return false
    const code = req.body?.totpCode
    const recovery = totp && typeof code === 'string' && code.length === 32
    const allowed = limits.mfa({ ip: clientKey(req), recovery })
    if (!allowed.ok) {
      if (res && !res.headersSent) limitedBy(res, allowed)
      return false
    }
    if (now >= securityState.verificationWindow) {
      securityState.verificationWindow = now + minute
      securityState.verificationFailures = 0
    }
    // A single configured identity is shared by all addresses. Limit distributed
    // guessing as well as the per-IP and per-challenge limits.
    if (securityState.verificationFailures >= 20) return false
    securityState.verificationFailures++
    if (++entry.attempts >= 5) pending.delete(id)
    const method = req.body?.mfaMethod
    if (alternativeMfa && !['email', 'totp'].includes(method)) return false
    if (email && (!alternativeMfa || method === 'email')
      && (typeof entry.code !== 'string' || (alternativeMfa && !entry.emailSent) || !equal(entry.code, req.body?.emailCode))) return false
    if (totp && (!alternativeMfa || method === 'totp')) {
      const code = req.body?.totpCode
      if (typeof code !== 'string') return false
      if (code.length === 32 && !/[^a-f0-9]/.test(code) && typeof consumeRecoveryCode === 'function') {
        try {
          if (consumeRecoveryCode(code, env.TOTP_SECRET) !== true) return false
        } catch { return false }
      } else {
        if (code.length !== 6 || /[^0-9]/.test(code)) return false
        const delta = authenticator.validate({ token: code, timestamp: now, window: 1 })
        if (delta === null) return false
        const step = Math.floor(now / 30000) + delta
        if (typeof consumeTotpStep === 'function') {
          try {
            if (consumeTotpStep(authenticator.secret.base32, step) !== true) return false
          } catch { return false }
        } else {
          if (step <= securityState.lastTotpStep) return false
          securityState.lastTotpStep = step
        }
      }
    }
    securityState.verificationFailures--
    pending.delete(id)
    return true
  }
  return { start, hasPending, verify, sendAlternativeEmail }
}
