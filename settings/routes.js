import { createHash, timingSafeEqual } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { isAbsolute, resolve, relative, sep } from 'node:path'
import { realpathSync, existsSync } from 'node:fs'
import { openSecurityStore, managedSecurityFields, validate } from './store.js'
import { createEmailEnrollment, needsEmailEnrollment } from './email-enrollment.js'
import { createLoginMfa, createTotp } from '../login-mfa.js'
import { Secret } from 'otpauth'
import { enrollmentHostname, totpEnrollment } from './totp-label.js'
import QRCode from 'qrcode'
import { loginGuardDefaults } from './login-guard.js'
import { credentialStatus, savedCommercialCredentials } from './credential-status.js'
import { configuredFieldValue } from './reveal-fields.js'
import { sendSmtpTest, smtpFailure } from '../smtp.js'
import { deploymentFieldStatus } from './deployment-fields.js'
import { parseCaptchaTypes } from '../captcha/types.js'
import { createReleaseChecker, currentVersion } from './updates.js'
import { createUpdateQueue } from './update-queue.js'

const route = '/captcha-settings'
const files = Object.fromEntries(['native.html', 'native.js', 'native.css', 'isolated-test.html', 'isolated-test.js'].map(name => [name, fileURLToPath(new URL(name, import.meta.url))]))
const secrets = new Set(['SMTP_PASS', 'TOTP_SECRET', 'TENCENT_SECRET_KEY', 'TENCENT_SECRET_ID', 'TENCENT_APP_SECRET', 'GEETEST_KEY', 'TURNSTILE_SECRET_KEY', 'HCAPTCHA_SECRET_KEY', 'RECAPTCHA_API_KEY'])
const defaults = { ...loginGuardDefaults, ENABLE_IP_WHITELIST: '0', IP_WHITELIST: '', CAPTCHA_TYPE: 'none', TIANAI_TYPE: 'SLIDER', TIANAI_MODE: 'random', TENCENT_REGION: 'cn', ENABLE_EMAIL_2FA: '0', SMTP_PORT: '587', ENABLE_TOTP: '0', MFA_MODE: 'all', RECAPTCHA_MIN_SCORE: '0.5' }
const digest = value => createHash('sha256').update(value).digest()
const enabled = value => ['1', 'true'].includes(value)
const object = v => v && typeof v === 'object' && !Array.isArray(v)
const sessionBinding = req => (req.headers.cookie || '').split(';').map(s => s.trim()).find(s => /^electerm_session=[a-f0-9]{64}$/.test(s))

export function readManagedSettings(env, options) {
  if (!env.CAPTCHA_SETTINGS_DIR) return { env, revision: null }
  if (!env.ENABLE_AUTH || !env.SERVER_PASS?.trim()) throw new Error('CAPTCHA_SETTINGS_DIR requires host authentication')
  if (!['1', 'true'].includes(env.ENABLE_AUTH)) throw new Error('Managed CAPTCHA settings require ENABLE_AUTH=1')
  if (!isAbsolute(env.CAPTCHA_SETTINGS_DIR)) throw new Error('CAPTCHA_SETTINGS_DIR must be an absolute private path')
  const protectedRoots = ['dist/assets', 'src/client/statics', 'node_modules'].map(p => resolve(process.cwd(), p))
  const path = resolve(env.CAPTCHA_SETTINGS_DIR)
  const outside = (child, parent) => {
    const rel = relative(parent, child)
    return rel === '..' || rel.startsWith('..' + sep) || isAbsolute(rel)
  }
  // Do not put private keys under the host's public static roots.
  let ancestor = path
  while (!existsSync(ancestor)) ancestor = resolve(ancestor, '..')
  const canonical = resolve(realpathSync(ancestor), relative(ancestor, path))
  if (protectedRoots.some(root => !outside(path, root) || !outside(canonical, existsSync(root) ? realpathSync(root) : root))) throw new Error('CAPTCHA_SETTINGS_DIR must not be under a public asset root')
  // Never allow a saved policy to change host authentication or service addresses.
  const store = openSecurityStore(env.CAPTCHA_SETTINGS_DIR)
  try {
    const { revision, value } = store.read()
    const effective = { ...env, ...value }
    createLoginMfa(effective, options)
    return { env: effective, revision }
  } finally { store.close() }
}

