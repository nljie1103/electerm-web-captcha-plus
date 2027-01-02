// Keeps one visitor's failed sign-ins away from everybody else.
//
// The host counts every sign-in that fails for the address the connection comes
// from, and lets that address wait. Behind a reverse proxy it is the proxy's, so
// the next visitor waits for the failures of the last one. Where the trusted
// proxy has proved a visitor's own address, this module answers the failure
// itself, counts it for that visitor (limits/visitor-backoff.js) and ends the
// host's hook with an error, which the host does not count (host-compat.js).
//
// Everything else stays with the host: visitors without a proved address, hosts
// that are not known to treat such an error this way, a full table, and the
// final check of the password, without which no session is issued.
import { createVisitorBackoff } from '../limits/visitor-backoff.js'
import { passwordCheck } from './password-check.js'

/** The answer has been sent; nothing is left for an error handler to do. */
export class SignInRefused extends Error {
  constructor() {
    super('The sign-in was refused and answered')
    this.name = 'SignInRefused'
    this.code = 'sign-in-refused'
    this.status = 401
  }
}

// After the host's own routes (appExtend): ends what this module refused.
export function refusalHandler(error, req, res, next) {
  if (!(error instanceof SignInRefused)) return next(error)
}

export function createVisitorBudget({ password, source, hostFacts, prefix, clock } = {}) {
  const backoff = createVisitorBackoff({ clock, prefix })
  const right = typeof password === 'string' && password ? passwordCheck(password) : null
  const visitors = new WeakMap()
  // Set once the error handler is in place.
  let mounted = false
  // Why visitors share the host's delay, or that they do not.
  function mode() {
    if (source.mode === 'direct') return 'per-address'
    if (source.mode !== 'trusted-proxy') return 'shared-unknown-visitors'
    return mounted && right && hostFacts().uncountedErrors === true ? 'per-visitor' : 'shared-host-not-known'
  }
  return {
    mount(app) {
      app.use(refusalHandler)
      mounted = true
    },
    /** At the start of a sign-in: seconds to wait, or 0. */
    admit(req) {
      const ip = mode() === 'per-visitor' ? source.resolve(req) : null
      if (!ip || !backoff.tracks(ip)) return 0
      visitors.set(req, ip)
      return backoff.wait(ip)
    },
    /** Whether a wrong password is this module's to refuse. */
    wrongPassword: req => visitors.has(req) && !right(req.body?.password),
    /**
     * Runs one hook of the host (work: its verdict). For a visitor with a budget
     * of its own a failure is answered and counted here, and the hook rejects.
     * So does one that is abandoned: the host would count that for everybody, and
     * its own listener for the closed connection comes after this one.
     */
    hook(req, res, work) {
      return new Promise((resolve, reject) => {
        let open = true
        const refused = (counted) => {
          if (open && counted) backoff.failed(visitors.get(req))
          open = false
          reject(new SignInRefused())
        }
        const abandoned = () => {
          if (open && visitors.has(req) && !res.writableFinished) refused(true)
        }
        res.prependOnceListener('close', abandoned)
        const settle = (verdict) => {
          res.off('close', abandoned)
          if (!visitors.has(req) || verdict === true) return resolve(verdict)
          // Another step of the sign-in, or an answer the host does not count.
          if (verdict !== false && res.headersSent && res.statusCode !== 401) return resolve(verdict)
          if (!res.headersSent) res.sendStatus(401)
          refused(res.statusCode === 401)
        }
        work().then(settle).catch(reject)
      })
    },
    succeeded(req) {
      const ip = visitors.get(req)
      if (ip) backoff.succeeded(ip)
    },
    status: () => ({ mode: mode(), ...backoff.overview() })
  }
}
