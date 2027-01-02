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
login form (form.js) ───▶  login hooks ──▶ index.js ─▶ login/engine.js
  └ its files (client/) ─▶ appExtend ──────────────────▶ login/client-files.js
                                                     ├─ limits/*         (admission before any work)
                                                     ├─ captcha/*        ─▶ vendor APIs
                                                     └─ runtime/*        ─▶ Tianai JAR (loopback)
console (settings/native.js) ▶ appExtend ─▶ settings/routes.js
                                                     ├─ settings/store.js ─▶ settings.sqlite + settings.key
                                                     └─ update-queue.js   ─▶ online-update/ ◀─ update agent (systemd)
                                                                                                └─ root helper (sudo, fixed ops)
```

| Layer | Path | Responsibility |
|:---|:---|:---|
| Extension entry | `index.js` | Implements the host's `login` (`challenge`, `beforePassword`, `verify`, `clientFile`), `settings` and `appExtend` contracts; owns the active policy and swaps it atomically after a save. `runtime/graceful-stop.js` ends the host process when it was asked to stop and its work is finished, because current hosts catch that signal without ending. It reads the host's own list of running components (`listWidgetInstances` of `src/app/widgets/load-widget.js`), an internal module of the host: where that is missing, the stop says that the components could not be seen. |
| Host compatibility | `host-compat.js`, `scripts/manager/host_compat.py` | What the extension relies on in Electerm Web beyond its extension contract: the session cookie the management API binds to and the files that identify a compatible host. `test/host-compat.test.js` checks each item against every pinned host. |
| Login engine | `login/` | `engine.js` composes `captcha.js` (one-time CAPTCHA challenges and receipts, each part with its own state and deadline, per-client issuance limits) and `second-factor.js` (email OTP, TOTP with replay protection, recovery codes); `validity.js` is the one rule for how long a verification counts; `legacy-captcha.js` renders the local image and slider challenges, `smtp.js` sends mail and `mail-text.js` holds its wording. All state is in process memory. `client-files.js` serves the login page's built files. |
| Rate limiting | `limits/` | One protection engine (`engine.js`, created once per process in `index.js`) used by every protected path: CAPTCHA issuance, regeneration and verification, sign-in, MFA, recovery codes, email and health probes. `catalog.js` lists every limit with its default, range and the mandatory ceilings that stay on when rate limiting is switched off; `window.js` holds bounded sliding windows, `gate.js` concurrency with bounded FIFO queues, `identity.js` the client, IPv6-prefix and session keys, `policy.js` validation, `outcomes.js` the 429 and 503 answers, `stats.js` aggregate counters and `status-file.js` the file read by `electerm-captcha limits`. See [rate-limiting.md](rate-limiting.md). |
| Providers | `captcha/` | One adapter per CAPTCHA type (`image`, `altcha`, `tianai`, `tencent`, `geetest`, `turnstile`, `hcaptcha`, `recaptcha`), each verifying on the server. `health.js` and `health-probes.js` monitor their availability; `character-js.js` is the pure JavaScript fallback renderer; `health.js` also names every audit event the monitor writes, which `settings/store.js` accepts and `settings/audit-text.js` puts into words; `errors.js` separates an unavailable provider from a rejected answer, and an answer with an error status (Turnstile's HTTP 400) from none; `vendor-http.js` is the one HTTP client of the commercial verification APIs (see below). |
| Settings server | `settings/routes.js`, `settings/routes/`, `schema.js`, `validation.js`, `field-status.js`, `managed-settings.js`, `store.js`, `login-guard.js`, `ip-whitelist.js`, `updates.js`, `update-queue.js`, `console-session.js`, `policy-changes.js` | Authenticated management API under `/captcha-settings` (one module per route group sharing `routes/context.js`, see [Console authorization](#console-authorization)), the settings schema and its validation, what the console may learn about each field, the encrypted settings store, login guard (IP ban, global pause), trusted IP source and whitelist, release checks and the update request queue. |
| Console UI | `settings/native-security.jsx`, `settings/console/`, `settings/*.jsx`, `settings/*.css` | React and Ant Design security console, built by esbuild into `settings/native.js`. `native-security.jsx` owns the draft and every API request (`console/client.js`), behind the password step of `console/gate.jsx`; each section (`console/sections/`) renders from `ConsoleContext`, and `console/save-rules.js` decides when a draft may be saved. Local CAPTCHAs are tested in the page (`native-test.jsx`), commercial ones in a window of their own (`test-window.jsx`), whose stages `test-stages.jsx` and `test-advice.js` explain. `host-job.js` follows an update or a repair across the restart it causes; `repair-result.jsx` announces a repair's result only in the console, after signing in, with whether it still holds. `console/sections/limit-status.jsx` shows the same figures as `electerm-captcha limits`, and `runtime-text.js` has the words and the remedy for every state of the Tianai runtime. |
| Login UI | `form.jsx`, `ui/`, `scripts/build.js` | Login form components. `form.js` is only a loader (`ui/entry.js`), which the host serves through `clientFile`; it requests the challenge while the form itself loads from `client/`. `ui/captcha-controller.js` holds the state of every CAPTCHA part, `ui/sdk-loader.js` is the one loader of the vendor SDKs, `ui/widget-painted.js` decides whether a vendor's widget is really there, `ui/tencent-attempts.js` ends an attempt of Tencent's for good, whatever its script still loads (kept for five minutes and 16 attempts at most, then let go with its timer and observer), `ui/console-return.js` leads back to the console after a sign-in that began there, `ui/request.js` is the one place that sends requests (see [The login page's files and requests](#the-login-pages-files-and-requests)). |
| Tianai runtime | `runtime/`, `services/tianai/`, `assets/tianai/` | Starts the checksum-verified bundled JAR on loopback with an ephemeral port and a per-process token; one shared, budgeted start with warm-up, idle sleep that waits for outstanding challenges, crash recovery and keep-alive (see below). The SDK is built into one self-contained document for its sandboxed frame. |
| Installer | `bootstrap.sh`, `scripts/quick_install.py`, `scripts/install.py`, `scripts/manager/`, `scripts/manage-host.js` | One-command install, upgrade, status and uninstall for source hosts and official Docker Compose deployments, with staging, backups and rollback. `install.py` is the command line and runs every action in one order: read-only inspection (`manager/preflight.py` and the `assess` functions of `provision_updater` and `proxy_repair/terminal_setup`), one execution plan and one confirmation (`manager/consent.py`), execution, and one result (`manager/report.py`) built from what an inspection finds afterwards (`manager/results.py`): success, partial success, or failure with a rollback that counts as verified only when the earlier version, registration and behaviour are found again. `host_actions.py` holds the actions besides install, upgrade and uninstall (permissions, restart, backup, restore, cleaning, a new Docker deployment). Code that performs a planned operation asks `consent.approved()` with the facts it is about to act on; an operation outside the accepted plan is not performed, and facts that differ from it stop the run. `quick_install.py` finds the deployment, asks for the components and hands over to `install.py`. `manage_cli.py` is the persistent `electerm-captcha` command (launcher and records in `manager/command.py`); it reuses the menu (`tui.py`) and `install.py`, and runs installs and upgrades from an installed copy through an exact release downloaded by `manager/release.py`. `manager/signature.py` verifies a release's signature before anything from it runs, for `bootstrap.sh`, the command and the update agents. `manager/target.py` describes one deployment, `components.py` the one-answer component selection and the state of the Tianai runtime (whether the deployment's location supports it comes before its files), `tianai_runtime.py` the installation or repair of that runtime alone, `access.py` the two host permissions per deployment type, `status.py` the menu's state, `health.py` the full check, `logs.py` and `redaction.py` the logs, `backups.py` and `restore.py` local backups, `removal.py` the complete uninstall and what it leaves, `inventory.py` the one list of deployments the menu and every command use, `overview.py` what tells them apart, `login_captcha.py` and `captcha_status.py` the sign-in CAPTCHAs from the host (with `scripts/login-captcha.js`), `progress.py` the stages on the terminal and the operation log, `nginx_sites.py` what an ordinary user can know about Nginx and the deployment's domains without sudo, `messages.py` the Chinese wording of every fixed message. `manager/` also holds the shared host management (`common`, `host_env`, `host_compat`, `deploy`, `systemd`, `source_install`, `docker_install`) that provisioning, the update agent and proxy repair use. |
| Host jobs | `scripts/update-agent.py`, `scripts/provision_updater.py`, `scripts/job_errors.py` | The opt-in update agent (a systemd service running as the deployment user) processes online updates and proxy repairs requested from the console. Each is a capability of its own: an option in its root-owned unit withholds it (`--no-update`, `--no-repair`), and the service goes when neither is left. |
| Proxy repair | `scripts/proxy_repair/`, `scripts/proxy-root.py`, `scripts/proxy_config.py`, `scripts/proxy_web.py` | Detects the Nginx site in front of the host, authorizes and runs the root helper, and edits the host `.env`. `proxy_repair/` holds the deployment-user side: `root_helper` (installed helper files, digests, calls), `repair_plan`, `nginx_route` (the HTTPS site and the running Nginx master), `site_files` (the ownership of every loaded file, asked through the administrator's sudo where only root may look, as in BaoTa/aaPanel's site directories), `sudo_rule`, `terminal_setup` (assessing and applying authorization, repair and migration), `near_misses` (sites that forward to the deployment but cannot be repaired, each with its reason), `verification` (whether the proof of the last repair holds now), `web_job` (repair job of a source host, journal, recovery, revoke), `docker_job` (the same for Docker), `undo` (after a failed repair: looks again and decides what is reported) and `env_file`. `proxy-root.py` with `proxy_config.py` is the root helper itself; both sides identify the Nginx master the same way (`proxy_config.select_master`: the unit's main process, or for a unit without one the only root master in its control group; when the BT/aaPanel panel restarted Nginx outside the unit, `proxy_config.panel_master` identifies that master by its binary's identity, namespaces, compiled configuration and ownership). `proxy_web.py` only keeps the names that update agents of v0.7.5 and earlier import after an online update. |
| Tooling | `tools/`, `.github/` | Lint tooling (`tools/lint/`) and test-only packages (`tools/test/`) with their own lockfiles, kept out of host installations. Release consistency, license and required-check verification, CI, CodeQL, the release workflow and the disposable integration harness. The historical Electerm Web Plus synchronization tools were removed in v0.13.0 and remain only in Git history. |

## Login flow

1. The login form asks `challenge` for the configured CAPTCHA parts. Each
   part is generated on the server and bound to the browser cookie and the
   TCP peer. A part the server accepted counts for the validity period
   (`login/validity.js`) and then ends alone: the receipt that needed it is
   withdrawn, the other parts stay, and a new one is issued when that part
   was verified again. A receipt is used once.
2. `beforePassword` applies the login guard (temporary IP ban, global pause;
   an IPv6 client is its `RL_IPV6_PREFIX` network, as for the rate limits),
   and the sign-in rate limits (per client, global, concurrency and the
   per-account backoff; a refusal answers 429 with `Retry-After`), then
   requires every configured part to have a valid, unused receipt. Only
   then does the host check the password. When a part expired on the way, the
   answer says which (`captcha-expired`), so the page repeats that part and
   keeps the password. A request refused at that point
   counts toward its address's ban but not toward the global pause, which an
   allowlisted address is not held by (docs/install.md, Login protection).
   The host's own backoff counts every refusal per TCP peer. For a visitor
   whose address is verified `login/visitor-budget.js` keeps that count
   instead (`limits/visitor-backoff.js`, the host's numbers): it answers the
   failure itself and lets the hook reject, which the host does not count.
   Its contract does not say so, hence only with a `browser-auth.js` whose
   digest `host-compat.js` lists; otherwise the host counts as it always has.
3. `verify` runs after a correct password. With email OTP or TOTP enabled it
   starts a second step; the host issues its session only when that step
   succeeds. A whitelisted address skips CAPTCHA and MFA but not the
   password.
4. Saving settings prepares a complete new policy first and swaps it in
   atomically; outstanding challenges, receipts and pending second steps from
   the old policy become invalid. `login/sessions.js` remembers how each
   session was obtained (exempt by the allowlist, or which second factors, as
   fingerprints) and, after a committed change, signs those out at the host
   that do not meet the new policy: `hostSignOut` in `host-compat.js` sends the
   host's own `/api/logout` for that session over loopback and then checks that
   the host refuses it. The session that made the change goes last, after its
   answer. What cannot be ended is refused by the console and tried again.
5. Settings that something else saved (the host terminal, another process) are
   adopted before the next sign-in and within ten seconds
   (`settings/follow-store.js`). `runtime/instances.js` notices a second live
   process on the settings directory and, with `PLUS_SINGLE_ACTIVE=1`, lets only
   one of them go on to listen (docs/install.md, One site, one process).

## The login page's files and requests

The host serves `form.js` uncompressed and uncached on every visit, so it is
a loader of about one kilobyte. `scripts/build.js` puts everything else in
`client/` under names that contain the hash of their content;
`login/client-files.js` reads that fixed list once at startup and serves it
under `/api/login/client/`, compressed and cacheable for good. An upgrade
changes the names, so old and new files never mix. A missing build stops the
start instead of serving a page without a form. Challenges, answers, tokens
and settings are always answered with `no-store` and never pass through this
path.

1. The loader sends the first `challenge` request, opens connections to the
   vendors that challenge names, and imports the form, all at once.
2. When the challenge is known, the form starts what its providers need: the
   vendor SDKs (each from its vendor, unmodified, once per document), the
   ALTCHA code, the Tianai frame. Nothing is loaded or contacted for a
   provider that is not in the challenge.
3. Parts are independent. The browser verifies at most two at a time and
   asks for one new challenge at a time; the server allows one request per
   part (`entry.busy`) and numbers its answers (`sequence`), so the page
   keeps the newest state when answers cross. `ui/captcha-controller.js` is
   the state machine of each part (uninitialized, loading, initializing,
   ready, verifying, verified, expired, failed, unavailable); an event of a
   widget that was replaced since is ignored. A slow or starting provider
   never holds up another part, and the receipt still needs every part.
4. Every request has a deadline and none is repeated without the visitor.
   Only a vendor script that could not be fetched is requested once more.

The Tianai SDK runs in a sandboxed frame of opaque origin, for which
browsers cache no subresource. Its document therefore contains the SDK, and
the document itself is cached. Its Content-Security-Policy names its two
scripts by hash and allows no network access.

`captcha/vendor-http.js` keeps connections to the verification APIs open for
45 s and opens one when a challenge with a commercial part is issued, so the
verification does not start with DNS, TCP and TLS. Only connections are
shared: a token is sent in its own request and its answer is used once. A
request is repeated once, and only when it never left this server or the
vendor documents an idempotency key (Turnstile). A redirect, an oversized
answer, a timeout or a network error is never a success. With
`NODE_USE_ENV_PROXY` or `--use-env-proxy` the requests go through Node's own
`fetch`, as before v0.14.0.

Measurements are in [performance.md](performance.md).

## Console authorization

`settings/routes/context.js` builds three chains, and every route uses one:

1. `protect`: the host's own `requireSession` (session cookie, expiry and,
   for anything but reading, the request's origin), then the administrator's
   identity. Nothing a request says about itself is read. The page, its
   assets and the password step use only this.
2. `manage`: also the console authorization of this session, unless the
   active policy says `ENABLE_CONSOLE_PASSWORD=0`. All data and all
   operations use it. `change` adds the JSON content type, which a cross-site
   form cannot send.
3. `elevated`: also a password verified in this session whatever the setting
   says. Showing a stored secret and starting a task on the host use it.

`settings/console-session.js` keeps the authorization in memory, keyed by a
hash of the session cookie and the identity: it cannot outlive the session,
move to another one or survive a restart, and nothing in the browser
represents it. Saving a policy that switches the setting on clears them all.

A test of a commercial CAPTCHA is a top-level window without an opener. Its
Content-Security-Policy limits its requests to `api/test/` of this server and
to the vendors, forbids frames of this origin, popups and top navigation, and
the engine behind it (`settings/routes/tests.js`) has its own challenges: a
test receipt is no sign-in receipt.

## Availability and fallback

`captcha/health.js` keeps one state per enabled provider (UNKNOWN, HEALTHY, REACHABLE,
SLEEPING, STARTING, DEGRADED, UNAVAILABLE, RECOVERING, CONFIG_ERROR) and per
fallback renderer (`renderer:native`, `renderer:js`).

- Only the monitor's probes change a state. Probes run on a timer (at most
  two at a time, each with a timeout); a login request may only ask for an
  earlier probe (`signal`, at least 10 s apart per provider). Wrong answers,
  rejected tokens, refreshes and request fields never reach the monitor.
- A probe result is ok, reachable, sleeping, starting, unavailable, config,
  rate-limited, restricted or inconclusive. Unavailable while this process is overloaded
  (event-loop p99 above 250 ms, load average above three times the CPUs,
  issuance near its global budget) counts as inconclusive.
- `failures` consecutive conclusive failures, then bounded recovery (Tianai
  restarts, `attempts` per `cooldown` window), then UNAVAILABLE. An outage
  stays confirmed through RECOVERING until `successes` consecutive healthy
  probes (hysteresis). Rate-limited and inconclusive results neither begin nor
  end one. A commercial CAPTCHA is replaced for at most 30 minutes after the last
  failed probe (`evidenceMs`), whatever the interval, and `failoverActive` asks
  this for every challenge; local services keep theirs for three intervals if
  that is longer.
- Commercial providers are probed only when failover is authorized for them,
  within `probeBudget`: a bucket that refills every 5 minutes (reCAPTCHA 10)
  and holds 8 (6) requests. That is an average; the minimum between two of them
  is one minute, whatever asks for them;
  after HTTP 429 a wait that doubles up to an hour.
- Tencent and GeeTest: `captcha/reachability.js` asks the documented
  verification interface without key, ID or proof. An answer in its documented
  form is REACHABLE, never HEALTHY; only no answer or HTTP 5xx, three times in
  a row, is an outage, and only `CAPTCHA_FAILOVER_REACHABILITY` lets it replace
  them.
- A state belongs to the settings it was seen under (`providerFingerprint`):
  other keys start from UNKNOWN, and a probe that began before is dropped.
- `captcha/outcomes.js` counts what became of real verifications, in fixed
  categories and without a request of its own; `captcha/diagnosis.js` makes five
  separate facts and one advice of it for the console and, through the status
  file, for the terminal (`scripts/manager/captcha_diagnosis.py`).

`login/captcha.js` decides failover per requirement when it issues a
challenge, from `health.failoverActive(provider)` (monitored, authorized,
confirmed) and, for a commercial CAPTCHA, from the hostname the visitor signs
in on: `captcha/hostnames.js` must know it as expected for that provider.
Where a hostname is not among the expected ones nothing is issued at all, and
neither case reaches the monitor. A replaced requirement keeps its key and gets its own character
challenge (answer, ID, deadline) from the first healthy renderer, native then
pure JavaScript; none means the challenge is refused (fail closed). The
server records which method serves each key (`entry.effective`), and
verification uses only that record. A provider that cannot answer during
verification yields 503 `captcha-unavailable`, never a rejected answer
(401 with the same code when the challenge has only that part).

## The managed Tianai runtime

`runtime/managed-tianai.js` is a small state machine: sleeping, starting,
running, stopping, error, restricted, disabled. Before any start (and at each
health probe) it asks `runtime/environment.js` where the deployment lives,
at most once a minute: only a `supported` location lets Tianai start; a
BaoTa-protected tree (`protected_environment`) or an unverified location
(`unknown`) stops it and reports the provider as RESTRICTED, with no failure
count and no recovery attempts ([compatibility](compatibility.md)). Docker
containers read `host/environment.json`, written for their container id by
the installer and the host agent (`scripts/manager/environment.py` and
`docker_host.write_environment`); source deployments assess their own
directory. Only the bundled Java runs unless `TIANAI_ALLOW_SYSTEM_JAVA=1`;
it is checked against `.runtime/jre.manifest.json` before a start and
nothing changes file modes at runtime. `ensure()` shares one start between all
callers; a start is budgeted (5 per 10 minutes), backs off for 3 s after a
failure, and is ready only after the process reports its port, passes
`/health` and generated one challenge of each configured type, all within a
45 s budget. The Java path is found once (with a 20 s `java -version`
timeout) and the JAR checksum is verified asynchronously. With idle sleep on,
the process stops after the idle time, but never while a call is running or a
challenge it issued may still be verified (Java keeps challenges for 120 s).
With sleep off, an unexpected exit is restarted with growing delays. The
host never waits for Java: its own start runs beside this one, and opening a
login page that shows Tianai starts a sleeping service (`login/captcha.js`),
so it is usually ready when the visitor clicks. A request that needs the
starting service waits without holding its rate limit permits. A
challenge whose process exited is reported as `state-lost` (unavailable), not
as a wrong answer. `probe()` never wakes the service.

## The management command

`scripts/manage_cli.py` is the persistent `electerm-captcha` command; its
launcher and deployment records are managed by `manager/command.py`. It
reuses the menu (`tui.py`) and `install.py`; run from an installed copy,
installs and upgrades go through an exact release downloaded by
`manager/release.py`. Read-only commands change nothing; changes keep the
installer's one plan and confirmation. `electerm-captcha limits` reads the
status file the protection engine writes (`limits-status.json` in the
settings directory, mode 0600, no client addresses).

Which deployment a command or menu session means is settled once, by
`manager/inventory.py`: recorded and discovered deployments are one list,
one entry per Compose service, standalone container or systemd unit, in an
order that depends on nothing else. A number is resolved at once; after
that the entry itself is used. A plan keeps a fingerprint of its
deployment (`overview.fingerprint`), and `consent.accept` checks it again
after the confirmation. A blank name matches nothing: a path made of it
would be the current directory.

What is at a deployment's address is judged in `manager/listeners.py`, by
address and by evidence, never by the port alone: which sockets of
`/proc/net/tcp*` take a connection to it, and whether one belongs to the
service (Docker's published bindings, the unit's or container's processes, or
the directory a process of this user runs from). `overview.backend` turns
that into seen, configured or unknown, and everything else follows from it:
which Nginx sites reach the deployment (`nginx_sites.sites`), whether an
answer at the address says anything about its extension, and whether the plan
still holds when it is confirmed. The check after each start
(`manage-host.js verify`) asks the service's own address as well.

### Sign-in CAPTCHAs from the host

`recover-captcha`, `--enable-captcha`, `--disable-captcha` and
`--restore-captcha` go through one installer run (`manager/login_captcha.py`)
and the extension's own `scripts/login-captcha.js`. What a request means and
whether it is allowed is decided in one place, `settings/host-captcha.js`,
for the plan and for the write: the first call answers what it would do, the
second carries it out only for the same settings revision and the same
result. A caller never supplies a list, so providers that stay are not
"added" and need no permission of their own, and no request can switch every
CAPTCHA off.

A change is recorded in the settings database in the same transaction as the
policy (`captcha_changes`; `settings/store.js`). A temporary one is ended by
the service (`settings/captcha-change.js`): when it reads its settings at
startup, by a timer, and before a sign-in request should the timer be late.
Ending it is a revision of its own that changes `CAPTCHA_TYPE` only. If it
cannot be written, the original policy is enforced from memory and the write
is tried again every minute. Any other writer of `CAPTCHA_TYPE` marks the
change as superseded. The policy the process really enforces is part of
`limits-status.json`, so the host can compare it with what is saved.

Without the extension nothing ends a change, and the kept settings would hold
the temporary choice for whoever installs again. So a standard uninstallation
ends it first (`login_captcha.ended_for_uninstall`): through the same script,
read back from the database, again when somebody saved meanwhile, and it
removes nothing unless the change is found ended. Not being able to tell
counts as "may be in force".

The menu shows state and starts one `install.py` run per operation; it holds
no installer logic, no security policy and no second confirmation. Its state
(`manager/status.py`) comes from files, systemd, Docker and the local
listener: no GitHub request, no Tianai start and nothing written. The
installer hands its result to the menu in a private file, so an operation is
never judged by an exit status alone.

## Data

| Data | Location | Protection |
|:---|:---|:---|
| Policy, encrypted credentials, audit log, recovery-code digests, used TOTP steps | `settings.sqlite` in the settings directory (default `DB_PATH/captcha-plus`) | Directory 0700; secret fields AES-256-GCM with `settings.key`; never returned by ordinary API calls. Sign-in audit entries are written once per event-loop turn, in one transaction |
| Challenges, receipts, rate-limit counters | Process memory, bounded (8192 tracked clients, 4096 sessions) | Expire; a restart clears them (docs/rate-limiting.md) |
| Rate-limit status (`limits-status.json`) | Settings directory | 0600; counts and limits only, never an address |
| Server failure log (`failure-log.js`) | The host process's standard error (systemd journal or container log) | One line per area and fixed code with the error's class and system code (`EACCES`, `ECONNREFUSED`), never its message or any value; repeats within a minute are counted, not printed |
| Update and repair requests and status | `online-update/` in the settings directory | Private files exchanged with the update agent; the agent never executes paths or commands from them |
| Backups | `backups/saved/` beside the Compose file, or `~/.local/state/electerm-captcha-plus/backups/` on source hosts | Directories 0700, files 0600; a manifest with a digest of every file and the deployment's identity; database and key are checked as a pair before use |
| Repair plan | Root-owned plan file written once with administrator consent | Read only by the root helper |

## Settings fields

Every managed field is declared once in `settings/schema.js`: its default,
numeric range, whether it is secret, and its group or provider. The store,
the routes, the credential status and reveal rules, and the console's field
labels all derive their lists from it; `settings/validation.js` holds the
server-side rules. A field has three possible sources, in order of
precedence: the value saved in the console, the host environment, and the
schema default. Host-only fields (such as `SERVER_PASS`, `TIANAI_URL`,
`TIANAI_TOKEN`) are never editable in the browser, and secret fields are
never sent back in ordinary responses. Adding a field means declaring it in
the schema, adding a validation rule if it needs one, and documenting it in
`.env.example`; `test/schema.test.js` fails when `.env.example` or the
console labels disagree with the schema.

## Privilege model

The web process runs as the deployment user and never gains general sudo.

- **Update agent.** Installed only with the installer's consent, as a systemd
  service of the same user. It accepts fixed request types from a private
  queue, downloads only stable tagged releases of this repository, verifies
  their signature with the key of the installed release
  (`manager/signature.py`) and runs the installer from that release. Stopping and starting a source host uses
  sudoers entries for exactly those `systemctl` commands. Online update and
  console repair are authorized separately: the unit's options say which one
  the agent may carry out (it refuses the other even if asked), the console
  repair also needs the helper's own sudoers rule, and the shared service
  entry goes with the last of them.
- **Root helper.** `proxy-root.py` and `proxy_config.py` are installed
  root-owned with explicit consent in a terminal and updated only by a
  terminal install or upgrade, within its one plan; web updates never
  replace them. They accept only `check`, `status`, `inspect`, `apply`, `rollback`
  and `commit` against a fixed root-owned plan; `revoke` needs the administrator's
  own sudo. Before Nginx parses anything as root the helper verifies the
  whole include tree. Every change is journaled with backups and rollback.
  The helper undoes an `apply` that fails, and that can fail as well, so after
  every attempt the repair job asks it again (`inspect`) and reads the trust
  settings and the service once more (`proxy_repair/undo.py`). "Rolled back" is
  reported only when all of it is as before; otherwise both journals stay, and
  the next run completes the undo under the operation lock, without
  overwriting what somebody else changed since.
- **Docker host agent.** On a Docker host administered as root, the same
  service runs as root (`docker_agent.py`, started by `update-agent.py
  --docker-home`) for one registered Compose service. It always guards the
  registration (persistence, below). Its other capabilities
  (`agent/capabilities.json`: online update, and an expiring single-use
  console repair grant) are granted and withdrawn separately in the terminal;
  a terminal repair neither needs nor uses that grant. The
  container's only writable host path is its request folder (`queue/`,
  mounted over the settings directory's `online-update/`); the agent opens it
  once from its root-owned parent and reads entries through `O_PATH`
  descriptors that follow no links. Updates recreate only that service with
  `--pull never`; repairs reuse the root helper, write the proxy trust to
  `host/proxy-trust.env` (root-owned, mounted read-only), restart the
  container and prove the HTTPS route end to end.

## Persistence

CAPTCHA Plus stays registered by default, so the host's own updates,
rebuilds, container recreation and restarts never leave sign-in protected by
the password alone; when the registration cannot be kept, the host does not
serve sign-in at all.

| | Registration | Kept by | Fails closed when |
|:---|:---|:---|:---|
| Source | the host's `config.js` (untracked by upstream git) | `git pull`, `npm ci`, rebuilds; the systemd drop-in `50-captcha-plus.conf` restores a missing `config.js` before every start (`manage-host.js ensure`) | the host would not call the extension at sign-in or `config.js` was replaced (no start); CAPTCHA Plus does not answer after the start (`manage-host.js verify` fails the start) |
| Docker | four bind mounts in the deployment's own Compose file, between marker comments (`scripts/manager/compose_registration.py`) | every recreation from that file (panel rebuild and image update, `docker compose up`), restarts; on root hosts the agent's guard restores the lines and recreates a container that lacks the mounts | the image would not call the extension (no start); on root hosts the guard stops a container in which CAPTCHA Plus does not answer |
| `docker run` container | the same mounts, added by recreating the container from its own `docker inspect` definition (`scripts/manager/standalone.py`); a root-only record next to them stands in for the Compose file | restarts, reboots; on hosts administered as root the agent's guard adds the mounts to a container that was run again by hand, keeping its new definition | the same as for Compose |

Both generated `config.js` files run `host-guard.js` first: it checks, in the
host's own files, the code paths through which the host loads the login
extension and calls it before the password and at verification
(`host-compat.js` lists the files; `test/host-compat.test.js` runs the check
against every pinned host), and throws before anything is loaded when one is
missing. The host treats a throwing `config.js` as a startup failure. The
Docker `config.js` also loads `host-state.js`, which reads the host state
folder (deployment facts and proxy trust; values set in the Compose file
win). Compose edits are textual insertions verified with `docker compose
config` (the service must be identical apart from exactly these mounts), the
original file is backed up, and uninstall restores it when it is unchanged.
- **Protocol.** `PROTOCOL` in both helper files versions the interface.
  Compatible changes keep it; security fixes and interface changes increment
  it and require one terminal re-authorization per host. Digests of every
  released helper are recorded in `RELEASED_HELPERS` and checked by
  `tools/check-release.py`.
- **Existing broad sudo.** When the deployment user can already run every
  command as root without a password, the installer states in the plan that
  the narrow grants add no isolation; it never changes the user's sudoers
  rules (docs/install.md, Privileges of the deployment user).

## Compatibility

| Area | Tested |
|:---|:---|
| Electerm Web host | 6.3.6 (`0ea3040`, oldest supported), `f9bca38` (native Settings menu, upstream PR #43), 6.6.6 (`5785b2c`) and 6.8.9 (`006a58b`); official Docker images 6.3.6 and 6.8.6 ([versions and digests](compatibility.md#tested-electerm-web-versions)) |
| Runtime | Node.js 24; Java 21 for the embedded Tianai service |
| Architectures | amd64 and arm64 (GitHub-hosted runners) |
| Privilege and proxy | Debian 12 with sudo.ws; Ubuntu 26.04 with sudo-rs 0.2.13; BT/aaPanel directory layout with Nginx 1.26, on Debian 12 (sudo.ws) and on Ubuntu 26.04 (sudo-rs) |
| Not tested by CI | The BT/aaPanel application itself ([run by hand](compatibility.md#deployments-and-the-reverse-proxy) for v0.15.1), real commercial CAPTCHA accounts, production hosts |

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
disposable containers. One of them, `login-limiter`, records how the official
host's own login backoff behaves behind Nginx and checks that after the proxy
repair each visitor waits for his own failures only; `workers` runs two
processes of one site, and `mixed-deployments` a source and a Docker deployment
on one machine, which must not affect each other. `test/limits.test.js` covers the engine (tests D44–D52,
including 1000 simultaneous identities). See [AGENTS.md](../AGENTS.md) for the release
gate.