export function mountSettings(app, requireSession, bootstrap, runtime, options = {}) {
  if (runtime.revision() === null) return
  // The host's requireSession is a no-op when host authentication is off.
  // Require the actual host process to use the same authentication settings.
  if (!['1', 'true'].includes(process.env.ENABLE_AUTH) || process.env.SERVER_PASS !== bootstrap.SERVER_PASS) throw new Error('Managed settings require matching host authentication')
  const dir = bootstrap.CAPTCHA_SETTINGS_DIR
  const checkRelease = createReleaseChecker({ fetchRelease: options.fetchRelease })
  const updateQueue = createUpdateQueue(dir)
  const tests = new Map()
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
  const enrollment = createEmailEnrollment({ send: options.sendEnrollment })
  let attempts = []
  let proofAttempts = []
  const passwordHash = digest(bootstrap.SERVER_PASS)
  const open = () => openSecurityStore(dir)
  const err = (res, status, error) => res.status(status).json({ error })
  const headers = (req, res, next) => {
    res.set({
      'Cache-Control': 'no-store',
      'X-Content-Type-Options': 'nosniff',
      'Referrer-Policy': 'no-referrer',
      'X-Frame-Options': 'DENY',
      'Content-Security-Policy': 'default-src \'none\'; script-src \'self\'; style-src \'self\' \'unsafe-inline\'; connect-src \'self\'; img-src \'self\' data:; base-uri \'none\'; form-action \'none\'; frame-src \'self\'; frame-ancestors \'none\''
    })
    next()
  }
  // Native vendor SDKs are explicitly trusted only on the management page.
  // The local Tianai widget retains its own opaque-origin static frame.
  const vendorOrigins = 'https://challenges.cloudflare.com https://*.hcaptcha.com https://www.google.com https://www.recaptcha.net https://*.gstatic.com https://*.captcha.qcloud.com https://*.qq.com https://*.tencent.com https://global.turing.captcha.gtimg.com https://turing.captcha.gtimg.com https://www.tycaptcha.com https://*.geetest.com https://*.geevisit.com'
  const nativeCsp = 'default-src \'none\'; script-src \'self\' \'wasm-unsafe-eval\' ' + vendorOrigins + '; style-src \'self\' \'unsafe-inline\' ' + vendorOrigins + '; connect-src \'self\' ' + vendorOrigins + '; img-src \'self\' data: blob: ' + vendorOrigins + '; frame-src \'self\' ' + vendorOrigins + '; worker-src \'self\' blob: ' + vendorOrigins + '; font-src \'self\' data: ' + vendorOrigins + '; base-uri \'none\'; form-action \'none\'; frame-ancestors \'none\''
  const protect = [headers, requireSession, (req, res, next) => {
    if (!sessionBinding(req)) return err(res, 401, 'session-required')
    next()
  }]
  function reauthorize(req, res, next) {
    if (!req.is('application/json') || !object(req.body)) return err(res, 415, 'json-required')
    const now = Date.now()
    attempts = attempts.filter(time => time > now - 60000)
    if (attempts.length >= 10) return err(res.set('Retry-After', '60'), 429, 'reauth-rate-limited')
    const password = req.body.password
    if (typeof password !== 'string' || password.length > 4096 || !timingSafeEqual(passwordHash, digest(password))) {
      attempts.push(now)
      return err(res, 403, 'incorrect-password')
    }
    next()
  }
  function proofLimit(req, res, next) {
    const now = Date.now()
    proofAttempts = proofAttempts.filter(t => t > now - 60000)
    if (proofAttempts.length >= 10) return err(res.set('Retry-After', '60'), 429, 'reauth-rate-limited')
    proofAttempts.push(now)
    next()
  }
  function snapshot(store, req) {
    const { revision, value } = store.read()
    const effective = { ...defaults, ...bootstrap, ...value }
    const settings = {}
    const configuredSecrets = {}
    for (const key of managedSecurityFields) {
      if (secrets.has(key)) configuredSecrets[key] = !!effective[key]
      else settings[key] = String(effective[key] ?? '')
    }
    for (const key of ['ENABLE_TOTP', 'ENABLE_EMAIL_2FA', 'ENABLE_IP_WHITELIST']) settings[key] = enabled(settings[key]) ? '1' : '0'
    settings.RECAPTCHA_MIN_SCORE = effective.RECAPTCHA_MIN_SCORE || '0.5'
    const runningRevision = runtime.revision()
    return { extensionVersion: currentVersion, deployment: deploymentFieldStatus(bootstrap), credentialStatus: credentialStatus(bootstrap, value), ipStatus: runtime.ipStatus(req), revision, runningRevision, restartRequired: revision !== runningRevision, settings, configuredSecrets, hasPrevious: store.hasPrevious(), tianaiConfigured: runtime.tianaiMode === 'managed' || !!bootstrap.TIANAI_TOKEN, tianaiMode: runtime.tianaiMode, tianaiService: runtime.tianaiStatus(), recoveryCount: store.recoveryCount(), authEnabled: true }
  }
  function candidate(store, body) {
    const current = store.read()
    if (!Number.isSafeInteger(body.revision) || current.revision !== body.revision) throw Object.assign(new Error(), { code: 'revision' })
    const restore = body.restore === true
    if (!restore && !object(body.patch)) throw new TypeError()
    if (restore && !store.hasPrevious()) throw Object.assign(new Error(), { code: 'previous' })
    if (!restore) validate(body.patch)
    const before = { ...bootstrap, ...current.value }
    const next = restore ? store.readPrevious() : { ...current.value, ...body.patch }
    const effective = { ...bootstrap, ...next }
    runtime.prepare(effective, current.revision + 1)
    return { before, effective, restore }
  }
  function failed(res, error) {
    if (error.code === 'revision' || error.code === 'PLUS_REVISION_CONFLICT') return err(res, 409, 'revision-conflict')
    if (error.code === 'previous') return err(res, 409, 'no-previous')
    if (error instanceof TypeError || error instanceof RangeError) return err(res, 400, 'invalid-configuration')
    // Provider/config constructors can throw plain Error; never send secrets in messages.
    return err(res, 400, 'invalid-or-unavailable-configuration')
  }

  const base = (bootstrap.BASE_PATH || '').replace(/\/$/, '')
  app.get(route, ...protect, (req, res) => {
    if (!req.path.endsWith('/')) return res.redirect(302, base + route + '/')
    res.set('Content-Security-Policy', 'default-src \'none\'; script-src \'self\' \'wasm-unsafe-eval\'; style-src \'self\' \'unsafe-inline\'; connect-src \'self\'; img-src \'self\' data: blob:; frame-src \'self\'; worker-src \'self\' blob:; font-src \'self\' data:; base-uri \'none\'; form-action \'none\'; frame-ancestors \'none\'').sendFile(files['native.html'])
  })
  // Public static sandbox document, no session or credentials needed. The
  // browser enforces opaque origin even if opened outside the parent iframe.
  app.get(route + '/isolated-test.html', headers, (req, res) => {
    res.removeHeader('X-Frame-Options')
    res.set('Content-Security-Policy', nativeCsp.replace('frame-ancestors \'none\'', 'frame-ancestors \'self\'') + '; sandbox allow-scripts allow-forms')
    res.sendFile(files['isolated-test.html'])
  })
  app.get(route + '/test-assets/native.css', headers, (req, res) => res.sendFile(files['native.css']))
  app.get(route + '/isolated-test.js', headers, (req, res) => res.sendFile(files['isolated-test.js']))
  for (const name of ['native.js', 'native.css']) app.get(route + '/' + name, ...protect, (req, res) => res.sendFile(files[name]))
  // Host repair's loopback-only proof probe returns no configuration or IP data.
  app.get(route + '/proxy-check', headers, (req, res) => res.status(runtime.proxyProbe(req) ? 204 : 404).end())
  app.get(route + '/api', ...protect, (req, res) => {
    let store
    try {
      store = open()
      res.json(snapshot(store, req))
    } catch { err(res, 503, 'storage-unavailable') } finally {
      store?.close()
    }
  })
  app.get(route + '/api/update', ...protect, async (_req, res) => {
    try {
      res.json({ ...await checkRelease(), agent: updateQueue.status() })
    } catch { res.status(503).json({ error: 'release-unavailable', currentVersion }) }
  })
  app.get(route + '/api/update/status', ...protect, (_req, res) => res.json(updateQueue.status()))
  app.post(route + '/api/update/start', ...protect, reauthorize, proofLimit, async (req, res) => {
    if (req.body.backupConfirmed !== true) return err(res, 400, 'backup-required')
    try {
      const release = await checkRelease()
      if (!release.updateAvailable || req.body.tag !== release.latest?.tag) return err(res, 409, 'no-stable-update')
      return res.status(202).json(updateQueue.enqueue(release.latest.tag))
    } catch { return err(res, 503, 'update-unavailable-or-busy') }
  })
  app.post(route + '/api/proxy-repair/start', ...protect, reauthorize, proofLimit, (req, res) => {
    if (Object.keys(req.body).sort().join(',') !== 'backupConfirmed,directProxyConfirmed,password' || req.body.backupConfirmed !== true || req.body.directProxyConfirmed !== true) return err(res, 400, 'repair-confirmation-required')
    const agent = updateQueue.status()
    if (!agent.available || !agent.repairDomain) return err(res, 503, 'repair-not-authorized')
    if (req.headers.origin !== 'https://' + agent.repairDomain) return err(res, 403, 'repair-origin-mismatch')
    if (runtime.ipStatus(req).currentIp) return err(res, 409, 'ip-already-verified')
    try {
      return res.status(202).json(updateQueue.enqueueRepair())
    } catch { return err(res, 503, 'repair-unavailable-or-busy') }
  })
  app.get(route + '/api/audit', ...protect, (req, res) => {
    let store
    try {
      store = open()
      res.json({ entries: store.listAudit(req.query.before === undefined ? Number.MAX_SAFE_INTEGER : Number(req.query.before), req.query.limit === undefined ? 50 : Number(req.query.limit)) })
    } catch (e) { err(res, e instanceof TypeError ? 400 : 503, 'audit-unavailable') } finally {
      store?.close()
    }
  })
  app.post(route + '/api/reveal-provider', ...protect, reauthorize, proofLimit, (req, res) => {
    let store
    try {
      store = open()
      const saved = store.read()
      if (saved.revision !== req.body.revision) return err(res, 409, 'revision-conflict')
      const credentials = savedCommercialCredentials(req.body.provider, saved.value)
      store.recordAudit('provider-secret-reveal', saved.revision)
      res.json({ credentials })
    } catch (e) { failed(res, e) } finally {
      store?.close()
    }
  })
  app.post(route + '/api/reveal-field', ...protect, reauthorize, proofLimit, (req, res) => {
    let store
    try {
      store = open()
      const saved = store.read()
      if (saved.revision !== req.body.revision) return err(res, 409, 'revision-conflict')
      const result = configuredFieldValue(req.body.field, bootstrap, saved.value)
      if (!result) return err(res, 404, 'field-not-configured')
      store.recordAudit(result.deployment ? 'deployment-field-reveal' : 'credential-field-reveal', saved.revision)
      res.json({ value: result.value })
    } catch (e) { failed(res, e) } finally {
      store?.close()
    }
  })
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
      if (!object(patch) || Object.keys(patch).some(k => !['SMTP_HOST', 'SMTP_PORT', 'SMTP_USER', 'SMTP_PASS', 'SMTP_FROM', 'AUTH_EMAIL'].includes(k))) return err(res, 400, 'invalid-configuration')
      validate(patch)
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
      } catch { /* The test result stands even if the audit entry cannot be written. */ }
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
  app.post(route + '/api/seed', ...protect, reauthorize, proofLimit, async (req, res) => {
    try {
      const secret = new Secret({ size: 20 })
      const { name, uri } = totpEnrollment(secret, enrollmentHostname(bootstrap.PUBLIC_ORIGIN, req.headers.host))
      res.json({ secret: secret.base32, name, qr: await QRCode.toDataURL(uri, { width: 200, margin: 2 }) })
    } catch { err(res, 503, 'qr-unavailable') }
  })
  app.post(route + '/api/check', ...protect, reauthorize, (req, res) => {
    let store
    try {
      store = open()
      const { before, effective } = candidate(store, req.body)
      res.json({ valid: true, emailConfirmation: needsEmailEnrollment(before, effective), totpConfirmation: enabled(effective.ENABLE_TOTP) && (!enabled(before.ENABLE_TOTP) || before.TOTP_SECRET !== effective.TOTP_SECRET) })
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
      } catch { /* The code was sent; a failed audit write must not hide that. */ }
      res.json({ id: result.id, expiresIn: result.expiresIn })
    } catch (e) { err(res, 503, smtpFailure(e)) }
  })
  app.post(route + '/api/save', ...protect, reauthorize, proofLimit, async (req, res) => {
    let store
    try {
      store = open()
      const body = req.body
      const { effective: checked } = candidate(store, body)
      store.close()
      store = null
      await runtime.ready(checked)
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
      if (needsEmailEnrollment(before, effective)) {
        try {
          store.recordAudit('email-enrollment-verified', store.read().revision)
        } catch { /* The settings are already saved and active. */ }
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
