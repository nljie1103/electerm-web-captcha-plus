// What this extension relies on in Electerm Web beyond its extension
// contract (the login, settings and appExtend hooks). Upstream offers no
// stable API for these, so they are kept here, mirrored for the installers
// in scripts/manager/host_compat.py, and checked against every pinned host
// by test/host-compat.test.js: an upstream change fails that test, not a
// login.
import { request } from 'node:http'

// The host's browser session cookie: 32 random bytes in hex. The management
// API binds console sessions and vendor test windows to it.
export const sessionCookie = 'electerm_session'
const sessionPattern = new RegExp(`^${sessionCookie}=[a-f0-9]{64}$`)

export function sessionBinding(req) {
  return (req.headers.cookie || '').split(';').map(s => s.trim()).find(s => sessionPattern.test(s))
}

/** The session a sign-in answer hands to the browser, in sessionBinding's form. */
export function issuedSession(setCookie) {
  return [setCookie].flat().map(value => String(value ?? '').split(';')[0]).find(s => sessionPattern.test(s))
}

// Answers 204 for a session the host accepts and 401 for any other, and
// nothing of this extension's own (settings/routes/session.js).
export const signedInRoute = '/captcha-settings/api/signed-in'

// The host's sign-out route, beside its sign-in route: it removes the session
// whose cookie it is sent from the origin of that session, and closes the
// session's WebSockets. This is the request a browser sends when its user signs
// out; it is sent here to the address the sign-in arrived at, inside this
// process, for a session that no longer meets the policy.
export async function hostSignOut(cookie, { path, origin, host, local }) {
  const mount = path.split('?')[0].replace(/\/api\/login$/, '')
  const send = (method, route) => new Promise((resolve, reject) => {
    const req = request({ method, host: local.host.replace(/^::ffff:/, ''), port: local.port, path: mount + route, agent: false, timeout: 3000, headers: { host, origin, cookie } }, (res) => {
      res.resume()
      resolve(res.statusCode)
    })
    req.on('timeout', () => req.destroy(new Error('Host sign-out timed out')))
    req.on('error', reject)
    req.end()
  })
  const answer = await send('POST', '/api/logout')
  if (answer !== 204) throw new Error('Host sign-out answered ' + answer)
  // Seen from outside: the session is refused by the host's own check.
  const after = await send('GET', signedInRoute)
  if (after !== 401) throw new Error('Host session still answered ' + after)
}

// What the host does when a sign-in hook throws instead of returning a verdict:
// it hands the error to Express and does not count a failed sign-in for the
// connection address. Its contract does not mention this, so it is used only
// with a browser-auth.js that is known to do so (SHA-256 of the file, the same
// from Electerm Web 6.3.6 to 8.0.6); with any other one the host counts every
// failure, as it always has. test/visitor-delay.test.js checks the behaviour
// itself against every pinned host.
export const browserAuthWithUncountedErrors = Object.freeze(['31a9bfc23e4e7067544e503d9642375b4958e4f8f9f6939b5bdf12e219742fe9'])

// Files that identify a source installation this extension can be added to.
export const hostFiles = {
  browserAuth: 'src/app/lib/browser-auth.js',
  extensions: 'src/app/lib/extensions.js',
  appEntry: 'src/app/app.js',
  server: 'src/app/server/server.js'
}
// extensions.js must load login extensions through this function.
export const loginHook = 'getLoginExtension'
