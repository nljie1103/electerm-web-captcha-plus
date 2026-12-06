# Electerm Web login MFA example

This server extension adds self-hosted character or slider CAPTCHA, one-time email codes and authenticator codes to the Electerm Web login page. The form supports English and Chinese. The implementation adapts [Jiu Liu’s contribution in electerm-web#39](https://github.com/electerm/electerm-web/pull/39), including its renderers, factor verification and regression tests.

## Install

Use Node.js 24 or newer and an Electerm Web checkout with the login extension API. For the draft implementation, use the `codex/login-extension` branch. Clone this example beside that checkout and install its dependencies.

```sh
git clone https://github.com/electerm/electerm-web-login-mfa.git
cd electerm-web-login-mfa
npm ci
```

The install builds the browser module `form.js`. For CAPTCHA, include optional dependencies and allow the skia-canvas install script. The native renderers require a supported platform and system fonts.

In the **Electerm Web** checkout, create or edit `config.js`. Add the extension to the existing array if you already have one.

```js
import { createExtension } from '../electerm-web-login-mfa/index.js'

export const extensions = [createExtension()]
```

Configure the **host's** environment or `.env`, then restart Electerm Web. For example, set `ENABLE_AUTH=1`, choose a unique `SERVER_PASS`, and set `CAPTCHA_TYPE=image`. With all extra factors off, the host uses its built-in form. Each enabled check must pass before the server issues the usual session cookie.

| Variable | Setting |
| --- | --- |
| `CAPTCHA_TYPE` | `none` (default), `image` or `slider` |
| `ENABLE_EMAIL_2FA` | `1` enables a six-digit email code |
| `SMTP_HOST`, `SMTP_PORT` | SMTP server and port. Port 465 uses implicit TLS. Other ports require STARTTLS. Default 587. |
| `SMTP_USER`, `SMTP_PASS` | SMTP credentials when required |
| `SMTP_FROM`, `AUTH_EMAIL` | Sender and fixed administrator recipient |
| `ENABLE_TOTP` | `1` enables a six-digit authenticator code |
| `TOTP_SECRET` | Private Base32 secret encoding at least 20 random bytes |

Generate a TOTP secret locally with `python3 -c 'import base64,secrets; print(base64.b32encode(secrets.token_bytes(20)).decode())'`. Enter it into your authenticator as SHA-1, six digits, 30 seconds. Keep SMTP credentials and the secret in server configuration. Configure HTTPS and `PUBLIC_ORIGIN` for an Internet-facing deployment.

CAPTCHAs expire after two minutes and are single-use. Email and TOTP challenges expire after five minutes and allow five attempts. Email delivery is limited to one message per minute per process. A renderer or email delivery failure blocks sign-in. Challenges, rate limits and TOTP replay protection live in memory and target a single server process. Restarting invalidates pending challenges and resets replay tracking. Behind a reverse proxy, several clients can share one peer-address rate limit. Factor recovery requires server configuration access.

## Verify with Electerm Web

In the compatible host checkout, install its dependencies and run `npm run build`. The browser tests also require OpenSSL 1.1.1 or newer on the path. Then run the following commands from this example. Tests use the sibling `../electerm-web` by default. Set `ELECTERM_WEB_DIR` to select a different host checkout.

```sh
npm test
npx playwright install chromium
npm run test:browser
```

The protocol tests cover real PNGs, replay, expiration, failed verification, renderer and mail failures, and protected HTTP and WebSocket sessions. The browser tests load this extension through a temporary `config.js` in a production Electerm Web instance under `/terminal`. They submit real image and slider challenges with email and TOTP, check that the intermediate step has no session cookie, and verify the protected request after sign-in. The test captures the generated CAPTCHA answer inside the isolated server. Nodemailer sends the actual email to a loopback STARTTLS mailbox using a temporary test certificate.

## License

MIT. Character images use captcha-canvas, slider images use node-puzzle and @napi-rs/canvas, and TOTP uses OTPAuth.
