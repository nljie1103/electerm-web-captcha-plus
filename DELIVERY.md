# Delivery report: v0.11.0

This report is for the maintainer. User documentation: [docs/compatibility.md](docs/compatibility.md) and [docs/install.md](docs/install.md). Release notes: [.github/releases/v0.11.0.md](.github/releases/v0.11.0.md).

v0.11.0 replaces an earlier, unpublished v0.11.0 candidate (independent storage outside the deployment directory, automatic migration, recurring permission repair). That candidate was never pushed to main, tagged or published, and none of its storage, migration or permission-repair code is in this release.

## 1. Root cause of the outage

**Confirmed (reproduced on a disposable host, never on production):**

1. **BaoTa resets permissions in its own trees.** `files_set_mode()` in BaoTa's `class/jobs.py` applies fixed modes to a list of panel paths (for example `/www/server/panel/data` with mode 600, recursively) and runs `chmod -R go-w /www/server/panel`, gated to about once a day. BaoTa keeps its Compose projects under `/www/server/panel/data/compose/`, so a deployment there, including `.captcha-plus-<service>/extension/.runtime/jre`, loses its execute and traversal bits. Java then fails with `EACCES`, and Tianai stops.
2. **A second host agent pulled a moved deployment back.** After Electerm Web was recreated from a new Compose file, the host agent of the previous deployment (same project name) saw its service's container created from another file and recreated it from its own, older file about 5 seconds later (SIGTERM, then SIGKILL after 10 seconds, exit code 137). The guard only reacts to a running container, which is why the fight repeated.
3. **The installer's refusal gave no way forward.** "Container uses other Compose files" did not say which files or how to fix it. The order that works was found during the rehearsal: disable the old agent, `docker compose -f NEW up --no-start --force-recreate`, upgrade, start.
4. **The Docker stage copied the previous runtime and added bits.** Copying the old `.runtime` and adding `go+rx` turned BaoTa's `600` into `655` instead of the intended modes.

**Suspected, not proven:** the first, unrecorded outage had the same cause. A truly fresh v0.9.1 install race (finding 5) was not reproduced; CI exercises a fresh install in every Docker scenario.

## 2. Architecture review

- **Directory layout (unchanged by decision):** everything stays inside `<Electerm Web deployment dir>/.captcha-plus-<service>/` (`extension/`, `host/`, `queue/`, `agent/`). Nothing is written to `/var/lib`, `/opt`, `/usr/local` or any other external location on the host; container mount targets are unchanged.
- **The weakness was not the layout but the assumptions:** nothing knew whether the deployment was in a tree a panel rewrites, nothing verified the Java runtime before starting it, a system Java could be picked up silently, and the guard trusted any container of "its" project and service.
- **What v0.11.0 adds instead of moving files:**
  - An environment assessment (`scripts/manager/environment.py`, `runtime/environment.js`): canonical path, BaoTa marker, protected roots from `jobs.py` or the built-in list in `runtime/protected-paths.json`, whole-component comparison.
  - A Tianai support gate (`runtime/managed-tianai.js`): `supported` / `protected_environment` / `restricted` / `unavailable` / `permission_denied` / `runtime_missing` / `integrity_failed` / `unknown`. Protected or unknown blocks the start; the assessment is cached for 60 seconds (5 seconds while unknown) and the host agent refreshes its record every 60 seconds, so a deployment whose location stops being protected becomes eligible within about two minutes, without a reinstall.
  - A runtime manifest (`runtime/java.js`, `scripts/install-runtime.js`): per-file size, SHA-256 and execute bit; verified before each start with a stamp cache; bundled-only Java unless `TIANAI_ALLOW_SYSTEM_JAVA=1`.
  - One authoritative Compose file (`scripts/manager/docker_host.py`, `scripts/docker_agent.py`, `scripts/provision_updater.py`, `scripts/manager/docker_install.py`): ownership by Compose labels and real paths, post-creation verification of labels and bind mounts, `host/environment.json` bound to the container id, conflicting-agent detection.
  - Console visibility (`settings/console/sections/deployment.jsx`, `availability.jsx`).

## 3. Implemented in v0.11.0

