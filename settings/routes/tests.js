// CAPTCHA and SMTP tests. CAPTCHA tests run in an engine of their own, with
// their own challenges and receipts: nothing in here can issue an Electerm
// session, a sign-in receipt or a change of settings.
//
// A test goes through separate stages, and only the server decides the last
// two (testResults, shown by the console):
//   configuration  the saved settings make a valid provider;
//   connectivity   this server reaches the vendor (and the vendor accepts
//                  the credentials, where it documents a way to ask);
//   widget         the browser says the vendor's widget is there;
//   challenge      the browser delivered a proof;
//   verification   the vendor accepted that proof when this server asked;
//   complete       the receipt for all parts was accepted, once.
import { object, route, sessionBinding } from './context.js'
import { parseCaptchaTypes } from '../../captcha/types.js'
import { sendSmtpTest, smtpFailure, validateSmtpPatch, validRecipient } from '../../login/smtp.js'
import { mailLanguage } from '../../login/mail-text.js'
import { smtpFields } from '../schema.js'
import { logFailure } from '../../failure-log.js'
import { openSecurityStore } from '../store.js'
import { validateSettings } from '../validation.js'

const testMinutes = 30
// Test messages: not faster than one in 15 seconds, and few enough in an
// hour that the console is no way to send mail.
const smtpSpacing = 15_000
const smtpPerHour = 10

