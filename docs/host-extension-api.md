# Proposal: optional Electerm Web login extension session lifecycle hooks

Status: design proposal only; not implemented or accepted upstream.
Baseline: official Electerm Web 6.3.6, commit 0ea3040.

## Why

The existing login extension can provide challenge, beforePassword, verify, clientFile, and authenticated appExtend routes. It cannot authorize access to a previously issued host session, enumerate/revoke sessions, or classify a pre-password policy rejection independently of the host's fixed failure backoff. The extension deliberately does not patch the host, issue its own session cookie, or intercept protected routes.

## Proposed optional host-owned capabilities

1. **Session policy metadata and validation.** After successful host password verification and extension verification, permit an extension to attach bounded, non-secret session policy metadata (e.g. a security revision and whether the whitelist exempted CAPTCHA/MFA). The host owns the session ID, expiry, and revocation. An optional validation hook receives only the relevant immutable metadata and trusted request context. Check on protected HTTP and WebSocket handshake; track open sockets and close them when their session becomes invalid. No raw cookie value, session map, or mutable host session object is exposed. No hook means current behavior.
2. **Authenticated session-control capability.** Pass a narrow host-managed capability to authenticated extension management routes. Support revocation of other sessions on a committed security policy change, preserving the current verified administrator session when appropriate. Failed writes do not revoke sessions. Revoke associated WebSockets using the same host lifecycle path as logout/expiry. This must not issue sessions or permit access without the normal host password check.
3. **Typed pre-password denial.** Introduce a documented, validated result for a retryable policy denial (e.g. an already active cooldown with bounded Retry-After). Denials remain denied; a retryable result must never proceed to password verification or issue a cookie. Do not count an already blocked request repeatedly as a fresh failed password submission. Actual wrong passwords and rejected MFA proofs retain host backoff. Existing boolean hooks remain compatible; unknown results fail closed.

## Acceptance requirements

- Existing upstream login behavior is unchanged when hooks are absent.
- Host password verification remains mandatory; invalid/expired sessions and provider failures cannot issue sessions.
- Policy revocation affects protected HTTP and active WebSockets; other accounts and unrelated extensions are unaffected.
- A whitelist-exempted session is invalidated when trusted network identity changes, including an unavailable trusted source; do not trust arbitrary forwarding headers. Continuous validation of an existing WebSocket must use the host's verified connection context and revocation events.
- A failed policy write does not revoke current sessions. Cancellation, timeouts and concurrent policy changes cannot create stale authorization.
- Rate-limit responses remain non-successful, are bounded, and preserve normal host backoff on genuine failures.
- Unit tests and real HTTP/WebSocket integration tests demonstrate backward compatibility and all lifecycle guarantees.

Until the official host exposes and implements such capabilities, the extension cannot provide those guarantees. The current extension preserves host session ownership; apply security settings to subsequent sign-ins and follow the documented controlled restart procedure if an existing session must be invalidated.
