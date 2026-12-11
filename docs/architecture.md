# Architecture

[简体中文](architecture.zh-CN.md) · **English**

Electerm Web CAPTCHA Plus is a login security extension for the official
Electerm Web host. It uses only the host's documented extension contracts and
never patches host authentication. This document describes the module
boundaries, the main flows, where data lives and the privilege model.

## Components

```text
Browser                    Electerm Web host (Node.js)              Server
───────                    ───────────────────────────              ──────
login form (form.js) ───▶  login hooks ──▶ index.js ─▶ login-mfa.js
                                                     ├─ captcha/*        ─▶ vendor APIs
                                                     └─ runtime/*        ─▶ Tianai JAR (loopback)
console (settings/native.js) ▶ appExtend ─▶ settings/routes.js
                                                     ├─ settings/store.js ─▶ settings.sqlite + settings.key
                                                     └─ update-queue.js   ─▶ online-update/ ◀─ update agent (systemd)
                                                                                                └─ root helper (sudo, fixed ops)
```

| Layer | Path | Responsibility |
|:---|:---|:---|
| Extension entry | `index.js` | Implements the host's `login` (`challenge`, `beforePassword`, `verify`, `clientFile`), `settings` and `appExtend` contracts; owns the active policy and swaps it atomically after a save. |
| Login engine | `login-mfa.js`, `login-captcha.js`, `smtp.js` | One-time CAPTCHA challenges and receipts, email OTP, TOTP with replay protection, recovery codes, per-client rate limits. All state is in process memory. |
| Providers | `captcha/` | One adapter per CAPTCHA type (`image`, `altcha`, `tianai`, `tencent`, `geetest`, `turnstile`, `hcaptcha`, `recaptcha`), each verifying on the server. |
| Settings server | `settings/routes.js`, `store.js`, `login-guard.js`, `ip-whitelist.js`, `updates.js`, `update-queue.js` | Authenticated management API under `/captcha-settings`, the encrypted settings store, login guard (IP ban, global pause), trusted IP source and whitelist, release checks and the update request queue. |
| Console UI | `settings/*.jsx`, `settings/*.css` | React and Ant Design security console, built by esbuild into `settings/native.js`; vendor SDK tests run in a separate sandboxed page (`isolated-test`). |
| Login UI | `form.jsx`, `ui/` | Login form components, bundled into `form.js` and served through the host's `clientFile`. |
| Tianai runtime | `runtime/`, `services/tianai/`, `assets/tianai/` | Starts the checksum-verified bundled JAR on loopback with an ephemeral port and a per-process token, stops it when idle; the SDK is served from fixed local assets. |
| Installer | `bootstrap.sh`, `scripts/quick_install.py`, `scripts/install.py`, `scripts/manage-host.js` | One-command install, upgrade, status and uninstall for source hosts and official Docker Compose deployments, with staging, backups and rollback. |
| Host jobs | `scripts/update-agent.py`, `scripts/provision_updater.py`, `scripts/job_errors.py` | The opt-in update agent (a systemd service running as the deployment user) processes online updates and proxy repairs requested from the console. |
| Proxy repair | `scripts/proxy_web.py`, `scripts/repair_proxy.py`, `scripts/proxy-root.py`, `scripts/proxy_config.py` | Detects the Nginx site in front of the host, authorizes and runs the root helper, and edits the host `.env`. |
| Tooling | `tools/`, `.github/` | Release consistency, license and required-check verification, CI, CodeQL, the release workflow and the disposable integration harness. Historical Electerm Web Plus synchronization tools are archived in `tools/legacy/` and are never run against the tree. |

## Login flow

1. The login form asks `challenge` for the configured CAPTCHA parts. Each
   part is generated on the server and bound to the browser cookie and the
   TCP peer; a verified part yields a one-time receipt.
2. `beforePassword` applies the login guard (temporary IP ban, global pause),
   then requires every configured part to have a valid, unused receipt. Only
   then does the host check the password.
