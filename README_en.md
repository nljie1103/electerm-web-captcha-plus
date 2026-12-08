# Electerm Web CAPTCHA Plus

[简体中文](README.md) · English

An independent login-verification extension for the original [Electerm Web](https://github.com/electerm/electerm-web). Based on the official [login MFA example](https://github.com/electerm/electerm-web-login-mfa) and the evolved CAPTCHA modules of [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus).

**v0.5.6 development preview — source and official Docker Compose installation manager.** No changes to the host authentication source or renderer are required. The extension supplies a bilingual form through the official login-extension API. It does not implement multi-user accounts or replace the terminal UI.

## Providers

| Type | Implementation |
| --- | --- |
| image | Local character PNG (captcha-canvas / Skia) |
| slider | Legacy local slider (weak bot resistance; compatibility only) |
| altcha | Local proof of work |
| tianai | Embedded Tianai 1.5.6, fixed SDK |
| tencent | Tencent Cloud CAPTCHA (CN / international) |
| geetest | GeeTest GT4 |
| turnstile | Cloudflare Turnstile |
| hcaptcha | hCaptcha |
| recaptcha | Google reCAPTCHA Enterprise |

Select one or several with `CAPTCHA_TYPE=image,altcha`. All selected providers must pass; a browser batch supports per-part verification and retry. Email OTP and TOTP are optional. With both enabled, `MFA_MODE=all` requires both; `any` allows either. Default CAPTCHA is off.

[Commercial CAPTCHA credential guide](docs/providers.md) · [简体中文](docs/providers.zh-CN.md)

## Quick start

Back up the existing host data. On Linux/macOS, the installation manager requires Bash, Python 3, Git and tar.

```bash
git clone --branch v0.5.6 --depth 1 https://github.com/nljie1103/electerm-web-captcha-plus.git
cd electerm-web-captcha-plus
```

For a stopped source host (Node.js 24+ and npm):

```bash
./install.sh source install --host /opt/electerm-web --stopped
```

For a standard official Docker Compose deployment (Docker and Compose required):

```bash
./install.sh docker install --compose-file /opt/electerm/docker-compose.yml
```

The installer preserves the original image and data volume, generating an additional Compose override. Include that override in future manual Compose commands. See the [installation manager guide](docs/install.md) for install, upgrade, status, uninstall, optional Java, systemd and deployment limitations. For a new deployment see the [Compose example](examples/docker-compose.yml) and [environment example](examples/docker.env.example). Standalone docker run and complex custom configurations require manual integration.

## Compatibility and manual installation

Requires Node.js 24+ and a built Electerm Web checkout supporting the official login extension API (tested with 6.3.6 commit `0ea3040`). No additional container or host source patch is required. Native Settings navigation requires the official host with [PR #43](https://github.com/electerm/electerm-web/pull/43) merged (commit `f9bca38` or a compatible later build). Older hosts retain direct URL access; upgrading an older host to this feature requires installing or building the newer official host.

Stop the host and back up its configuration, then run beside the host checkout:

```sh
git clone --branch v0.5.6 --depth 1 https://github.com/nljie1103/electerm-web-captcha-plus.git && cd electerm-web-captcha-plus && npm ci --include=dev && node scripts/manage-host.js install /absolute/path/to/electerm-web
```

Replace the last path. The installer creates a registration file only when host `config.js` is absent. Existing custom files are preserved; in that case register manually, retaining unrelated extensions:

```js
import { createExtension } from '../electerm-web-captcha-plus/index.js'
export const extensions = [createExtension()]
```

Keep host `ENABLE_AUTH=1` and a strong private `SERVER_PASS`. Set the exact HTTPS `PUBLIC_ORIGIN` behind an HTTPS proxy (no path or trailing slash); leave it empty for local HTTP. Restart the host and open the settings page. See [.env.example](.env.example) for configuration.

To upgrade, stop the host, back up the database and key, and run `git fetch --tags && git checkout v0.5.6 && npm ci --include=dev` in the existing extension directory before restarting. To uninstall, run `node scripts/manage-host.js uninstall /absolute/path/to/electerm-web`. It removes only its own generated registration; custom configurations require manual removal of this extension entry. Data and keys are preserved. Extension protections cease after host restart; retain host authentication and controlled access.

Java is optional. Installation no longer downloads a runtime. Before enabling Tianai, install Java 21+ or run `npm run setup` to prepare a checksum-verified private runtime. The bundled service starts when Tianai is enabled or tested. No separate container is needed. Native image/legacy slider rendering requires compatible canvas binaries and fonts. See the [Tianai guide](services/tianai/README.md).

## Visual settings

The default managed directory is captcha-plus under DB_PATH. Optionally set `CAPTCHA_SETTINGS_DIR` to a persistent, absolute, private directory (e.g. `/var/lib/electerm-captcha`) in the host environment. The host process must own the directory (mode 0700) and have `ENABLE_AUTH=1` with a strong `SERVER_PASS`. Never place it under a web-served static directory. With this setting, the extension works even if all CAPTCHA and MFA features are initially off.

Sign in to Electerm Web and choose **Settings → Login Security** on supported hosts. The extension automatically registers this native menu and opens its independent console in a new tab. On older hosts, open `/captcha-settings/` directly (prefix with the host's `BASE_PATH`, if set). The management page uses the host's existing session; it has no separate account. It provides provider configuration, IP allowlist, temporary IP bans, global login pause, independent provider and SMTP tests, email enrollment, local TOTP enrollment QR codes, recovery codes, audit records, individual reauthenticated viewing of hidden fields, configuration checks and rollback. Commercial tests use native official SDKs in the authenticated management document, with a trust warning before loading; reload before sensitive operations. Tianai retains its restricted local frame. A configuration check is not live vendor verification.

Every save requires the current host password and confirmation of newly enabled or changed email/TOTP credentials. Secrets are masked by default; leave the field blank to retain it, explicitly clear it, or view and copy one configured hidden field after reauthentication, including host-only parameters, environment or saved commercial credentials, SMTP password and TOTP seed. The ordinary settings response never contains those values. A reveal is audited; values are hidden after 30 seconds, section changes or window blur. Clipboard contents are not automatically cleared. Reload the page after loading commercial SDKs before revealing sensitive values. Keep the host recovery route available. Saving atomically activates a new policy for new logins without restarting the host. Existing authenticated sessions remain valid. Outstanding CAPTCHA challenges, receipts and pending MFA from the prior policy are invalidated. Recovery codes can be generated after activation; a new set invalidates the previous one. Saved settings take precedence over environment defaults. Always keep `CAPTCHA_SETTINGS_DIR` pointing to the same volume on restart.

Back up the directory as a unit while the host is stopped: `settings.sqlite` and `settings.key`. A missing key must be restored from backup; do not delete the key or database to work around a startup error. In a lockout, stop the host, restrict it to local access, and restore a known-good backup or use a deliberate host-only recovery procedure. Do not remove the settings directory configuration on a public server. This store is separate from the Plus project's database and is not an automatic migration.

## Security and limitations

- Legacy slider is not a strong behavioral CAPTCHA: the server checks the final puzzle position, not a verified movement trajectory. Keep it for compatibility only; prefer Tianai or another provider plus MFA.
- Tianai types are selected by checkboxes (slider, rotation, reconstruction, word click, proof of work), with random-one or all-selected modes.

- Verification is server-side; a provider callback alone cannot authenticate. All configured parts and the host password must pass before the host issues its session.
- Challenges and receipts are short-lived, source-bound and single-use. Browser batches additionally use a separate HttpOnly cookie; this cookie does not authorize HTTP or WebSocket.
- Third-party CAPTCHA scripts run in the login document and must be trusted. The authenticated UI is loaded in a fresh document after vendor-script login; this is not isolation from the vendor script during login.
- Provider credentials remain server-side in ordinary responses; explicitly reauthenticated field viewing returns only the selected value. Configure real domains, keys, HTTPS and a private recovery route before enabling commercial providers. Never use test keys for production protection.
- Challenge state and rate limits are process-local; TOTP requires persistent managed settings and persists replay state; clustering, production load and real vendor services are not certified. Keep host recovery access. The optional visual settings page supports encrypted persisted configuration and recovery codes. The official native Settings menu API is supported; the independent console remains a separate same-origin page rather than an embedded React settings component.
- Host security is separate from this extension. The upstream lock file at the tested commit required a glob lock regeneration in the isolated fixture; no host source patches were made.

## Tests

Set `ELECTERM_WEB_DIR` to a built compatible checkout. Run `npm test` and `npm run test:browser`; run `npm run test:installer` for installer regression tests. The browser tests require Chromium (install Playwright Chromium or set `CHROMIUM_PATH`) and OpenSSL. They use isolated databases, local TLS SMTP, and real TOTP. Commercial API tests use injected synthetic responses, not real vendor credentials.

## License and credits

MIT, preserving the original Electerm MFA example license. The local Tianai browser SDK retains its upstream license in [assets/tianai/LICENSE](assets/tianai/LICENSE). The original authentication contribution was [electerm-web#39](https://github.com/electerm/electerm-web/pull/39); the official extension API was introduced in [#41](https://github.com/electerm/electerm-web/pull/41).

## v0.5.6 — Installation manager

Adds a Linux/macOS installer for source installations and standard official Docker Compose deployments. Supports install, upgrade, status and uninstall, optional Tianai setup, staged dependency builds, previous-version backups and guarded configuration registration. The original host source, image and persistent data remain unchanged. See the [installation guide](docs/install.md).

## v0.5.5 — Individual hidden-field viewing

All previously hidden configured fields remain hidden by default. Use the shared current administrator password to view or copy a single field. Deployment settings remain read-only. The new endpoint accepts only explicitly allowed field names, checks the host session, origin, password and current revision, applies the existing rate limit and records a value-free audit event. It never returns arbitrary process environment entries. Do not copy secrets to untrusted clipboards. The native commercial SDK trust boundary remains unchanged; reload after vendor tests.

## v0.5.4 — Global save and bilingual deployment help

All settings categories share one password field in the global save bar. Submit all pending changes together; the password is cleared after successful saving. Missing requirements and rejected passwords have explicit messages. All 14 deployment variables have bilingual descriptions; server authorization and secret redaction remain unchanged.

## v0.5.3 — Official Settings integration

Automatically registers a bilingual Login Security link using the official Settings extension API from [#43](https://github.com/electerm/electerm-web/pull/43). Registration is present only when the authenticated persistent management page is available. Existing configurations and older hosts remain compatible. The native menu opens the independent console in a new browser tab with the same authenticated session and correct BASE_PATH. No host patches or manual menu configuration are required.

## v0.5.2 — Runtime and persistent security

TOTP now requires persistent private settings storage; the normal host installation creates it automatically. Programmatic callers must explicitly provide CAPTCHA_SETTINGS_DIR. The managed Tianai Java service shuts down after five minutes without provider activity, then restarts on the next request. A read-only Deployment page shows allowlisted host settings and runtime status without exposing passwords, tokens or private paths. An optional real Java lifecycle test is available via `npm run test:runtime`.

Session revocation, continuous IP validation for whitelist-authenticated sessions, and coordination with the host's fixed login backoff still require host support. See the [upstream interface proposal](docs/host-extension-api.md). The proposal is not an available host API.

## v0.5.1 — Security console UI

A redesigned settings console with five navigation categories, live saved-policy overview, responsive cards, persistent theme and language, unified confirmation dialogs and shared unsaved drafts. No changes to server authentication or provider verification.

## v0.5.0 — Plus .72 synchronization

Pinned baseline: [Plus 6.3.6-plus.72](https://github.com/nljie1103/electerm-web-plus/commit/99667c8172daafbaaafae2b0c296789f0c3d9309). Includes MFA expiry, CAPTCHA refresh after mail cooldown, exact background-test cancellation and configuration revision checks, and SQLite-backed TOTP replay protection with managed settings. Existing encrypted settings, reauthentication and enrollment proof requirements remain intact.

Run `python3 scripts/check-plus-sync.py /path/to/electerm-web-plus` after installing build dependencies to verify shared login UI, styles and backend modules against the pinned baseline. Extension-specific settings UI is maintained separately. The host controls session issuance, logout and fixed login backoff; extension 429 responses may still count toward host backoff. Native Settings menu registration is available since v0.5.3; multi-user management remains outside the extension scope. Real commercial provider accounts still need independent validation.

## Environment variables

| Category | Configuration |
| --- | --- |
| Host authentication and HTTPS origin | ENABLE_AUTH, SERVER_PASS, PUBLIC_ORIGIN; host only |
| Private persistent storage | CAPTCHA_SETTINGS_DIR (defaults to captcha-plus under DB_PATH); host only |
| Trusted IP and proxy source | PLUS_LOGIN_IP_SOURCE, PLUS_TRUSTED_PROXY_IPS; host only |
| External Tianai service | TIANAI_URL, TIANAI_TOKEN; optional host configuration |
| CAPTCHA types, provider keys, mail, TOTP, allowlist and login bans | Visual settings; environment variables can supply initial defaults |

See [.env.example](.env.example) for the complete field reference.
