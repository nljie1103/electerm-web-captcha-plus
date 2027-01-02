// Shared state and middleware for the authenticated management routes
// mounted by settings/routes.js.
import { fileURLToPath } from 'node:url'
import { sessionBinding } from '../../host-compat.js'
import { createConsoleSessions } from '../console-session.js'
import { createEmailEnrollment } from '../email-enrollment.js'
import { credentialStatus, deploymentFieldStatus } from '../field-status.js'
import { hostDeployment } from '../host-deployment.js'
import { managedFields, secretFields, settingDefaults } from '../schema.js'
import { openSecurityStore } from '../store.js'
import { createUpdateQueue } from '../update-queue.js'
import { createReleaseChecker, currentVersion } from '../updates.js'
import { validateSettings } from '../validation.js'
import { validateSmtpPatch } from '../../login/smtp.js'

export const route = '/captcha-settings'
export const files = Object.fromEntries(['native.html', 'native.js', 'native.css', 'test-window.html', 'isolated-test.js'].map(name => [name, fileURLToPath(new URL('../' + name, import.meta.url))]))
export const enabled = value => ['1', 'true'].includes(value)
export const object = v => v && typeof v === 'object' && !Array.isArray(v)
export { sessionBinding }

export function createRouteContext(requireSession, bootstrap, runtime, options) {
  const dir = bootstrap.CAPTCHA_SETTINGS_DIR
  const checkRelease = createReleaseChecker({ fetchRelease: options.fetchRelease })
  const updateQueue = createUpdateQueue(dir)
  const enrollment = createEmailEnrollment({ send: options.sendEnrollment })
  const consoleSessions = createConsoleSessions({ password: bootstrap.SERVER_PASS, now: options.now })
  // The host has one account, and that account administers the deployment.
  const administrator = bootstrap.SERVER_USER || 'default_user'
  const open = () => {
    runtime.endTemporary?.()
    return openSecurityStore(dir)
  }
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
  // Every page and every API of the console starts here: the host's own check
  // of the Electerm session (and, for anything but reading, of the request's
  // origin), then the one identity that administers this deployment.
  const protect = [headers, requireSession, (req, res, next) => {
    // A session that a stricter policy ended stays refused here, also if the
    // host could not be told (login/sessions.js).
    if (!sessionBinding(req) || runtime.sessionRefused?.(req)) return err(res, 401, 'session-required')
    if (req.auth?.id !== administrator) return err(res, 403, 'administrator-required')
    next()
  }]
  const who = req => ({ binding: sessionBinding(req), identity: req.auth.id })
  // The active policy decides, never the request. Anything but an explicit
  // '0' means the password is required.
  const passwordRequired = () => runtime.consolePassword() !== false
  const access = req => ({ passwordRequired: passwordRequired(), passwordVerified: consoleSessions.verified(who(req)) })
  // All of the console's data and operations.
  function authorized(req, res, next) {
    const { passwordRequired: required, passwordVerified } = access(req)
    if (required && !passwordVerified) return err(res, 403, 'console-password-required')
    next()
  }
  // Showing a stored secret in plain text and starting a task on the host:
  // a session alone is not enough, whatever the setting. The password is
  // asked for once per session, not once per operation.
  function elevated(req, res, next) {
    if (!consoleSessions.verified(who(req))) return err(res, 403, 'password-verification-required')
    next()
  }
  // Every request that changes something carries JSON, which a cross-site
  // form cannot send; the host has already compared the origin.
  function json(req, res, next) {
    if (!req.is('application/json') || !object(req.body)) return err(res, 415, 'json-required')
    next()
  }
  const limiter = (limit, code) => {
    let recent = []
    return (req, res, next) => {
      const now = Date.now()
      recent = recent.filter(t => t > now - 60000)
      if (recent.length >= limit) return err(res.set('Retry-After', String(Math.max(1, Math.ceil((recent[recent.length - limit] + 60000 - now) / 1000)))), 429, code)
      recent.push(now)
      next()
    }
  }
  const manage = [...protect, authorized]
  const change = [...manage, json]
  // Operations that check a one-time code cannot be used to guess it.
  const proofLimit = limiter(10, 'operation-rate-limited')
  const changeLimit = limiter(60, 'operation-rate-limited')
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
    // Made in the host terminal and ended by this service (settings/captcha-change.js).
    const change = store.captchaChange()
    const temporaryCaptcha = change?.state === 'active' && change.expiresAt ? { providers: change.providers, expiresAt: change.expiresAt } : null
    return { extensionVersion: currentVersion, host: hostDeployment(), deployment: deploymentFieldStatus(bootstrap), credentialStatus: credentialStatus(bootstrap, value), ipStatus: runtime.ipStatus(req), revision, runningRevision, restartRequired: revision !== runningRevision, temporaryCaptcha, settings, configuredSecrets, hasPrevious: store.hasPrevious(), tianaiConfigured: runtime.tianaiMode === 'managed' || !!bootstrap.TIANAI_TOKEN, tianaiMode: runtime.tianaiMode, tianaiService: runtime.tianaiStatus(), environment: runtime.environment?.() || null, hostnames: runtime.hostnames?.() || null, recoveryCount: store.recoveryCount(), authEnabled: true }
  }
  function candidate(store, body) {
    const current = store.read()
    if (!Number.isSafeInteger(body.revision) || current.revision !== body.revision) throw Object.assign(new Error(), { code: 'revision' })
    const restore = body.restore === true
    if (!restore && !object(body.patch)) throw new TypeError()
    if (restore && !store.hasPrevious()) throw Object.assign(new Error(), { code: 'previous' })
    if (!restore) {
      validateSettings(body.patch)
      validateSmtpPatch(body.patch)
    }
    const before = { ...bootstrap, ...current.value }
    const next = restore ? store.readPrevious() : { ...current.value, ...body.patch }
    const effective = { ...bootstrap, ...next }
    runtime.prepare(effective, current.revision + 1)
    return { before, effective, restore }
  }
  // A stored SMTP password would go to a server it was never given for: the
  // administrator enters it again or shows that this is not just an open
  // session (elevated).
  const movesSecret = (req, before, patch) => !!before.SMTP_PASS && !!patch && Object.hasOwn(patch, 'SMTP_HOST')
    && patch.SMTP_HOST !== before.SMTP_HOST && !Object.hasOwn(patch, 'SMTP_PASS') && !consoleSessions.verified(who(req))
  function failed(res, error) {
    if (error.code === 'revision' || error.code === 'PLUS_REVISION_CONFLICT') return err(res, 409, 'revision-conflict')
    if (error.code === 'previous') return err(res, 409, 'no-previous')
    if (error.code === 'tianai-not-supported-here') return err(res, 422, 'tianai-not-supported-here')
    if (error.name === 'ProviderUnavailable' && error.provider === 'tianai') return err(res, 400, 'tianai-not-configured')
    // A rate limit out of range or contradicting another: the field is named
    // so the console can mark it; the value is never echoed.
    if (error.code === 'rate-limit-invalid') return res.status(400).json({ error: 'invalid-rate-limit', field: error.field })
    if (error.code === 'out-of-range' || error.code === 'smtp-invalid') return res.status(400).json({ error: error.code, field: error.field })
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
    // Provider test sessions and what the last one showed; saving new
    // settings ends them all.
    tests: new Map(),
    testResults: new Map(),
    movesSecret,
    consoleSessions,
    access,
    who,
    open,
    err,
    headers,
    protect,
    manage,
    change,
    elevated,
    json,
    proofLimit,
    changeLimit,
    snapshot,
    candidate,
    failed
  }
}
