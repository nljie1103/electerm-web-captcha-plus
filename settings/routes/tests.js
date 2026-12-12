// Provider and SMTP tests. They run in a separate engine and never issue
// host sessions.
import { object, route, sessionBinding } from './context.js'
import { parseCaptchaTypes } from '../../captcha/types.js'
import { sendSmtpTest, smtpFailure } from '../../login/smtp.js'
import { emailFields } from '../schema.js'
import { logFailure } from '../../failure-log.js'
import { openSecurityStore } from '../store.js'
import { validateSettings } from '../validation.js'

export function mountTests(app, ctx) {
  const { bootstrap, dir, err, failed, open, options, protect, reauthorize, requireSession, runtime, tests } = ctx
  const cancelled = new Map()
  const requestIdValid = id => typeof id === 'string' && /^[a-f0-9]{32}$/.test(id)
  const cancellationKey = (binding, body) => binding + ':' + body.revision + ':' + body.requestId
  function pruneTests(now) {
    for (const [key, entry] of tests) if (entry.expires <= now) tests.delete(key)
    for (const [key, expires] of cancelled) if (expires <= now) cancelled.delete(key)
  }
  function currentTest(binding, entry) {
    if (tests.get(binding) !== entry || entry.expires <= Date.now() || runtime.revision() !== entry.revision) return false
    const store = openSecurityStore(dir)
    try {
      return store.read().revision === entry.revision
    } finally { store.close() }
  }
  let testStarts = [], testBusy = 0
  let smtpBusy = false, lastSmtp = 0
  app.post(route + '/api/smtp-test', ...protect, reauthorize, async (req, res) => {
    if (smtpBusy || Date.now() - lastSmtp < 15000) return err(res.set('Retry-After', '15'), 429, 'test-rate-limited')
    let store, effective, revision
    try {
      store = open()
      const saved = store.read()
      revision = saved.revision
      if (revision !== req.body.revision) return err(res, 409, 'revision-conflict')
      const patch = req.body.patch || {}
      if (!object(patch) || Object.keys(patch).some(k => !emailFields.includes(k))) return err(res, 400, 'invalid-configuration')
      validateSettings(patch)
      effective = { ...bootstrap, ...saved.value, ...patch }
      store.recordAudit('smtp-test-start', revision)
    } catch (e) { return failed(res, e) } finally {
      store?.close()
    }
    smtpBusy = true
    lastSmtp = Date.now()
    let success = false
    try {
      await (options.testEmail || sendSmtpTest)(effective)
      success = true
      res.json({ ok: true })
    } catch (e) { err(res, 503, smtpFailure(e)) } finally {
      smtpBusy = false
      try {
        const s = open()
        try {
          s.recordAudit(success ? 'smtp-test-success' : 'smtp-test-failure', revision)
        } finally { s.close() }
      } catch (e) {
        // The test result stands even if the audit entry cannot be written.
        logFailure('settings', 'audit-write-failed', e)
      }
    }
  })
  // Tests run in a separate engine and cannot issue Electerm sessions.
  app.post(route + '/api/test/start', ...protect, async (req, res) => {
    const body = req.body
    if (!req.is('application/json') || !object(body) || !Number.isSafeInteger(body.revision) || typeof body.provider !== 'string' || !requestIdValid(body.requestId)) return err(res, 400, 'invalid-test-request')
    const binding = sessionBinding(req), now = Date.now()
    pruneTests(now)
    if (cancelled.has(cancellationKey(binding, body))) return err(res, 410, 'test-expired')
    testStarts = testStarts.filter(t => t > now - 60000)
    if (testBusy >= 4 || testStarts.length >= 30 || tests.get(binding)?.busy || (!tests.has(binding) && tests.size >= 64)) return err(res.set('Retry-After', '5'), 429, 'test-rate-limited')
    let store, effective
    try {
      store = open()
      const saved = store.read()
      if (saved.revision !== body.revision) return err(res, 409, 'revision-conflict')
      effective = { ...bootstrap, ...saved.value, ENABLE_EMAIL_2FA: '0', ENABLE_TOTP: '0', ENABLE_IP_WHITELIST: '0' }
      if (body.provider) {
        if (parseCaptchaTypes(body.provider).length !== 1) return err(res, 400, 'invalid-test-request')
        effective.CAPTCHA_TYPE = body.provider
      }
      if (!parseCaptchaTypes(effective.CAPTCHA_TYPE).length) return err(res, 400, 'test-no-provider')
    } catch (e) { return failed(res, e) } finally {
      store?.close()
    }
    let engine
    try {
      engine = runtime.testEngine(effective)
    } catch (e) { return failed(res, e) }
    const entry = { engine, revision: body.revision, requestId: body.requestId, expires: now + 30 * 60000, busy: true }
    tests.set(binding, entry)
    testStarts.push(now)
    testBusy++
    try {
      await runtime.ready(effective)
      if (!currentTest(binding, entry)) return err(res, 409, 'revision-conflict')
      req.body = {}
      await engine.challenge(req, res, binding)
    } catch { if (!res.headersSent)err(res, 503, 'test-provider-unavailable') } finally {
      entry.busy = false
      testBusy--
      if (res.statusCode !== 200 && tests.get(binding) === entry)tests.delete(binding)
    }
  })
  app.post(route + '/api/test/action', ...protect, async (req, res) => {
    const binding = sessionBinding(req), body = req.body
    if (!req.is('application/json') || !object(body) || !['verify', 'retry', 'finish', 'cancel'].includes(body.action) || !Number.isSafeInteger(body.revision) || !requestIdValid(body.requestId)) return err(res, 400, 'invalid-test-request')
    pruneTests(Date.now())
    const entry = tests.get(binding)
    if (body.action === 'cancel') {
      if (entry?.requestId === body.requestId && entry.revision === body.revision)tests.delete(binding)
      cancelled.set(cancellationKey(binding, body), Date.now() + 120000)
      while (cancelled.size > 256)cancelled.delete(cancelled.keys().next().value)
      return res.json({ ok: true })
    }
    try {
      if (!entry || entry.requestId !== body.requestId || entry.revision !== body.revision || !currentTest(binding, entry)) return err(res, 410, 'test-expired')
      if (entry.busy) return err(res, 409, 'test-busy')
      entry.busy = true
      try {
        if (body.action === 'retry') return await entry.engine.challenge(req, res, binding)
        const result = body.action === 'verify'
          ? await entry.engine.verifyCaptchaPart(req, Date.now(), binding)
          : await entry.engine.verifyCaptcha(req, Date.now(), binding)
        // Recheck the host session, exact test identity and durable revision
        // after the asynchronous provider request has completed.
        return requireSession(req, res, () => {
          if (!currentTest(binding, entry)) return err(res, 410, 'test-expired')
          if (body.action === 'verify') {
            const { status, ...data } = result
            return res.status(status).json(data)
          }
          tests.delete(binding)
          return result === true ? res.json({ verified: true, revision: entry.revision }) : err(res, 401, 'test-proof-rejected')
        })
      } finally { entry.busy = false }
    } catch { if (!res.headersSent)err(res, 503, 'test-provider-unavailable') }
  })
}
