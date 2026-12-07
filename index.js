import { randomBytes } from 'node:crypto'
import { fileURLToPath } from 'node:url'
import { createLoginMfa } from './login-mfa.js'
import { mountSettings, readManagedSettings } from './settings/routes.js'
import { openSecurityStore } from './settings/store.js'

const cookie = 'electerm_captcha_extension'
const browserKey = req => {
  const value = (req.headers.cookie || '').split(';').map(x => x.trim()).find(x => x.startsWith(cookie + '='))?.slice(cookie.length + 1)
  return /^[a-f0-9]{64}$/.test(value || '') ? value : undefined
}
const assetRoot = fileURLToPath(new URL('./assets/tianai/tac/', import.meta.url))
const assets = ['css/tac.css', 'js/tac.min.js', 'images/logo.png', 'images/dun.jpeg']

export function createExtension (env = process.env, options) {
  const bootstrap = { ...env }
  const managed = readManagedSettings(bootstrap)
  const securityState = options?.securityState || {}
  const prepare = (effective, revision) => {
    const consumeRecoveryCode = revision === null ? options?.consumeRecoveryCode : (code, secret) => {
      const store = openSecurityStore(bootstrap.CAPTCHA_SETTINGS_DIR)
      try {
        if (store.read().revision !== revision) return false
        return store.consumeRecoveryCode(secret, code)
      } finally { store.close() }
    }
    return { env: effective, revision, mfa: createLoginMfa(effective, { ...options, securityState, consumeRecoveryCode }) }
  }
  let current = prepare(managed.env, managed.revision)
  const managedMode = managed.revision !== null
  if (!current.mfa.active && !managedMode) return {}
  const base = (bootstrap.BASE_PATH || '').replace(/\/$/, '')
  const requestPolicy = new WeakMap()
  const runtime = {
    revision: () => current.revision,
    prepare,
    activate: next => { current = next }
  }
  return {
    ...((current.mfa.active || managedMode) ? { login: {
      clientFile: fileURLToPath(new URL('form.js', import.meta.url)),
      async challenge (req, res) {
        // All public actions pass through the host's origin check.
        res.set('Cache-Control', 'no-store')
        const { mfa, env } = current
        const key = browserKey(req)
        if (req.body?.action === 'verify') {
          const result = await mfa.verifyCaptchaPart(req, Date.now(), key)
          const { status, ...data } = result
          return res.status(status).json(data)
        }
        if (req.body?.retryPart !== undefined) return mfa.challenge(req, res, key)
        if (req.body?.browser === true && !['none', '', 'image', 'slider'].includes(env.CAPTCHA_TYPE || 'none')) {
          const fresh = key || randomBytes(32).toString('hex')
          res.cookie(cookie, fresh, { httpOnly: true, sameSite: 'strict', secure: req.headers.origin?.startsWith('https://') === true, path: base || '/', maxAge: 30 * 60 * 1000 })
          return mfa.challenge(req, res, fresh)
        }
        return mfa.challenge(req, res)
      },
      async beforePassword (req, signal) {
        const policy = current
        requestPolicy.set(req, policy)
        const { mfa } = policy
        const ready = req.body?.challengeId !== undefined
          ? mfa.hasPending(req, Date.now())
          : await mfa.verifyCaptcha(req, Date.now(), browserKey(req))
        return ready === true && current === policy && !signal?.aborted
      },
      verify (req, res, signal) {
        const policy = requestPolicy.get(req)
        if (policy !== current || signal?.aborted) return false
        const { mfa } = policy
        if (req.body?.mfaAction !== undefined) return mfa.sendAlternativeEmail(req, res, Date.now())
        if (req.body?.challengeId !== undefined) return mfa.verify(req, Date.now())
        if (mfa.email || mfa.totp) return mfa.start(req, res, Date.now())
        return true
      }
    } } : {}),
    appExtend (app, requireSession) {
      mountSettings(app, requireSession, bootstrap, runtime, options)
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
