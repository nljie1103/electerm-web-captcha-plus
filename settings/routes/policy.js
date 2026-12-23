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
import { enrollmentHostname, totpEnrollment } from '../totp-label.js'

export function mountPolicy(app, ctx) {
  const { bootstrap, candidate, enrollment, err, failed, open, proofLimit, protect, reauthorize, runtime, snapshot, tests } = ctx
  // Provider health and the Tianai runtime: states, times and fixed codes
  // only (no keys, tokens, answers or addresses).
  app.get(route + '/api/health', ...protect, (req, res) => {
    res.json(runtime.health?.() || { policy: null, providers: {}, tianai: null })
  })
  // Rate limiting and resource protection: limits, use, concurrency and
  // rejection counts with fixed reasons; never an address or a session.
  app.get(route + '/api/limits', ...protect, (req, res) => {
    res.json(runtime.limits?.() || null)
  })
  app.get(route + '/api', ...protect, (req, res) => {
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
  app.get(route + '/api/audit', ...protect, (req, res) => {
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
  app.post(route + '/api/seed', ...protect, reauthorize, proofLimit, async (req, res) => {
    try {
      const secret = new Secret({ size: 20 })
      const { name, uri } = totpEnrollment(secret, enrollmentHostname(bootstrap.PUBLIC_ORIGIN, req.headers.host))
      res.json({ secret: secret.base32, name, qr: await QRCode.toDataURL(uri, { width: 200, margin: 2 }) })
    } catch (e) {
      logFailure('settings', 'qr-unavailable', e)
      err(res, 503, 'qr-unavailable')
    }
  })
  app.post(route + '/api/check', ...protect, reauthorize, (req, res) => {
    let store
    try {
      store = open()
      const { before, effective } = candidate(store, req.body)
      res.json({ valid: true, limitWarnings: limitWarnings(effective), emailConfirmation: needsEmailEnrollment(before, effective), totpConfirmation: enabled(effective.ENABLE_TOTP) && (!enabled(before.ENABLE_TOTP) || before.TOTP_SECRET !== effective.TOTP_SECRET) })
    } catch (e) { failed(res, e) } finally {
      store?.close()
    }
  })
  app.post(route + '/api/email', ...protect, reauthorize, async (req, res) => {
    let store, effective
    try {
      store = open();
      ({ effective } = candidate(store, req.body))
    } catch (e) { return failed(res, e) } finally {
      store?.close()
    }
    try {
      const result = await enrollment.start(req, req.body.revision, effective)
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
  app.post(route + '/api/save', ...protect, reauthorize, proofLimit, async (req, res) => {
    let store
    try {
      store = open()
      const body = req.body
      const { before: prior, effective: checked } = candidate(store, body)
      store.close()
      store = null
      await runtime.ready(checked, prior)
      store = open()
      const { before, effective, restore } = candidate(store, body)
      if (needsEmailEnrollment(before, effective) && !enrollment.verify(req, body.revision, effective, body.emailId, body.emailCode)) return err(res, 422, 'email-confirmation-required')
      if (enabled(effective.ENABLE_TOTP) && (!enabled(before.ENABLE_TOTP) || before.TOTP_SECRET !== effective.TOTP_SECRET)) {
        if (typeof body.totpCode !== 'string' || !/^\d{6}$/.test(body.totpCode) || createTotp(effective.TOTP_SECRET).validate({ token: body.totpCode, window: 1 }) === null) return err(res, 422, 'totp-confirmation-required')
      }
      // Prepare all providers before committing. No awaits between durable
      // revision commit and publication of the new immutable policy.
      const next = runtime.prepare(effective, body.revision + 1)
      if (restore) store.restore(body.revision)
      else store.save(body.revision, body.patch)
      runtime.activate(next)
      if ((before.CAPTCHA_FAILOVER || '0') !== (effective.CAPTCHA_FAILOVER || '0')) {
        try {
          store.recordAudit(effective.CAPTCHA_FAILOVER === '1' ? 'captcha-failover-enabled' : 'captcha-failover-disabled', store.read().revision)
        } catch (e) { logFailure('settings', 'audit-write-failed', e) }
      }
      if (needsEmailEnrollment(before, effective)) {
        try {
          store.recordAudit('email-enrollment-verified', store.read().revision)
        } catch (e) {
          // The settings are already saved and active.
          logFailure('settings', 'audit-write-failed', e)
        }
      }
      enrollment.clear()
      tests.clear()
      res.json(snapshot(store, req))
    } catch (e) { failed(res, e) } finally {
      store?.close()
    }
  })
  app.post(route + '/api/recovery', ...protect, reauthorize, proofLimit, (req, res) => {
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
