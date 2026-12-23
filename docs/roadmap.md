# Roadmap

[中文](roadmap.zh-CN.md)

Committed scope for coming releases. An item leaves this page only when it ships, and its
release notes say so; it is not dropped or reduced without the owner's decision.

## v0.12.0: unified rate limiting (committed)

CAPTCHA Plus already limits CAPTCHA issuance per address (8 a minute), and it has per-IP and global
login-failure protections (`LOGIN_IP_FAILURE_LIMIT`, `LOGIN_GLOBAL_FAILURE_LIMIT`: temporary IP
bans and a global login pause). v0.12.0 adds one rate-limiting architecture on top of them.

Requirements:

1. **Per-IP request limits:** requests per second and requests per minute for each client address
   (the trusted IP source's address when it has one).
2. **Global request limits:** requests per second and requests per minute for the whole service,
   independently of addresses, so that traffic spread over many addresses is also bounded.
3. **Concurrent request limits:** a bound on requests handled at the same time (globally and per
   address), so that slow or held connections cannot exhaust the service.
4. **Resource-consumption limits:** limits based on actual cost, not only request counts, for
   example CAPTCHA generation and verification work, provider calls (including commercial
   verification quotas), mail and Tianai process starts.
5. **One architecture, configured in one place:** a single limiter used by every protected path,
   with its policies set visually in the console (one section, with defaults, ranges, current
   counters and what was limited recently), saved and rolled back like the other settings.
6. **Per-provider policies:** limits configurable for each CAPTCHA provider (local character
   CAPTCHA, ALTCHA, Tianai, Tencent, GeeTest, Turnstile, hCaptcha, reCAPTCHA).

Constraints:

- The existing per-IP and global login-failure protections stay as they are and keep their
  settings; the new limits are added next to them, never in place of them.
- Limits fail closed for sign-in (a limited request does not bypass a CAPTCHA or MFA check) and
  never lock an administrator out without the documented recovery path.
- Behind a reverse proxy without a trusted IP source, per-IP limits count the proxy address; the
  console says so, as it does for CAPTCHA issuance today.

## v0.11.0 follow-ups (recommended, not committed)

- Optional, explicit retirement of an old host agent during a guided move (today the installer
  refuses and names it).
- An installer option to download the bundled Java runtime ahead of a move out of a BaoTa tree.
