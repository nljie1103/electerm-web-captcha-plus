// The console's gate: what this Electerm session still has to do before the
// console opens, and the one place where the password is given. Both answer
// only a genuine session of the administrator (protect in context.js).
import { route } from './context.js'
import { logFailure } from '../../failure-log.js'
import { signedInRoute } from '../../host-compat.js'

export function mountSession(app, ctx) {
  const { access, consoleSessions, err, headers, json, open, protect, requireSession, who } = ctx
  const audit = (event) => {
    let store
    try {
      store = open()
      store.recordAudit(event, store.read().revision)
    } catch (e) { logFailure('settings', 'audit-write-failed', e) } finally {
      store?.close()
    }
  }
  app.get(signedInRoute, headers, requireSession, (req, res) => res.status(204).end())
  app.get(route + '/api/session', ...protect, (req, res) => res.json(access(req)))
  app.post(route + '/api/session', ...protect, json, (req, res) => {
    const result = consoleSessions.verify(who(req), req.body.password)
    if (result.retryAfter) return err(res.set('Retry-After', String(result.retryAfter)), 429, 'password-rate-limited')
    audit(result.ok ? 'console-password-verified' : 'console-password-failure')
    if (!result.ok) return err(res, 403, 'incorrect-password')
    res.json(access(req))
  })
}