export function mountTests(app, ctx) {
  const { bootstrap, change, dir, err, failed, manage, movesSecret, open, options, requireSession, runtime, tests, testResults } = ctx
  const cancelled = new Map()
  const requestIdValid = id => typeof id === 'string' && /^[a-f0-9]{32}$/.test(id)
  const cancellationKey = (binding, body) => binding + ':' + body.revision + ':' + body.requestId
  function pruneTests(now) {
    for (const map of [tests, testResults]) for (const [key, entry] of map) if (entry.expires <= now) map.delete(key)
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
  let smtpBusy = false, smtpSent = []
  app.post(route + '/api/smtp-test', ...change, async (req, res) => {
    const now = Date.now()
    smtpSent = smtpSent.filter(at => at > now - 3_600_000)
    const wait = Math.max(
      smtpSent.length ? smtpSent.at(-1) + smtpSpacing - now : 0,
      smtpSent.length >= smtpPerHour ? smtpSent[smtpSent.length - smtpPerHour] + 3_600_000 - now : 0
    )
    if (smtpBusy || wait > 0) return err(res.set('Retry-After', String(Math.max(1, Math.ceil(wait / 1000)))), 429, 'test-rate-limited')
    let store, effective, revision
    try {
      store = open()
      const saved = store.read()
      revision = saved.revision
      if (revision !== req.body.revision) return err(res, 409, 'revision-conflict')
      const patch = req.body.patch || {}
      if (!object(patch) || Object.keys(patch).some(k => !smtpFields.includes(k))) return err(res, 400, 'invalid-configuration')
      validateSettings(patch)
      validateSmtpPatch(patch)
      const before = { ...bootstrap, ...saved.value }
      if (movesSecret(req, before, patch)) return err(res, 403, 'password-verification-required')
      const recipient = req.body.recipient ?? before.AUTH_EMAIL
      if (!validRecipient(recipient)) return res.status(400).json({ error: 'smtp-invalid', field: 'recipient' })
      effective = { ...before, ...patch, AUTH_EMAIL: recipient }
      store.recordAudit('smtp-test-start', revision)
    } catch (e) { return failed(res, e) } finally {
      store?.close()
    }
    smtpBusy = true
    smtpSent.push(now)
    let success = false
    try {
      await (options.testEmail || sendSmtpTest)(effective, { lang: mailLanguage(req.body.lang) })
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

  // What the console shows about a test. `passed` for verification and
  // complete is written only from this server's own checks below.
  function partOf(entry, key) {
    return entry.result.parts.find(part => part.key === key)
  }
  async function checkConnectivity(entry) {
    await Promise.all(entry.result.parts.map(async (part) => {
      const answer = await entry.engine.connectivity(part.provider)
      part.connectivity = { ok: 'passed', local: 'local', unchecked: 'unchecked', config: 'failed', unavailable: 'failed' }[answer.result] || 'unknown'
      if (answer.code && part.connectivity !== 'passed') part.connectivityCode = answer.result === 'config' ? 'credentials-rejected' : String(answer.code).slice(0, 40)
    }))
  }
  app.get(route + '/api/test/status', ...manage, (req, res) => {
    pruneTests(Date.now())
    const entry = testResults.get(sessionBinding(req))
    if (!entry || (req.query.requestId !== undefined && entry.requestId !== req.query.requestId)) return err(res, 404, 'test-expired')
    res.json({ requestId: entry.requestId, revision: entry.revision, active: tests.get(sessionBinding(req))?.requestId === entry.requestId, ...entry.result })
  })
  // Tests run in a separate engine and cannot issue Electerm sessions.
  app.post(route + '/api/test/start', ...change, async (req, res) => {
    const body = req.body
    // Without a revision the settings are tested as they are saved now; the
    // answer says which revision that is.
    if (!(body.revision === undefined || Number.isSafeInteger(body.revision)) || typeof body.provider !== 'string' || !requestIdValid(body.requestId)) return err(res, 400, 'invalid-test-request')
    const binding = sessionBinding(req), now = Date.now()
    pruneTests(now)
    if (cancelled.has(cancellationKey(binding, body))) return err(res, 410, 'test-expired')
    testStarts = testStarts.filter(t => t > now - 60000)
    if (testBusy >= 4 || testStarts.length >= 30 || tests.get(binding)?.busy || (!tests.has(binding) && tests.size >= 64)) return err(res.set('Retry-After', '5'), 429, 'test-rate-limited')
    let store, effective
    try {
      store = open()
      const saved = store.read()
      body.revision ??= saved.revision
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
    const result = { startedAt: now, configuration: 'passed', parts: [], complete: 'waiting' }
    const entry = { engine, result, revision: body.revision, requestId: body.requestId, expires: now + testMinutes * 60000, busy: true }
    tests.set(binding, entry)
    testResults.set(binding, entry)
    testStarts.push(now)
    testBusy++
    try {
      await runtime.ready(effective)
      if (!currentTest(binding, entry)) return err(res, 409, 'revision-conflict')
      req.body = {}
      const json = res.json.bind(res)
      res.json = (data) => {
        if (res.statusCode === 200) {
          for (const part of data.challenges || [data]) result.parts.push({ key: part.answerKey || part.type, provider: part.type, connectivity: 'checking', widget: 'waiting', challenge: 'waiting', verification: 'waiting' })
        }
        return json(res.statusCode === 200 ? { ...data, revision: entry.revision } : data)
      }
      await engine.challenge(req, res, binding)
    } catch { if (!res.headersSent)err(res, 503, 'test-provider-unavailable') } finally {
      entry.busy = false
      testBusy--
      if (res.statusCode !== 200) {
        if (tests.get(binding) === entry) tests.delete(binding)
        if (testResults.get(binding) === entry) testResults.delete(binding)
      }
    }
    if (result.parts.length) checkConnectivity(entry).catch(e => logFailure('settings', 'test-connectivity', e))
  })
  // Several parts may be verified side by side, as on the login page; the
  // engine refuses a second request for the same part itself.
  app.post(route + '/api/test/action', ...change, async (req, res) => {
    const binding = sessionBinding(req), body = req.body
    if (!['verify', 'retry', 'finish', 'cancel', 'report'].includes(body.action) || !Number.isSafeInteger(body.revision) || !requestIdValid(body.requestId)) return err(res, 400, 'invalid-test-request')
    pruneTests(Date.now())
    const entry = tests.get(binding)
    if (body.action === 'cancel') {
      if (entry?.requestId === body.requestId && entry.revision === body.revision) {
        tests.delete(binding)
        testResults.delete(binding)
      }
      cancelled.set(cancellationKey(binding, body), Date.now() + 120000)
      while (cancelled.size > 256)cancelled.delete(cancelled.keys().next().value)
      return res.json({ ok: true })
    }
    try {
      if (!entry || entry.requestId !== body.requestId || entry.revision !== body.revision || !currentTest(binding, entry)) return err(res, 410, 'test-expired')
      if (body.action === 'report') {
        const part = partOf(entry, body.part)
        if (!part || !['ready', 'failed'].includes(body.state) || (body.code !== undefined && !(typeof body.code === 'string' && /^[a-z0-9-]{1,40}$/.test(body.code)))) return err(res, 400, 'invalid-test-request')
        const code = body.code || 'widget-error'
        if (body.state === 'ready') Object.assign(part, { widget: 'passed', widgetCode: undefined })
        else if (part.widget !== 'passed') Object.assign(part, { widget: 'failed', widgetCode: code })
        // Shown, then failed before it delivered a proof. After a proof the
        // failure is the verification's, which this server records itself.
        else if (part.challenge === 'waiting') Object.assign(part, { challenge: 'failed', challengeCode: code })
        return res.json({ ok: true })
      }
      if (body.action === 'retry') {
        const part = partOf(entry, body.retryPart)
        if (part) Object.assign(part, { widget: 'waiting', widgetCode: undefined, challenge: 'waiting', challengeCode: undefined, verification: 'waiting', verificationCode: undefined })
        return await entry.engine.challenge(req, res, binding)
      }
      const part = body.action === 'verify' ? partOf(entry, body.part) : null
      // Refused before the vendor was asked: as if it had not been sent.
      const before = part && { challenge: part.challenge, challengeCode: part.challengeCode, verification: part.verification, verificationCode: part.verificationCode }
      if (part) Object.assign(part, { challenge: 'passed', challengeCode: undefined, verification: 'checking', verificationCode: undefined })
      const result = body.action === 'verify'
        ? await entry.engine.verifyCaptchaPart(req, Date.now(), binding)
        : await entry.engine.verifyCaptcha(req, Date.now(), binding)
      // Recheck the host session, exact test identity and durable revision
      // after the asynchronous provider request has completed.
      return requireSession(req, res, () => {
        if (!currentTest(binding, entry)) return err(res, 410, 'test-expired')
        if (body.action === 'verify') {
          const { status, ...data } = result
          if (part && status === 200) part.verification = 'passed'
          else if (part && ![409, 429].includes(status)) Object.assign(part, { verification: 'failed', verificationCode: data.error || 'rejected' })
          else if (part) Object.assign(part, before)
          return res.status(status).json(data)
        }
        if (result !== true) return err(res, 401, 'test-proof-rejected')
        entry.result.complete = 'passed'
        entry.result.finishedAt = Date.now()
        tests.delete(binding)
        return res.json({ verified: true, revision: entry.revision })
      })
    } catch { if (!res.headersSent)err(res, 503, 'test-provider-unavailable') }
  })
}
