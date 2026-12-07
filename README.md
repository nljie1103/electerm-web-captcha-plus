# Electerm Web CAPTCHA Plus

[简体中文](README_cn.md)

An independent login-verification extension for the original [Electerm Web](https://github.com/electerm/electerm-web). Based on the official [login MFA example](https://github.com/electerm/electerm-web-login-mfa) and the evolved CAPTCHA modules of [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus).

**Development preview.** No changes to the host authentication source or renderer are required. The extension supplies a bilingual form through the official login-extension API. It does not implement multi-user accounts or replace the terminal UI.

## Providers

| Type | Implementation |
| --- | --- |
| image | Local character PNG (captcha-canvas / Skia) |
| slider | Legacy local slider from the official example |
| altcha | Local proof of work |
| tianai | Self-hosted Tianai companion, fixed SDK |
| tencent | Tencent Cloud CAPTCHA (CN / international) |
| geetest | GeeTest GT4 |
| turnstile | Cloudflare Turnstile |
| hcaptcha | hCaptcha |
| recaptcha | Google reCAPTCHA Enterprise |

Select one or several with `CAPTCHA_TYPE=image,altcha`. All selected providers must pass; a browser batch supports per-part verification and retry. Email OTP and TOTP are optional. With both enabled, `MFA_MODE=all` requires both; `any` allows either. Default CAPTCHA is off.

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

## Security and limitations

- Verification is server-side; a provider callback alone cannot authenticate. All configured parts and the host password must pass before the host issues its session.
- Challenges and receipts are short-lived, source-bound and single-use. Browser batches additionally use a separate HttpOnly cookie; this cookie does not authorize HTTP or WebSocket.
- Third-party CAPTCHA scripts run in the login document and must be trusted. The authenticated UI is loaded in a fresh document after vendor-script login; this is not isolation from the vendor script during login.
- Provider credentials stay in server configuration. Configure real domains, keys, HTTPS and a private recovery route before enabling commercial providers. Never use test keys for production protection.
- Challenge state, rate limits and TOTP replay state are process-local; clustering, production load and real vendor services are not certified. Keep host recovery access. Configuration is by environment, not a web settings page; official settings integration would need a separate host API. The Plus recovery-code and persistent configuration UI are not yet ported.
- Host security is separate from this extension. The upstream lock file at the tested commit required a glob lock regeneration in the isolated fixture; no host source patches were made.

## Tests

Set `ELECTERM_WEB_DIR` to a built compatible checkout. Run `npm test` and `npm run test:browser`. The browser tests require Chromium (install Playwright Chromium or set `CHROMIUM_PATH`) and OpenSSL. They use isolated databases, local TLS SMTP, and real TOTP. Commercial API tests use injected synthetic responses, not real vendor credentials.

## License and credits

MIT, preserving the original Electerm MFA example license. The local Tianai browser SDK retains its upstream license in [assets/tianai/LICENSE](assets/tianai/LICENSE). The original authentication contribution was [electerm-web#39](https://github.com/electerm/electerm-web/pull/39); the official extension API was introduced in [#41](https://github.com/electerm/electerm-web/pull/41).
