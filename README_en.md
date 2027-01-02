<div align="center">

# 🛡️ Electerm Web CAPTCHA Plus

**Independent login security for the original Electerm Web.**

Add CAPTCHA, multi-factor authentication and access controls
to a self-hosted Electerm Web without replacing its terminal or patching its authentication source.

[![Version](https://img.shields.io/badge/version-v0.16.3-7356d8?style=for-the-badge)](https://github.com/nljie1103/electerm-web-captcha-plus/releases/tag/v0.16.3)
[![License](https://img.shields.io/badge/license-MIT-2da44e?style=for-the-badge)](LICENSE)
[![Node.js](https://img.shields.io/badge/Node.js-24%2B-339933?style=for-the-badge&logo=nodedotjs&logoColor=white)](https://nodejs.org/)

[简体中文](README.md) · **English**

[Installation](docs/install.md) · [Provider credentials](docs/providers.md) · [Releases](https://github.com/nljie1103/electerm-web-captcha-plus/releases)

</div>

---

## ✨ Features

| Feature | Description |
|:---|:---|
| CAPTCHA | Local character CAPTCHA, ALTCHA, embedded Tianai (outside BaoTa-managed directories) and commercial providers; all selected checks must pass, each with its own state, one configurable validity period (120 s by default) and its own retry |
| Availability | Background health monitoring, automatic Tianai recovery and idle sleep; optional per-slot fallback character CAPTCHA (off by default; every other slot still required) |
| MFA | Email OTP, TOTP, all/either mode and single-use recovery codes |
| Access controls | Trusted IP sources, one-click Nginx repair (source and Docker), allowlist, temporary IP bans and global login pause |
| Rate limiting & resource protection | Per-second and per-minute limits per IP, IPv6 prefix, session, account and globally, concurrency with bounded queues, per-provider resource budgets, mandatory ceilings that cannot be switched off, live console status ([guide](docs/rate-limiting.md)) |
| Security console | Only inside a genuine Electerm session, with the password once per session (optional, on by default) instead of at every change; bilingual, staged CAPTCHA tests, separate mail server, test message and email factor |
| Persistence | Encrypted credentials, audit, configuration rollback and TOTP replay protection |
| Online updates | Stable release checks, optional host updater (a restricted root host agent on Docker hosts) and terminal fallback |
| Lasting protection | Stays registered by default: in the deployment's own Compose file for Docker (survives panel rebuilds and image updates), checked before every start on source hosts; a host that would not enforce it does not start, never password-only |
| Installer | Interactive menu for source hosts, official Docker Compose and `docker run` containers: install and upgrade, components and their separate permissions, diagnostics, backup and recovery, uninstallation; afterwards the `electerm-captcha` management command |

The extension uses the official login extension API. It does not implement multi-user accounts or replace the terminal.

| Provider | Implementation |
|:---|:---|
| `image` / `altcha` | Local character image / proof of work |
| `tianai` | Embedded slider, rotation, reconstruction, word click and proof of work |
| `tencent` / `geetest` | Tencent Cloud / GeeTest GT4 |
| `turnstile` / `hcaptcha` / `recaptcha` | Cloudflare Turnstile / hCaptcha / Google reCAPTCHA Enterprise |
| `slider` | Legacy compatibility only; unsuitable as the sole public-facing protection |

See the [provider credential guide](docs/providers.md) for commercial services.

> **Installation support is not Tianai support.** CAPTCHA Plus installs and works in any directory, including directories managed by BaoTa (BT Panel). The built-in Tianai provider is **not supported** inside the directory trees BaoTa resets permissions on (for example `/www/server/panel/data/compose/<project>`) and stays disabled there; the other providers keep working. **Recommended:** deploy Electerm Web outside those trees, for example under `/www/docker/<project>`. See [where CAPTCHA Plus and Tianai are supported](docs/compatibility.md).

---

## 💻 Requirements

| Deployment | Prerequisites |
|:---|:---|
| Source | Built compatible Electerm Web, Node.js 24+, npm |
| Docker Compose | Official `zxdong262/electerm-web`, Docker Engine, compatible Compose |
| Installer | Linux/macOS, Bash, Python 3, Git, tar |
| Embedded Tianai (optional) | The bundled Java 21 runtime, installed with `--tianai`; supported only outside BaoTa-managed directories (below) |

Tested with Electerm Web 6.3.6 to 6.8.9 (official image up to 6.8.6); versions, digests and deployments are in [What is supported](docs/compatibility.md#tested-electerm-web-versions). Native Settings navigation requires [PR #43](https://github.com/electerm/electerm-web/pull/43) (`f9bca38` or compatible later build); older compatible hosts retain direct URL access. Character images and legacy sliders require working canvas binaries and fonts.

Stable versions are published through GitHub Releases. Before every release, GitHub Actions actually runs, on AMD64 and ARM64: source install, upgrade, rollback and uninstall; the official Docker image under Compose (6.3.6), with the root host agent and from `docker run` (6.8.6); and reverse-proxy IP repair on Debian 12 (sudo), Ubuntu 26.04 (sudo-rs), Nginx in the BT/aaPanel directory layout, and that layout on Ubuntu 26.04 with sudo-rs (including Nginx restarted by the panel outside its service). The BT panel itself and commercial accounts still require your own acceptance.

---

## 🚀 Quick start

> **Before installing:** Back up the host data and the entire extension settings directory, including `settings.sqlite` and `settings.key`. Keep host recovery access. Set `ENABLE_AUTH=1` and a strong private `SERVER_PASS`. Behind an HTTPS proxy use the exact HTTPS `PUBLIC_ORIGIN` with no path or trailing slash; leave it empty for local HTTP. Do not expose an unverified service publicly.

### One-command setup

After reviewing and trusting the [bootstrap script](bootstrap.sh), paste this single command in your server terminal (curl required):

```bash
curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.3/bootstrap.sh | bash
```

The script fetches a pinned version and opens the management menu. It first detects compatible source hosts, official Compose projects and containers read-only (a unique match is selected directly) and shows the deployment, versions, service, components and permissions. Every change first shows one complete plan and asks **once**; nothing changes before you confirm.

| Menu | Purpose |
|:---|:---|
| 1 Install / Upgrade | a first installation takes one answer for its components (Enter for all, `13` for Tianai and Nginx, `5` for the core extension only); an installed deployment is upgraded with components and permissions as they are |
| 2 Component Management | the Tianai runtime, online update, Nginx reverse proxy management (detect and verify, authorize the repair in the web console, repair now from the terminal, revoke, restore the original configuration) |
| 3 Service Maintenance and Diagnostics | health and security check, restart, rate limit status, logs |
| 4 Backup and Recovery | create and restore local backups, roll back to an official release, retention, cleaning |
| 5 Uninstallation | standard (keeps the extension data) or complete |
| 6 Language Settings | Simplified Chinese, English |

After installation, run `electerm-captcha` at any time to open the same menu, and `electerm-captcha help` for `status`, `doctor`, `logs`, `update`, `repair` and more; read-only commands work offline and without Electerm Web running. See [the management command](docs/install.md#the-electerm-captcha-management-command).

Docker hosts administered as root (such as BT/aaPanel): online update and proxy repair run in a restricted root host agent; the container never gets the Docker socket. See the [installation guide](docs/install.md#docker-hosts-administered-as-root-btaapanel).

New deployments bind to `127.0.0.1:8082` by default and store the generated password in a private `.env` file. Use an HTTPS reverse proxy for remote access. Status and uninstall use the explicit commands; the installer does not elevate the build process, install OS dependencies or overwrite custom configuration; systemd management may request sudo authorization.

Existing Compose deployments require persistent `/home/electerm/data` and matching DB_PATH. CAPTCHA Plus is registered in that Compose file (between marker comments); keep those lines when editing it. For a container started with `docker run`, pass `--container NAME` instead of a Compose file; complex configurations require manual integration. For noninteractive deployments, pass explicit arguments as described in the [installation guide](docs/install.md).

<details>
<summary>Existing manual registrations or custom config.js</summary>

Stop the host and back up data before running:

```bash
npm ci --include=dev
node scripts/manage-host.js install /opt/electerm-web
```

The installer preserves custom config.js. Register the actual extension entry in the existing extensions array without removing unrelated extensions. Only one extension can own login. See the [installation guide](docs/install.md).

</details>

---

## ⚙️ Usage and configuration

Sign in to the official host and choose **Settings → Login Security**. The independent console opens in a new tab using the existing host session, without a second account. Older hosts use `/captcha-settings/` directly, prefixed by BASE_PATH when set.

The **Online update** section checks stable releases. Choose that component on installation to upgrade from the console; see the [installation guide](docs/install.md#online-updates). The console's reverse-proxy IP repair is a separate permission: the installer infers the HTTPS hostname and site and can authorize it in the same installation plan, and it can be granted or withdrawn on its own at any time; see [Reverse proxy IP repair](docs/install.md#reverse-proxy-ip-repair).

The console is available even before CAPTCHA is enabled. Saved policy changes apply to new logins immediately without restarting; existing sessions remain valid, while old challenges, receipts and pending MFA are invalidated.

| Environment variable | Purpose |
|:---|:---|
| `ENABLE_AUTH` / `SERVER_PASS` | Host authentication and administrator password |
| `PUBLIC_ORIGIN` | Exact HTTPS proxy origin (the one recommended login domain) |
| `CAPTCHA_SETTINGS_DIR` | Persistent private settings directory; defaults to captcha-plus under DB_PATH |
| `PLUS_LOGIN_IP_SOURCE` / `PLUS_TRUSTED_PROXY_IPS` | Trusted IP identification and proxies |
| `CAPTCHA_TYPE` / `MFA_MODE` | Initial CAPTCHA combination and MFA mode |
| `TIANAI_URL` / `TIANAI_TOKEN` | Optional external Tianai service |

See [.env.example](.env.example). Saved settings take precedence over environment defaults. Use `--tianai` or `npm run setup` for the optional embedded Java runtime; no separate Tianai container is needed. See the [Tianai guide](services/tianai/README.md).

---

## 💾 Storage and security

| Data | Storage |
|:---|:---|
| Policy, encrypted credentials, audit, recovery-code digests and replay state | `settings.sqlite` |
| Encryption key | `settings.key` |
| CAPTCHA challenges, receipts and rate limits | Process-local memory |
| SSH bookmarks and terminal data | Original host data directory |
| Backups | A private host directory; manual ones are deleted only by you, the newest 2 automatic ones are kept after a passing health check ([details](docs/install.md#backup-and-recovery)) |

The default settings directory is `DB_PATH/captcha-plus`. A custom `CAPTCHA_SETTINGS_DIR` must be absolute, private, writable by the host (mode 0700) and outside web-served static directories. Its settings are backed up automatically before an upgrade; back up the host's own data yourself. The standard uninstall retains data but removes additional login protection. The store is independent of Plus and is not automatically migrated.

- The console needs a genuine administrator session for every request; the password step on entering it can be switched off, the session cannot ([details](docs/install.md#the-security-console)).
- Ordinary configuration responses omit secret values. Individual viewing needs the password once in the session and is audited without values; display expires after 30 seconds, section changes or window blur. The clipboard is not automatically cleared.
- Commercial CAPTCHA tests load vendor SDKs in a window of their own, which can reach the test and nothing else of the console. Verification is server-side; never use test keys for production protection.
- Behind a reverse proxy without a trusted IP source, all visitors share the proxy address's per-IP allowances (for example CAPTCHA issuance, adjustable under Rate Limiting & Resource Protection); after IP repair each real visitor address is counted separately.
- The official host's own login backoff counts by connection address. With a repaired proxy IP each visitor waits for his own failures; without it all visitors still share one budget ([details](docs/install.md#the-hosts-login-backoff-behind-a-proxy)).
- Saving stricter security settings ends the sessions that do not meet them, their terminals included; other changes end none ([what ends and what stays](docs/install.md#sessions-after-a-change)).
- Run one process per site; a second one can wait to take over ([details](docs/install.md#one-site-one-process)). Continuous address checks for allowlisted sessions would need host support; see [possible host capabilities](docs/host-extension-api.md).
- In a lockout, restrict external access and restore a known-good complete backup rather than deleting the key or database.

---

## 🛠️ Stack

| Layer | Technology | Purpose |
|:---|:---|:---|
| Server | Node.js 24+, ES modules | Official extension, authentication and management routes |
| Frontend | React, Ant Design, esbuild | Login form and security console |
| Storage | Node.js SQLite, crypto | Private persisted encrypted settings |
| Optional service | Java 21+, Tianai SDK | Embedded CAPTCHA |
| Installer | Bash, Python 3, Docker Compose | Installation lifecycle |

```text
├── index.js          # Official extension entry
├── login/            # Login engine: CAPTCHA challenges and second factor
├── ui/               # Login form components (form.jsx), built into form.js and client/
├── limits/           # Rate limiting and resource protection engine
├── captcha/          # Provider adapters
├── settings/         # Console, routes and storage
├── runtime/          # Embedded Tianai runtime
├── scripts/          # Installer and build helpers
├── services/tianai/  # Embedded Tianai service source, reproducible build
├── examples/         # Compose example
├── docs/             # Installation, provider and architecture guides
├── tools/            # Release checks, CI, lint and archived tools
└── test/             # Unit, browser and installer tests
```

Module boundaries, the login flow and the privilege model are described in the [architecture overview](docs/architecture.md).

---

## 🧪 Build and test

After installing dependencies, build with `npm run build`. Set ELECTERM_WEB_DIR to a built compatible host and run:

```bash
npm ci --prefix tools/test   # test-only packages; host installations never download them
npm test
npm run test:browser
npm run test:installer
npm ci --prefix tools/lint && npm run lint
```

Browser tests require Chromium and OpenSSL; commercial APIs use synthetic responses. `npm run test:runtime` starts the real Java Tianai service, and the bundled JAR reproduces byte for byte from source. Code style is enforced with ESLint and Ruff. Installer unit tests mock system calls; `tools/ci/integration/run.sh` runs the real installer, sudo, systemd, Nginx and Docker in disposable containers. GitHub Actions runs all of these on AMD64 and ARM64 for every push, and a release is published only from a commit that passed them; see [AGENTS.md](AGENTS.md).

---

## 🗺️ Roadmap

Unified rate limiting and resource protection shipped in v0.12.0; see [rate limiting](docs/rate-limiting.md). v0.13.0 is a quality release that fixes security and performance issues on the sign-in path and cleans up the repository. v0.14.0 loads CAPTCHAs faster and verifies the release signature before every installation and update; see [performance](docs/performance.md) and [release signatures](docs/install.md#release-signatures). v0.14.1 repairs the reverse proxy's visitor address in more arrangements, supports containers started with `docker run` and states the [hostname rules](docs/providers.md#login-hostnames-and-several-domains) of commercial CAPTCHAs. v0.14.2 reorganizes the management menu, separates the online update and Nginx repair permissions and adds complete backup, recovery and uninstallation. v0.15.0 gives every CAPTCHA a life and a retry of its own, makes the tests of commercial CAPTCHAs work and replaces the password at every change with one per console session. v0.15.1 completes the one-click Nginx repair on panel hosts for source and Docker deployments. v0.16.0 keeps the repair and its result clear across the restart and the new sign-in, names the cause when a commercial CAPTCHA fails, and can [replace an unusable sign-in CAPTCHA](docs/install.md#no-usable-sign-in-captcha) from the host. v0.16.1 shows domains and the backend address first and lets a deployment be chosen by number, repairs the replacement of a single provider, and can [switch sign-in CAPTCHAs on, off or off for a limited time](docs/install.md#sign-in-captchas-from-the-command-line) from the command line. v0.16.2 no longer takes an HTTP 5xx answer for a passed check of the reverse proxy, and undoes a repair that cannot be confirmed. v0.16.3 lets each visitor behind a reverse proxy wait for their own failed sign-ins only, applies stricter settings to [browsers that are signed in](docs/install.md#sessions-after-a-change), and says what is known about each commercial CAPTCHA. Further plans are on the [roadmap](docs/roadmap.md).

---

## 📄 License and credits

[MIT License](LICENSE), preserving the original Electerm example license. Licenses of the bundled Tianai SDK, the Tianai Java library and other third-party components are listed in [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md).

An independent third-party extension based on [Electerm Web](https://github.com/electerm/electerm-web), the [official login MFA example](https://github.com/electerm/electerm-web-login-mfa) and [Electerm Web Plus](https://github.com/nljie1103/electerm-web-plus). Upstream integration: [#39](https://github.com/electerm/electerm-web/pull/39), [#41](https://github.com/electerm/electerm-web/pull/41), [#43](https://github.com/electerm/electerm-web/pull/43).

[Contributing](CONTRIBUTING.md) · [Security reports](SECURITY.md) · [Releases](https://github.com/nljie1103/electerm-web-captcha-plus/releases)
