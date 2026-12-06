import { fileURLToPath } from 'node:url'
import { createLoginMfa } from './login-mfa.js'

export function createExtension (env = process.env, options) {
  const mfa = createLoginMfa(env, options)
  if (!mfa.active) return {}

  return {
    login: {
      clientFile: fileURLToPath(new URL('form.js', import.meta.url)),
      challenge: mfa.challenge,
      beforePassword (req) {
        return req.body?.challengeId !== undefined
          ? mfa.hasPending(req, Date.now())
          : mfa.verifyCaptcha(req, Date.now())
      },
      verify (req, res) {
        if (req.body?.challengeId !== undefined) return mfa.verify(req, Date.now())
        if (mfa.email || mfa.totp) return mfa.start(req, res, Date.now())
        return true
      }
    }
  }
}
