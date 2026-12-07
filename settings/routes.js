import { createHash, timingSafeEqual } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { isAbsolute, resolve, relative, sep } from 'node:path'
import { realpathSync, existsSync } from 'node:fs'
import { openSecurityStore, managedSecurityFields, validate } from './store.js'
import { createEmailEnrollment, needsEmailEnrollment } from './email-enrollment.js'
import { createLoginMfa, createTotp } from '../login-mfa.js'
import { Secret } from 'otpauth'

const route = '/captcha-settings'
const files = Object.fromEntries(['index.html', 'settings.js', 'settings.css', 'fields.js'].map(name => [name, fileURLToPath(new URL(name, import.meta.url))]))
const secrets = new Set(['SMTP_PASS', 'TOTP_SECRET', 'TENCENT_SECRET_KEY', 'TENCENT_SECRET_ID', 'TENCENT_APP_SECRET', 'GEETEST_KEY', 'TURNSTILE_SECRET_KEY', 'HCAPTCHA_SECRET_KEY', 'RECAPTCHA_API_KEY'])
const defaults = { CAPTCHA_TYPE: 'none', TIANAI_TYPE: 'SLIDER', TIANAI_MODE: 'random', TENCENT_REGION: 'cn', ENABLE_EMAIL_2FA: '0', SMTP_PORT: '587', ENABLE_TOTP: '0', MFA_MODE: 'all', RECAPTCHA_MIN_SCORE: '0.5' }
const digest = value => createHash('sha256').update(value).digest()
const enabled = value => ['1', 'true'].includes(value)
const object = v => v && typeof v === 'object' && !Array.isArray(v)
const sessionBinding = req => (req.headers.cookie || '').split(';').map(s => s.trim()).find(s => /^electerm_session=[a-f0-9]{64}$/.test(s))

export function readManagedSettings (env) {
  if (!env.CAPTCHA_SETTINGS_DIR) return { env, revision: null }
  if (!env.ENABLE_AUTH || !env.SERVER_PASS?.trim()) throw new Error('CAPTCHA_SETTINGS_DIR requires host authentication')
  if (!['1','true'].includes(env.ENABLE_AUTH)) throw new Error('Managed CAPTCHA settings require ENABLE_AUTH=1')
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
    createLoginMfa(effective)
    return { env: effective, revision }
  } finally { store.close() }
}

