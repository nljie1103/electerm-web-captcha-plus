// Reading, checking and saving the security policy, the audit log, TOTP
// enrollment and recovery codes.
import QRCode from 'qrcode'
import { Secret } from 'otpauth'
import { enabled, route } from './context.js'
import { limitWarnings } from '../../limits/policy.js'
import { logFailure } from '../../failure-log.js'
import { createTotp } from '../../login/totp.js'
import { smtpFailure } from '../../login/smtp.js'
import { needsEmailEnrollment } from '../email-enrollment.js'
import { policyChanges } from '../policy-changes.js'
import { enrollmentHostname, totpEnrollment } from '../totp-label.js'

// How long a save waits for the host to end sessions; what is left is retried.
const endingMs = 5000
const needsTotpEnrollment = (before, after) => enabled(after.ENABLE_TOTP) && (!enabled(before.ENABLE_TOTP) || before.TOTP_SECRET !== after.TOTP_SECRET)

export function mountPolicy(app, ctx) {
  const { bootstrap, candidate, change, changeLimit, consoleSessions, enrollment, err, failed, manage, movesSecret, open, proofLimit, runtime, snapshot, tests, testResults } = ctx
  // A save that carries a one-time code is an attempt at that code.
  const saveLimit = (req, res, next) => (req.body.totpCode !== undefined || req.body.emailCode !== undefined ? proofLimit : changeLimit)(req, res, next)
  // Provider health and the Tianai runtime: states, times and fixed codes
  // only (no keys, tokens, answers or addresses).
  app.get(route + '/api/health', ...manage, (req, res) => {
    res.json(runtime.health?.() || { policy: null, providers: {}, tianai: null })
  })
  // Rate limiting and resource protection: limits, use, concurrency and
  // rejection counts with fixed reasons; never an address or a session.
  app.get(route + '/api/limits', ...manage, (req, res) => {
    res.json(runtime.limits?.() || null)
  })
  app.get(route + '/api', ...manage, (req, res) => {
    let store
    try {
      store = open()
      res.json(snapshot(store, req))
    } catch (e) {
      logFailure('settings', 'storage-unavailable', e)
      err(res, 503, 'storage-unavailable')
    } finally {
      store?.close()
    }
  })
  app.get(route + '/api/audit', ...manage, (req, res) => {
    let store
    try {
      store = open()
      res.json({ entries: store.listAudit(req.query.before === undefined ? Number.MAX_SAFE_INTEGER : Number(req.query.before), req.query.limit === undefined ? 50 : Number(req.query.limit)) })
    } catch (e) {
      if (!(e instanceof TypeError)) logFailure('settings', 'audit-unavailable', e)
      err(res, e instanceof TypeError ? 400 : 503, 'audit-unavailable')
    } finally {
      store?.close()
    }
  })
  app.post(route + '/api/seed', ...change, changeLimit, async (req, res) => {
    try {
      const secret = new Secret({ size: 20 })
      const { name, uri } = totpEnrollment(secret, enrollmentHostname(bootstrap.PUBLIC_ORIGIN, req.headers.host))
      res.json({ secret: secret.base32, name, qr: await QRCode.toDataURL(uri, { width: 200, margin: 2 }) })
    } catch (e) {
      logFailure('settings', 'qr-unavailable', e)
      err(res, 503, 'qr-unavailable')
    }
  })
  app.post(route + '/api/check', ...change, changeLimit, (req, res) => {
    let store
    try {
      store = open()
      const { before, effective } = candidate(store, req.body)
      const emailConfirmation = needsEmailEnrollment(before, effective)
      const totpConfirmation = needsTotpEnrollment(before, effective)
      res.json({
        valid: true,
        limitWarnings: limitWarnings(effective),
        emailConfirmation,
        totpConfirmation,
        // Signed-in browsers this change would end, this one included or not.
        sessions: runtime.previewSessions(req, effective, { email: emailConfirmation, totp: totpConfirmation })
      })
    } catch (e) { failed(res, e) } finally {
      store?.close()
    }
  })
  app.post(route + '/api/email', ...change, changeLimit, async (req, res) => {
    let store, effective
    try {
      store = open()
      const next = candidate(store, req.body)
      if (movesSecret(req, next.before, req.body.patch)) return err(res, 403, 'password-verification-required')
      effective = next.effective
    } catch (e) { return failed(res, e) } finally {
      store?.close()
    }
    try {
      const result = await enrollment.start(req, req.body.revision, effective, { lang: req.body.lang })
      if (result.status !== 200) return err(res.set('Retry-After', '60'), result.status, 'email-rate-limited')
      try {
        const a = open()
        try {
          a.recordAudit('email-enrollment-send', req.body.revision)
        } finally { a.close() }
      } catch (e) {
        // The code was sent; a failed audit write must not hide that.
        logFailure('settings', 'audit-write-failed', e)
      }
      res.json({ id: result.id, expiresIn: result.expiresIn })
    } catch (e) {
      const code = smtpFailure(e)
      logFailure('settings', code, e)
      err(res, 503, code)
    }
  })
  app.post(route + '/api/save', ...change, saveLimit, async (req, res) => {
    let store
    try {
      store = open()
      const body = req.body
      const { before: prior, effective: checked } = candidate(store, body)
      if (movesSecret(req, prior, body.patch)) return err(res, 403, 'password-verification-required')
      store.close()
      store = null
      await runtime.ready(checked, prior)
      store = open()
      const { before, effective, restore } = candidate(store, body)
      if (needsEmailEnrollment(before, effective) && !enrollment.verify(req, body.revision, effective, body.emailId, body.emailCode)) return err(res, 422, 'email-confirmation-required')
      const totpProved = needsTotpEnrollment(before, effective)
      if (totpProved) {
        if (typeof body.totpCode !== 'string' || !/^\d{6}$/.test(body.totpCode) || createTotp(effective.TOTP_SECRET).validate({ token: body.totpCode, window: 1 }) === null) return err(res, 422, 'totp-confirmation-required')
      }
      // Prepare all providers before committing. No awaits between durable
      // revision commit and publication of the new immutable policy.
      const next = runtime.prepare(effective, body.revision + 1)
      if (restore) store.restore(body.revision)
      else store.save(body.revision, body.patch)
      runtime.activate(next)
      // Whoever is in the console without having given the password gives it
      // now, the sender of this request included.
      const changes = policyChanges(before, effective)
      if (changes.includes('console-password-enabled')) consoleSessions.clear()
      if (needsEmailEnrollment(before, effective)) changes.push('email-enrollment-verified')
      try {
        const at = Date.now()
        store.recordAudits(changes.map(event => ({ event, at })), store.read().revision)
      } catch (e) {
        // The settings are already saved and active.
        logFailure('settings', 'audit-write-failed', e)
      }
      enrollment.clear()
      tests.clear()
      testResults.clear()
      // Sessions that do not meet the new policy end now, through the host. This
      // one is answered first. A host that does not answer is asked again later.
      const ending = runtime.enforceSessions(req, { email: needsEmailEnrollment(before, effective), totp: totpProved })
      const sessions = await Promise.race([ending, new Promise(resolve => setTimeout(() => resolve(runtime.endingSessions()), endingMs).unref())])
      if (sessions.own) res.once('close', () => runtime.endOwnSession(req))
      res.json({ ...snapshot(store, req), sessions })
    } catch (e) { failed(res, e) } finally {
      store?.close()
    }
  })
  app.post(route + '/api/recovery', ...change, proofLimit, (req, res) => {
    let store
    try {
      store = open()
      const current = store.read()
      const effective = { ...bootstrap, ...current.value }
      if (current.revision !== req.body.revision || current.revision !== runtime.revision()) return err(res, 409, 'restart-required')
      if (!enabled(effective.ENABLE_TOTP) || typeof req.body.totpCode !== 'string' || !/^\d{6}$/.test(req.body.totpCode) || createTotp(effective.TOTP_SECRET).validate({ token: req.body.totpCode, window: 1 }) === null) return err(res, 422, 'totp-confirmation-required')
      res.json({ codes: store.generateRecoveryCodes(current.revision, effective.TOTP_SECRET) })
    } catch (e) { failed(res, e) } finally {
      store?.close()
    }
  })
}
