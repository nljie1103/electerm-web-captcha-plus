# Possible host capabilities for login extensions

Status: design notes only. Nothing here has been proposed to or accepted by
upstream, and CAPTCHA Plus does not depend on any of it: the extension works
with the official host as it is, through its documented `login`, `settings`
and `appExtend` contracts and the host details declared in `host-compat.js`.
Baseline: official Electerm Web 6.3.6 (`0ea3040`) to 6.5.8 (`ac354c7`), whose
`src/app/lib/browser-auth.js` is unchanged.

Ordered from the smallest change to the largest. Each is optional and
additive; hosts and extensions without it keep working.

## 1. An opaque session handle (finding F13)

Today an extension that keeps state per signed-in browser must read the
host's `electerm_session` cookie, the session's bearer secret.

- The host passes a fourth argument to `appExtend`:
  `{ apiVersion: 2, session: { id(req), onEnd(listener) } }`. The version is
  stated once, in that object; extensions feature-test it.
- `session.id(req)` returns a random 128-bit handle created with an
  authenticated host session, or `undefined` without one. It is never
  derived from the cookie, never sent to browsers and never accepted as
  authentication. Reading it does not extend the session's idle timer.
- It names authenticated sessions only. Pre-authentication state (a pending
  CAPTCHA, an email or TOTP step) belongs to the extension and stays bound to
  its own browser cookie; a new handle exists only once the host has issued
  the session.
- `session.onEnd(listener)` calls `listener(handle)` once when the session
  ends by logout, expiry or replacement at the next login (every path through
  the host's `revoke()`), after the session is removed. Listeners cannot
  block or undo it, must return quickly, and their errors are caught and
  logged by the host. They are not called when the process stops.

With it, CAPTCHA Plus would key console sessions and vendor test windows by
the handle and drop their state at logout. Until then `host-compat.js` keeps
the cookie binding, and a pinned-host test fails first if the host changes it.

## 2. A login backoff keyed on the verified client (finding F21)

The host's own sign-in backoff counts failures per TCP peer, so behind a
reverse proxy every visitor shares one budget (docs/install.md, known
limitation). A login extension that verifies the client address could supply
it, for example through an optional `login.clientKey(req)` returning a
stable key or `undefined`; the host would use it for its backoff and fall
back to the peer. Wrong passwords keep the host's backoff; requests the
extension already refused would not need to be counted twice.

## 3. Session policy and revocation

Larger capabilities that would let an extension's policy reach existing
sessions:

- bounded, non-secret policy metadata attached to a session at sign-in (for
  example the policy revision, or that the allowlist exempted CAPTCHA and
  MFA), with an optional validation hook the host runs on later requests;
- a narrow capability for authenticated management routes to revoke other
  sessions after a committed security change, through the same path as
  logout and expiry, WebSockets included;
- a typed, retryable pre-password denial (an active cooldown with a bounded
  Retry-After) that is never counted as a fresh failed password.

Until the host offers such capabilities, CAPTCHA Plus applies security
settings to subsequent sign-ins; to end existing sessions, restart the host
service.