export function mountSettings (app, requireSession, bootstrap, runtime, options = {}) {
  if (runtime.revision() === null) return
  // The host's requireSession is a no-op when host authentication is off.
  // Require the actual host process to use the same authentication settings.
  if (!['1','true'].includes(process.env.ENABLE_AUTH) || process.env.SERVER_PASS !== bootstrap.SERVER_PASS) throw new Error('Managed settings require matching host authentication')
  const dir = bootstrap.CAPTCHA_SETTINGS_DIR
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
      'Content-Security-Policy': "default-src 'none'; script-src 'self'; style-src 'self'; connect-src 'self'; img-src 'self' data:; base-uri 'none'; form-action 'none'; frame-ancestors 'none'"
    })
    next()
  }
  const protect = [headers, requireSession, (req, res, next) => {
    if (!sessionBinding(req)) return err(res, 401, 'session-required')
    next()
  }]
  function reauthorize (req, res, next) {
    if (!req.is('application/json') || !object(req.body)) return err(res, 415, 'json-required')
    const now = Date.now()
    attempts = attempts.filter(time => time > now - 60000)
    if (attempts.length >= 10) return err(res.set('Retry-After','60'),429,'reauth-rate-limited')
    const password = req.body.password
    if (typeof password !== 'string' || password.length > 4096 || !timingSafeEqual(passwordHash, digest(password))) {
      attempts.push(now)
      return err(res, 403, 'incorrect-password')
    }
    next()
  }
  function proofLimit (req,res,next) {
    const now=Date.now()
    proofAttempts=proofAttempts.filter(t=>t>now-60000)
    if(proofAttempts.length>=10)return err(res.set('Retry-After','60'),429,'reauth-rate-limited')
    proofAttempts.push(now)
    next()
  }
  function snapshot (store) {
    const { revision, value } = store.read()
    const effective = { ...defaults, ...bootstrap, ...value }
    const settings = {}
    const configuredSecrets = {}
    for (const key of managedSecurityFields) {
      if (secrets.has(key)) configuredSecrets[key] = !!effective[key]
      else settings[key] = String(effective[key] ?? '')
    }
    for (const key of ['ENABLE_TOTP','ENABLE_EMAIL_2FA']) settings[key] = enabled(settings[key]) ? '1' : '0'
    const runningRevision = runtime.revision()
    return { revision, runningRevision, restartRequired: revision !== runningRevision, settings, configuredSecrets, hasPrevious: store.hasPrevious(), tianaiConfigured: !!bootstrap.TIANAI_TOKEN, recoveryCount: store.recoveryCount(), authEnabled: true }
  }
  function candidate (store, body) {
    const current = store.read()
    if (!Number.isSafeInteger(body.revision) || current.revision !== body.revision) throw Object.assign(new Error(), { code: 'revision' })
    const restore = body.restore === true
    if (!restore && !object(body.patch)) throw new TypeError()
    if (restore && !store.hasPrevious()) throw Object.assign(new Error(), { code: 'previous' })
    if (!restore) validate(body.patch)
    const before = { ...bootstrap, ...current.value }
    const next = restore ? store.readPrevious() : { ...current.value, ...body.patch }
    const effective = { ...bootstrap, ...next }
    createLoginMfa(effective, options)
    return { before, effective, restore }
  }
  function failed (res, error) {
    if (error.code === 'revision' || error.code === 'PLUS_REVISION_CONFLICT') return err(res,409,'revision-conflict')
    if (error.code === 'previous') return err(res,409,'no-previous')
    if (error instanceof TypeError || error instanceof RangeError) return err(res,400,'invalid-configuration')
    // Provider/config constructors can throw plain Error; never send secrets in messages.
    return err(res,400,'invalid-or-unavailable-configuration')
  }

  const base = (bootstrap.BASE_PATH || '').replace(/\/$/, '')
  app.get(route, ...protect, (req,res) => {
    if (!req.path.endsWith('/')) return res.redirect(302, base + route + '/')
    res.sendFile(files['index.html'])
  })
  for (const name of ['settings.js','settings.css','fields.js']) app.get(route+'/'+name, ...protect, (req,res) => res.sendFile(files[name]))
  app.get(route+'/api', ...protect, (req,res) => {
    let store
    try { store=open(); res.json(snapshot(store)) } catch { err(res,503,'storage-unavailable') } finally { store?.close() }
  })
  app.post(route+'/api/seed', ...protect, reauthorize, (req,res) => {
    res.json({ secret:new Secret({size:20}).base32 })
  })
  app.post(route+'/api/check', ...protect, reauthorize, (req,res) => {
    let store
    try {
      store=open()
      const { before,effective }=candidate(store,req.body)
      res.json({ valid:true, emailConfirmation:needsEmailEnrollment(before,effective), totpConfirmation:enabled(effective.ENABLE_TOTP)&&(!enabled(before.ENABLE_TOTP)||before.TOTP_SECRET!==effective.TOTP_SECRET) })
    } catch(e) { failed(res,e) } finally { store?.close() }
  })
  app.post(route+'/api/email', ...protect, reauthorize, async (req,res) => {
    let store, effective
    try { store=open(); ({ effective }=candidate(store,req.body)) } catch(e) { return failed(res,e) } finally { store?.close() }
    try {
      const result=await enrollment.start(req,req.body.revision,effective)
      if (result.status!==200) return err(res.set('Retry-After','60'),result.status,'email-rate-limited')
      res.json({id:result.id,expiresIn:result.expiresIn})
    } catch { err(res,503,'email-unavailable') }
  })
  app.post(route+'/api/save', ...protect, reauthorize, proofLimit, (req,res) => {
    let store
    try {
      store=open()
      const body=req.body
      const { before,effective,restore }=candidate(store,body)
      if (needsEmailEnrollment(before,effective) && !enrollment.verify(req,body.revision,effective,body.emailId,body.emailCode)) return err(res,422,'email-confirmation-required')
      if (enabled(effective.ENABLE_TOTP) && (!enabled(before.ENABLE_TOTP)||before.TOTP_SECRET!==effective.TOTP_SECRET)) {
        if (typeof body.totpCode!=='string' || !/^\d{6}$/.test(body.totpCode) || createTotp(effective.TOTP_SECRET).validate({token:body.totpCode,window:1})===null) return err(res,422,'totp-confirmation-required')
      }
      // Prepare all providers before committing. No awaits between durable
      // revision commit and publication of the new immutable policy.
      const next = runtime.prepare(effective, body.revision + 1)
      if (restore) store.restore(body.revision)
      else store.save(body.revision,body.patch)
      runtime.activate(next)
      enrollment.clear()
      res.json(snapshot(store))
    } catch(e) { failed(res,e) } finally { store?.close() }
  })
  app.post(route+'/api/recovery', ...protect, reauthorize, proofLimit, (req,res) => {
    let store
    try {
      store=open()
      const current=store.read()
      const effective={...bootstrap,...current.value}
      if(current.revision!==req.body.revision||current.revision!==runtime.revision())return err(res,409,'restart-required')
      if(!enabled(effective.ENABLE_TOTP)||typeof req.body.totpCode!=='string'||!/^\d{6}$/.test(req.body.totpCode)||createTotp(effective.TOTP_SECRET).validate({token:req.body.totpCode,window:1})===null)return err(res,422,'totp-confirmation-required')
      res.json({codes:store.generateRecoveryCodes(current.revision,effective.TOTP_SECRET)})
    }catch(e){failed(res,e)}finally{store?.close()}
  })
}
