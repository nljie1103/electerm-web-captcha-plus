// What this extension relies on in Electerm Web beyond its extension
// contract (the login, settings and appExtend hooks). Upstream offers no
// stable API for these, so they are kept here, mirrored for the installers
// in scripts/manager/host_compat.py, and checked against every pinned host
// by test/host-compat.test.js: an upstream change fails that test, not a
// login.

// The host's browser session cookie: 32 random bytes in hex. The management
// API binds console sessions and vendor test windows to it.
export const sessionCookie = 'electerm_session'
const sessionPattern = new RegExp(`^${sessionCookie}=[a-f0-9]{64}$`)

export function sessionBinding(req) {
  return (req.headers.cookie || '').split(';').map(s => s.trim()).find(s => sessionPattern.test(s))
}

// Files that identify a source installation this extension can be added to.
export const hostFiles = {
  browserAuth: 'src/app/lib/browser-auth.js',
  extensions: 'src/app/lib/extensions.js',
  appEntry: 'src/app/app.js',
  server: 'src/app/server/server.js'
}
// extensions.js must load login extensions through this function.
export const loginHook = 'getLoginExtension'
