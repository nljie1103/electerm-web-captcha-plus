// Shared state and middleware for the authenticated management routes
// mounted by settings/routes.js.
import { createHash, timingSafeEqual } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { sessionBinding } from '../../host-compat.js'
import { createEmailEnrollment } from '../email-enrollment.js'
import { credentialStatus, deploymentFieldStatus } from '../field-status.js'
import { hostDeployment } from '../host-deployment.js'
import { managedFields, secretFields, settingDefaults } from '../schema.js'
import { openSecurityStore } from '../store.js'
import { createUpdateQueue } from '../update-queue.js'
import { createReleaseChecker, currentVersion } from '../updates.js'
import { validateSettings } from '../validation.js'

export const route = '/captcha-settings'
export const files = Object.fromEntries(['native.html', 'native.js', 'native.css', 'isolated-test.html', 'isolated-test.js'].map(name => [name, fileURLToPath(new URL('../' + name, import.meta.url))]))
const digest = value => createHash('sha256').update(value).digest()
export const enabled = value => ['1', 'true'].includes(value)
export const object = v => v && typeof v === 'object' && !Array.isArray(v)
export { sessionBinding }

export function createRouteContext(requireSession, bootstrap, runtime, options) {
  const dir = bootstrap.CAPTCHA_SETTINGS_DIR
  const checkRelease = createReleaseChecker({ fetchRelease: options.fetchRelease })
  const updateQueue = createUpdateQueue(dir)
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
    const effective = { ...settingDefaults, ...bootstrap, ...value }
    const settings = {}
    const configuredSecrets = {}
    for (const key of managedFields) {
      if (secretFields.includes(key)) configuredSecrets[key] = !!effective[key]
      else settings[key] = String(effective[key] ?? '')
    }
    for (const key of ['ENABLE_TOTP', 'ENABLE_EMAIL_2FA', 'ENABLE_IP_WHITELIST']) settings[key] = enabled(settings[key]) ? '1' : '0'
    settings.RECAPTCHA_MIN_SCORE = effective.RECAPTCHA_MIN_SCORE || '0.5'
    const runningRevision = runtime.revision()
    return { extensionVersion: currentVersion, host: hostDeployment(), deployment: deploymentFieldStatus(bootstrap), credentialStatus: credentialStatus(bootstrap, value), ipStatus: runtime.ipStatus(req), revision, runningRevision, restartRequired: revision !== runningRevision, settings, configuredSecrets, hasPrevious: store.hasPrevious(), tianaiConfigured: runtime.tianaiMode === 'managed' || !!bootstrap.TIANAI_TOKEN, tianaiMode: runtime.tianaiMode, tianaiService: runtime.tianaiStatus(), environment: runtime.environment?.() || null, hostnames: runtime.hostnames?.(req) || null, recoveryCount: store.recoveryCount(), authEnabled: true }
  }
  function candidate(store, body) {
    const current = store.read()
    if (!Number.isSafeInteger(body.revision) || current.revision !== body.revision) throw Object.assign(new Error(), { code: 'revision' })
    const restore = body.restore === true
    if (!restore && !object(body.patch)) throw new TypeError()
    if (restore && !store.hasPrevious()) throw Object.assign(new Error(), { code: 'previous' })
    if (!restore) validateSettings(body.patch)
    const before = { ...bootstrap, ...current.value }
    const next = restore ? store.readPrevious() : { ...current.value, ...body.patch }
    const effective = { ...bootstrap, ...next }
    runtime.prepare(effective, current.revision + 1)
    return { before, effective, restore }
  }
  function failed(res, error) {
    if (error.code === 'revision' || error.code === 'PLUS_REVISION_CONFLICT') return err(res, 409, 'revision-conflict')
    if (error.code === 'previous') return err(res, 409, 'no-previous')
    if (error.code === 'tianai-not-supported-here') return err(res, 422, 'tianai-not-supported-here')
    if (error.name === 'ProviderUnavailable' && error.provider === 'tianai') return err(res, 400, 'tianai-not-configured')
    // A rate limit out of range or contradicting another: the field is named
    // so the console can mark it; the value is never echoed.
    if (error.code === 'rate-limit-invalid') return res.status(400).json({ error: 'invalid-rate-limit', field: error.field })
    if (error instanceof TypeError || error instanceof RangeError) return err(res, 400, 'invalid-configuration')
    // Provider/config constructors can throw plain Error; never send secrets in messages.
    return err(res, 400, 'invalid-or-unavailable-configuration')
  }
  const base = (bootstrap.BASE_PATH || '').replace(/\/$/, '')
  return {
    requireSession,
    bootstrap,
    runtime,
    options,
    dir,
    base,
    checkRelease,
    updateQueue,
    enrollment,
    // Provider test sessions; saving new settings ends them all.
    tests: new Map(),
    open,
    err,
    headers,
    nativeCsp,
    protect,
    reauthorize,
    proofLimit,
    snapshot,
    candidate,
    failed
  }
}