3. `verify` runs after a correct password. With email OTP or TOTP enabled it
   starts a second step; the host issues its session only when that step
   succeeds. A whitelisted address skips CAPTCHA and MFA but not the
   password.
4. Saving settings prepares a complete new policy first and swaps it in
   atomically; outstanding challenges, receipts and pending second steps from
   the old policy become invalid. Existing host sessions are not revoked,
   because the host owns them (see [host-extension-api.md](host-extension-api.md)).

## Data

| Data | Location | Protection |
|:---|:---|:---|
| Policy, encrypted credentials, audit log, recovery-code digests, used TOTP steps | `settings.sqlite` in the settings directory (default `DB_PATH/captcha-plus`) | Directory 0700; secret fields AES-256-GCM with `settings.key`; never returned by ordinary API calls |
| Challenges, receipts, rate limits | Process memory | Expire; a restart invalidates them |
| Update and repair requests and status | `online-update/` in the settings directory | Private files exchanged with the update agent; the agent never executes paths or commands from them |
| Repair plan | Root-owned plan file written once with administrator consent | Read only by the root helper |

## Settings fields

A field has three possible sources, in order of precedence: the value saved
in the console, the host environment, and the built-in default. Fields that
are host-only (such as `SERVER_PASS`, `TIANAI_URL`, `TIANAI_TOKEN`) are
never editable in the browser, and secret fields are never sent back in
ordinary responses. Adding a field means updating its validation in
`settings/store.js`, its default in `settings/routes.js`, its credential and
reveal rules where applicable, `.env.example` and the documentation, with
tests for each.

## Privilege model

The web process runs as the deployment user and never gains general sudo.

- **Update agent.** Installed only with the installer's consent, as a systemd
  service of the same user. It accepts fixed request types from a private
  queue, downloads only stable tagged releases of this repository and runs
  the installer from that release. Stopping and starting a source host uses
  sudoers entries for exactly those `systemctl` commands.
- **Root helper.** `proxy-root.py` and `proxy_config.py` are copied once,
  root-owned, with explicit consent in a terminal, and are never replaced by
  web updates. They accept only `check`, `status`, `apply`, `rollback` and
  `commit` against a fixed root-owned plan; `revoke` needs the administrator's
  own sudo. Before Nginx parses anything as root the helper verifies the
  whole include tree. Every change is journaled with backups and rollback.
- **Protocol.** `PROTOCOL` in both helper files versions the interface.
  Compatible changes keep it; security fixes and interface changes increment
  it and require one terminal re-authorization per host. Digests of every
  released helper are recorded in `RELEASED_HELPERS` and checked by
  `tools/check-release.py`.

## Compatibility

| Area | Tested |
|:---|:---|
| Electerm Web host | 6.3.6 (`0ea3040`, oldest supported) and `f9bca38` (native Settings menu, upstream PR #43); official Docker image `zxdong262/electerm-web:6.3.6` |
| Runtime | Node.js 24; Java 21 for the embedded Tianai service |
| Architectures | amd64 and arm64 (GitHub-hosted runners) |
| Privilege and proxy | Debian 12 with sudo.ws; Ubuntu 26.04 with sudo-rs 0.2.13; BT/aaPanel directory layout with Nginx 1.26 |
| Not tested by CI | The BT panel application itself, real commercial CAPTCHA accounts, production hosts |

A scheduled workflow (`upstream.yml`) also runs the unit tests against the
latest upstream Electerm Web commit each week. It is informational and not a
release gate: a failure there means the upstream host changed and needs
review.

## Testing

Every release passes two stages: local tests on the development machine and
the required GitHub Actions checks (`tools/ci/required-checks.txt`). They
cover unit and regression tests on both supported hosts, the installer with
mocked system calls, a real Chromium with stubbed vendor SDKs, the real Java
Tianai service, and real systemd, sudo, Nginx and Docker scenarios in
disposable containers. See [AGENTS.md](../AGENTS.md) for the release gate.
