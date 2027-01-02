# Possible host capabilities for login extensions

Status: design notes only. Nothing here has been proposed to or accepted by
upstream, and CAPTCHA Plus does not depend on any of it: the extension works
with the official host as it is, through its documented `login`, `settings`
and `appExtend` contracts and the host details declared in `host-compat.js`.
Baseline: official Electerm Web 6.3.6 (`0ea3040`) to 8.0.6, whose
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
reverse proxy every visitor shares one budget. A login extension that
verifies the client address could supply it through an optional
`login.clientKey(req)`:

- It returns a non-empty string of at most 128 characters that stands for the
  visitor, or `undefined`. The host calls it once per sign-in, after its origin
  check and before its backoff; an error counts as `undefined`.
- With a key the host uses it in place of `req.socket.remoteAddress` for the
  failure count, the delay and the one check in flight; its numbers, its bound
  of 4096 entries and its log line stay as they are. Without one nothing changes.
- Wrong passwords, refusals of the extension and interrupted requests all count
  for that key, so an extension cannot use it to let a visitor try more often.

Until then CAPTCHA Plus (v0.16.3) keeps the same count itself for visitors with
a verified address (docs/architecture.md, Login flow). This works because the
host does not count a hook that throws, which its contract does not say. It is
therefore used only with a `browser-auth.js` whose digest is listed in
`host-compat.js`, and every pinned host is tested for it. What remains on
current hosts: one sign-in at a time per connection address (the page repeats
the other one), and with an unknown host version the shared count.

## 3. Session policy and revocation

A security change should reach browsers that are already signed in. With the
handle of section 1, the same object could offer

- `session.end(handle)`: ends that session through the path of logout and
  expiry, WebSockets included, and returns whether there was one. Only an
  extension has this object; there is no route for it.
- optionally `login.allowed(session, req)`, asked at most once a minute per
  session by `requireSession` and for open WebSockets, for rules that depend on
  the request, such as an allowlisted address that has changed since sign-in.

Until then CAPTCHA Plus (v0.16.3) ends sessions with the request a browser sends
when its user signs out (`hostSignOut`). For that it has to remember the
session cookie in memory, which the handle would make unnecessary, and to call
the host over loopback. What current hosts do not allow: checking an allowlisted
session's address after sign-in, and sessions shared by several processes.

A typed, retryable denial before the password (an active cooldown with a bounded
`Retry-After`) that is never counted as a failed password would also help.
