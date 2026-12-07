import { randomBytes } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { createLoginMfa } from './login-mfa.js'
import { mountSettings, readManagedSettings } from './settings/routes.js'
import { openSecurityStore } from './settings/store.js'
import { existsSync } from 'node:fs'
import { findJava, jar } from './runtime/java.js'
import { createManagedTianai } from './runtime/managed-tianai.js'
import { resolve } from 'node:path'
import { createLoginGuard, loginGuardPolicy } from './settings/login-guard.js'
import { createIpSource, createIpWhitelist } from './settings/ip-whitelist.js'

const cookie = 'electerm_captcha_extension'
const browserKey = req => {
  const value = (req.headers.cookie || '').split(';').map(x => x.trim()).find(x => x.startsWith(cookie + '='))?.slice(cookie.length + 1)
  return /^[a-f0-9]{64}$/.test(value || '') ? value : undefined
}
const assetRoot = fileURLToPath(new URL('./assets/tianai/tac/', import.meta.url))
const assets = ['css/tac.css', 'js/tac.min.js', 'images/logo.png', 'images/dun.jpeg']

export function createExtension (env = process.env, options) {
  const bootstrap = { ...env }
  if (env === process.env && ['1','true'].includes(bootstrap.ENABLE_AUTH) && !bootstrap.CAPTCHA_SETTINGS_DIR) {
    bootstrap.CAPTCHA_SETTINGS_DIR = resolve(bootstrap.DB_PATH || 'data', 'captcha-plus')
  }
  const external = !!(bootstrap.TIANAI_URL || bootstrap.TIANAI_TOKEN)
  const local = !external && !options?.tianaiProvider ? createManagedTianai() : null
  options = { ...options, ...(local ? { tianaiProvider: local } : {}) }
  const managed = readManagedSettings(bootstrap, options)
  const securityState = options?.securityState || {}
  const ipSource = createIpSource(bootstrap)
  const audit = event => {
    if (managed.revision === null) return
    const store = openSecurityStore(bootstrap.CAPTCHA_SETTINGS_DIR)
    try { store.recordAudit(event, store.read().revision) } finally { store.close() }
  }
  const guard = createLoginGuard(managed.env, { audit })
  const prepare = (effective, revision) => {
    loginGuardPolicy(effective)
    const consumeRecoveryCode = revision === null ? options?.consumeRecoveryCode : (code, secret) => {
      const store = openSecurityStore(bootstrap.CAPTCHA_SETTINGS_DIR)
      try {
        if (store.read().revision !== revision) return false
        return store.consumeRecoveryCode(secret, code)
      } finally { store.close() }
    }
    return { env: effective, revision, whitelist: createIpWhitelist(effective, ipSource), mfa: createLoginMfa(effective, { ...options, securityState, consumeRecoveryCode }) }
  }
  let current = prepare(managed.env, managed.revision)
  const managedMode = managed.revision !== null
  const active = managedMode || current.mfa.active || ['ENABLE_IP_WHITELIST','ENABLE_LOGIN_IP_BAN','ENABLE_LOGIN_GLOBAL_PAUSE'].some(k=>['1','true'].includes(managed.env[k]))
  if (!active) return {}
  const base = (bootstrap.BASE_PATH || '').replace(/\/$/, '')
  const requestPolicy = new WeakMap()
  const runtime = {
    revision: () => current.revision,
    prepare,
    ready: async effective => { if (local && (effective.CAPTCHA_TYPE || '').split(',').includes('tianai')) await local.ensure() },
    ipStatus: req => ({ source: ipSource.mode, currentIp: ipSource.resolve(req), matched: !!current.whitelist.matches(req) }),
    testEngine: effective => createLoginMfa(effective, {...options, securityState: { usedProofs: securityState.usedProofs }}),
    tianaiMode: local ? 'managed' : 'external',
    tianaiStatus:()=>local?{mode:'embedded',available:existsSync(jar)&&!!findJava()}:{mode:'external',available:!!bootstrap.TIANAI_TOKEN||!!options.tianaiProvider},
    activate: next => { guard.configure(next.env); current = next }
  }
  return {
    ...(active ? { login: {
      clientFile: fileURLToPath(new URL('form.js', import.meta.url)),
      async challenge (req, res) {
        // All public actions pass through the host's origin check.
        res.set('Cache-Control', 'no-store')
        if (current.whitelist.matches(req)) return res.json({ type:'none', ipWhitelisted:true })
        const { mfa, env } = current
        const key = browserKey(req)
        if (req.body?.action === 'verify') {
          const result = await mfa.verifyCaptchaPart(req, Date.now(), key)
          const { status, ...data } = result
          return res.status(status).json(data)
        }
        if (req.body?.retryPart !== undefined) return mfa.challenge(req, res, key)
        if (req.body?.browser === true && !['none', ''].includes(env.CAPTCHA_TYPE || 'none')) {
          const fresh = key || randomBytes(32).toString('hex')
          res.cookie(cookie, fresh, { httpOnly: true, sameSite: 'strict', secure: req.headers.origin?.startsWith('https://') === true, path: base || '/', maxAge: 30 * 60 * 1000 })
          return mfa.challenge(req, res, fresh)
        }
        return mfa.challenge(req, res)
      },
      async beforePassword (req, signal) {
        const policy = current
        const res = req.res
        const attempt = guard.admit(req, ipSource.resolve(req))
        if (attempt.retry) {
          res.set('Retry-After', String(attempt.retry)).status(429).json({error:attempt.reason})
          return false
        }
        let completed = false
        const finish = () => {
          if (completed) return
          completed = true
          const failed = res.writableFinished && res.statusCode === 401
          attempt.finish(failed)
          try {
            if (failed) audit('login-failure')
            else if (res.writableFinished && res.statusCode === 200 && res.getHeader('Set-Cookie')) audit(requestPolicy.get(req)?.bypass ? 'login-whitelist-success' : 'login-success')
          } catch { /* host owns session issuance */ }
        }
        res.once('finish', finish)
        res.once('close', finish)
        const bypass = req.body?.challengeId === undefined && req.body?.mfaAction === undefined && !!policy.whitelist.matches(req)
        requestPolicy.set(req, { policy, bypass })
        const { mfa } = policy
        if (bypass) return !signal?.aborted
        const ready = req.body?.challengeId !== undefined
          ? mfa.hasPending(req, Date.now())
          : await mfa.verifyCaptcha(req, Date.now(), browserKey(req))
        return ready === true && current === policy && !signal?.aborted
      },
      verify (req, res, signal) {
        const { policy, bypass } = requestPolicy.get(req) || {}
        if (policy !== current || signal?.aborted) return false
        if (bypass) return !!policy.whitelist.matches(req)
        const { mfa } = policy
        if (req.body?.mfaAction !== undefined) return mfa.sendAlternativeEmail(req, res, Date.now())
        if (req.body?.challengeId !== undefined) return mfa.verify(req, Date.now())
        if (mfa.email || mfa.totp) return mfa.start(req, res, Date.now())
        return true
      }
    } } : {}),
    async appExtend (app, requireSession) {
      await runtime.ready(current.env)
      mountSettings(app, requireSession, bootstrap, runtime, options)
      if (managedMode) {
        for (const name of ['test-frame.html','test-frame.js']) {
          app.get('/api/login/captcha-test/'+name, (req,res) => {
            res.set('Cache-Control','no-store').set('Access-Control-Allow-Origin','*').set('X-Content-Type-Options','nosniff')
            if(name.endsWith('.html'))res.set('Content-Security-Policy',"default-src 'none'; script-src 'self' 'unsafe-inline' 'wasm-unsafe-eval' https://challenges.cloudflare.com https://js.hcaptcha.com https://*.hcaptcha.com https://www.google.com https://www.gstatic.com https://turing.captcha.qcloud.com https://ca.turing.captcha.qcloud.com https://*.geetest.com; style-src 'self' 'unsafe-inline' https:; img-src 'self' data: blob: https:; connect-src https:; frame-src https: 'self' about:; worker-src blob:; font-src https: data:; form-action 'none'; base-uri 'none'; frame-ancestors 'self'")
            res.sendFile(fileURLToPath(new URL('./settings/'+name,import.meta.url)))
          })
        }
      }
      if (managedMode) {
        app.get('/api/login/captcha-test/local.html', requireSession, (req,res) => {
          res.set('Cache-Control','no-store').set('X-Content-Type-Options','nosniff')
          res.set('Content-Security-Policy',"sandbox allow-scripts allow-same-origin; default-src 'none'; script-src 'self' 'wasm-unsafe-eval'; style-src 'self' 'unsafe-inline'; img-src 'self' data: blob:; connect-src 'none'; frame-src 'self' about:; worker-src blob:; font-src 'self' data:; form-action 'none'; base-uri 'none'; frame-ancestors 'self'")
          res.sendFile(fileURLToPath(new URL('./settings/test-frame.html',import.meta.url)))
        })
      }
      // Only fixed public assets; no directory traversal or server files.
      if (!managedMode && !(current.env.CAPTCHA_TYPE || '').split(',').includes('tianai')) return
      for (const file of assets) {
        app.get('/api/login/captcha-assets/' + file, (req, res) => {
          res.set('Cache-Control', 'no-store').set('Access-Control-Allow-Origin', '*')
          res.sendFile(assetRoot + file)
        })
      }
    }
  }
}