| Requirement | Where |
|:---|:---|
| Clean install only, normal updates, no migration or recovery framework | No migration code; upgrades use the existing stage and swap |
| No recurring permission repair; explicit modes | `deploy.py` (explicit 0755/0644, symlinks skipped); nothing changes modes at runtime |
| BaoTa detection by canonical path with component boundaries | `environment.py`, `environment.js` |
| Never block installation in a BaoTa directory | `preflight.py` notes the restriction; `deploy.py` skips only the Tianai step |
| Tianai disabled inside protected trees even with correct permissions | `managed-tianai.js` gate, `index.js`, `health.js` RESTRICTED |
| Eligible outside after a fresh check, no reinstall | Periodic reassessment (about two minutes at most); docker-host integration step |
| Unknown never safe | `assess()` returns unknown for unresolvable paths; the gate blocks unknown |
| Provider isolation, no silent downgrade | Restricted is not a failure; failover only when enabled; fail closed otherwise |
| Permission manifest, integrity | `.runtime/jre.manifest.json`, `createRuntimeVerifier()` |
| No silent system Java | `TIANAI_ALLOW_SYSTEM_JAVA=1` opt-in |
| Idempotent installer | `install-runtime.js` keeps a verified runtime; `tools/ci/runtime-setup.sh` |
| On-demand start and idle shutdown preserved | `test/managed-tianai.test.js`, `npm run test:runtime` |
| One authoritative Compose file, verified mounts and labels | `verify_created()`; guard ownership check |
| Never fall back to a stale Compose file | The guard never recreates a container created from another file |
| Multiple projects or agents detected; fail safely when ambiguous | `conflicting_agents()` refusal; foreign container stopped, not recreated |
| Management UI fields | Deployment and Availability sections |
| Documentation | README, install guide, providers, compatibility and troubleshooting, roadmap |
| Tests | `test/environment.test.js`, `test/test_environment.py`, `test/test_provision_installer.py`, `tools/ci/runtime-setup.sh` (amd64 and arm64 in CI), docker-host integration |

## 4. Recommended only (not implemented)

- Move existing deployments out of BaoTa's protected trees (the steps are in docs/compatibility.md). CAPTCHA Plus never moves a deployment by itself.
- Uninstall the host agent of any deployment that is no longer used.
- Publish Electerm only on loopback behind a reverse proxy with its own authentication (unchanged advice).
- Unified rate limiting is committed for v0.12.0 (docs/roadmap.md); the per-IP and global login-failure protections stay as they are.

## 5. Changed files

Runtime and console: `runtime/environment.js` (new), `runtime/protected-paths.json` (new), `runtime/java.js`, `runtime/managed-tianai.js`, `captcha/health.js`, `index.js`, `settings/routes/context.js`, `settings/console/sections/deployment.jsx`, `settings/console/sections/availability.jsx`, `settings/repair-command.js`.

Installer and host agent: `scripts/manager/environment.py` (new), `scripts/manager/deploy.py`, `scripts/manager/preflight.py`, `scripts/manager/docker_host.py`, `scripts/manager/docker_install.py`, `scripts/docker_agent.py`, `scripts/docker_cli.py`, `scripts/provision_updater.py`, `scripts/install-runtime.js`, `scripts/check-runtime.js`, `scripts/check-tianai.js` (new).

Multi-domain repair: `scripts/proxy-root.py`, `scripts/proxy_repair/` (`docker_job.py`, `nginx_route.py`, `repair_plan.py`, `root_helper.py`, `sudo_rule.py`, `terminal_setup.py`, `web_job.py`).

Tests and CI: `test/environment.test.js` (new), `test/test_environment.py` (new), `test/java-diagnosis.test.js` (new), `test/test_docker_multidomain.py` (new), `test/managed-tianai.test.js`, `test/runtime-lifecycle.js`, `test/host-deployment.test.js`, `test/test_provision_installer.py`, `test/test_proxy_helper.py`, `test/test_repair_authorization.py`, `tools/ci/runtime-setup.sh` (new), `tools/ci/integration/docker-host.sh`, `.github/workflows/ci.yml`.

Documentation and version: `docs/compatibility.md` and `.zh-CN` (new), `docs/roadmap.md` and `.zh-CN` (new), `docs/install*.md`, `docs/architecture*.md`, `docs/providers*.md`, `services/tianai/README.md`, `README.md`, `README_en.md`, `bootstrap.sh`, `package.json`, `package-lock.json`, `.github/releases/v0.11.0.md`, `DELIVERY.md`.

## 6. Limitations

- Only BaoTa's own trees are detected. Other panels or tools that rewrite permissions are not; the runtime check still reports what they break (`permission_denied`, `integrity_failed`) and keeps Tianai off.
- The protected-root list follows the `jobs.py` format seen today; a future BaoTa that stores the list elsewhere falls back to the built-in list.
- A container created from another Compose file without CAPTCHA Plus stays stopped until an administrator recreates it from the registered file. This is deliberate: refusing sign-in is safer than guessing which file is right.
- Docker deployments administered without root have no host agent: their `environment.json` is written only by the installer and is bound to the container it created, so after a recreation outside the installer Tianai's environment is `unknown` (blocked) until the next install or upgrade.
- The arm64 Java download and manifest are verified in CI on GitHub's arm64 runner only, not on a local arm64 host.
- The bilingual UI strings and the Chinese documentation mirrors are product localization; all other deliverables are in English.
