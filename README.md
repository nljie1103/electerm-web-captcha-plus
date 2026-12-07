# Electerm Web CAPTCHA Plus

[简体中文](README_cn.md)

An independent login-verification extension for the original [Electerm Web](https://github.com/electerm/electerm-web). Based on the official [login MFA example](https://github.com/electerm/electerm-web-login-mfa) and the evolved CAPTCHA modules of [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus).

**Development preview.** No changes to the host authentication source or renderer are required. The extension supplies a bilingual form through the official login-extension API. It does not implement multi-user accounts or replace the terminal UI.

## Providers

| Type | Implementation |
| --- | --- |
| image | Local character PNG (captcha-canvas / Skia) |
| slider | Legacy local slider (weak bot resistance; compatibility only) |
| altcha | Local proof of work |
| tianai | Self-hosted Tianai companion, fixed SDK |
| tencent | Tencent Cloud CAPTCHA (CN / international) |
| geetest | GeeTest GT4 |
| turnstile | Cloudflare Turnstile |
| hcaptcha | hCaptcha |
| recaptcha | Google reCAPTCHA Enterprise |

Select one or several with `CAPTCHA_TYPE=image,altcha`. All selected providers must pass; a browser batch supports per-part verification and retry. Email OTP and TOTP are optional. With both enabled, `MFA_MODE=all` requires both; `any` allows either. Default CAPTCHA is off.

[Commercial CAPTCHA credential guide](docs/providers.md) · [简体中文](docs/providers.zh-CN.md)

## Installation

Requires Node.js 24+ and an Electerm Web checkout containing the login-extension API (tested with 6.3.6 commit `0ea3040`). Install this repository beside your Electerm Web checkout:

```sh
git clone https://github.com/nljie1103/electerm-web-captcha-plus.git
cd electerm-web-captcha-plus
npm ci
npm run build
```

In the host's `config.js`:

```js
import { createExtension } from '../electerm-web-captcha-plus/index.js'

export const extensions = [createExtension()]
```

Only one login extension can be registered at present. Keep any unrelated app extensions in the array.

In the host environment configure `ENABLE_AUTH=1`, a strong private `SERVER_PASS`, `PUBLIC_ORIGIN` for HTTPS deployments and, for example, `CAPTCHA_TYPE=image,altcha`. See [.env.example](.env.example) for every provider setting. Rebuild/start the host as its README describes. Native character/slider rendering requires platform-supported canvas binaries and fonts. Tianai requires the separately deployed [private companion service](services/tianai/README.md).

## Visual settings

Set `CAPTCHA_SETTINGS_DIR` to a persistent, absolute, private directory (e.g. `/var/lib/electerm-captcha`) in the host environment. The host process must own the directory (mode 0700) and have `ENABLE_AUTH=1` with a strong `SERVER_PASS`. Never place it under a web-served static directory. With this setting, the extension works even if all CAPTCHA and MFA features are initially off.

Sign in to Electerm Web, then open `/captcha-settings/` (prefix with the host's `BASE_PATH`, if set). The management page uses the host's existing session; it has no separate account. It provides provider checkboxes and fields, email enrollment, TOTP enrollment, recovery codes, a configuration check and rollback to the previous saved revision. The configuration check validates parameters, not live vendor verification. No third-party CAPTCHA scripts are loaded in the authenticated management page.

Every save requires the current host password and confirmation of newly enabled or changed email/TOTP credentials. Secrets already stored are masked; leave the field blank to retain the old value, or explicitly clear it. Keep the host recovery route available. Saving atomically activates a new policy for new logins without restarting the host. Existing authenticated sessions remain valid. Outstanding CAPTCHA challenges, receipts and pending MFA from the prior policy are invalidated. Recovery codes can be generated after activation; a new set invalidates the previous one. Saved settings take precedence over environment defaults. Always keep `CAPTCHA_SETTINGS_DIR` pointing to the same volume on restart.

Back up the directory as a unit while the host is stopped: `settings.sqlite` and `settings.key`. A missing key must be restored from backup; do not delete the key or database to work around a startup error. In a lockout, stop the host, restrict it to local access, and restore a known-good backup or use a deliberate host-only recovery procedure. Do not remove the settings directory configuration on a public server. This store is separate from the Plus project's database and is not an automatic migration.

## Security and limitations

- Legacy slider is not a strong behavioral CAPTCHA: the server checks the final puzzle position, not a verified movement trajectory. Keep it for compatibility only; prefer Tianai or another provider plus MFA.
- Tianai types are selected by checkboxes (slider, rotation, reconstruction, word click, proof of work), with random-one or all-selected modes.

- Verification is server-side; a provider callback alone cannot authenticate. All configured parts and the host password must pass before the host issues its session.
- Challenges and receipts are short-lived, source-bound and single-use. Browser batches additionally use a separate HttpOnly cookie; this cookie does not authorize HTTP or WebSocket.
- Third-party CAPTCHA scripts run in the login document and must be trusted. The authenticated UI is loaded in a fresh document after vendor-script login; this is not isolation from the vendor script during login.
- Provider credentials stay in server configuration. Configure real domains, keys, HTTPS and a private recovery route before enabling commercial providers. Never use test keys for production protection.
- Challenge state, rate limits and TOTP replay state are process-local; clustering, production load and real vendor services are not certified. Keep host recovery access. The optional visual settings page supports encrypted persisted configuration and recovery codes. A native settings-menu extension API is not yet available in the host; the page uses a separate same-origin URL.
- Host security is separate from this extension. The upstream lock file at the tested commit required a glob lock regeneration in the isolated fixture; no host source patches were made.

## Tests

Set `ELECTERM_WEB_DIR` to a built compatible checkout. Run `npm test` and `npm run test:browser`. The browser tests require Chromium (install Playwright Chromium or set `CHROMIUM_PATH`) and OpenSSL. They use isolated databases, local TLS SMTP, and real TOTP. Commercial API tests use injected synthetic responses, not real vendor credentials.

## License and credits

MIT, preserving the original Electerm MFA example license. The local Tianai browser SDK retains its upstream license in [assets/tianai/LICENSE](assets/tianai/LICENSE). The original authentication contribution was [electerm-web#39](https://github.com/electerm/electerm-web/pull/39); the official extension API was introduced in [#41](https://github.com/electerm/electerm-web/pull/41).
