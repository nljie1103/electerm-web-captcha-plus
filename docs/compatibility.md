# What is supported: deployments, host versions and Tianai

[中文](compatibility.zh-CN.md)

Two questions have different answers:

| | Supported locations |
|:---|:---|
| **Installing CAPTCHA Plus** (the extension, its console, MFA, access controls and the remote CAPTCHA providers) | Any directory, including directories managed by BaoTa (BT Panel). The installer never refuses a location. |
| **The built-in Tianai provider** (a Java process started by the extension) | Only outside the directory trees BaoTa resets permissions on. Inside them Tianai is not supported and stays disabled, even while its Java runtime still has correct permissions. |

**Recommended:** deploy Electerm Web (its Compose project or source directory) outside BaoTa's
protected trees, for example under `/www/docker/<project>`, `/opt/<project>` or
`/srv/<project>`. Do not use `/www/server/panel/data/compose/<project>`, the default location of
BaoTa's own Docker Compose projects.

## Why

BaoTa resets the owner and mode of some directory trees on its own schedule. Its
`class/jobs.py` routine `files_set_mode()` runs `chown -R root:root` and `chmod -R 600` over each
of them, typically right after the panel restarts and at most once a day. A Java runtime inside
such a tree loses its execute bit at the next run, and Tianai stops working without warning. CAPTCHA
Plus does not fight this: it does not repair permissions on a schedule and does not change
BaoTa's behaviour. It treats these trees as an environment where Tianai is not supported.

Everything else in CAPTCHA Plus keeps working in these trees: its files are only read, and none of
them needs an execute bit.

## How a location is assessed

The decision is made from the deployment directory's **real path**, after resolving symbolic
links, compared by path components (so `/www/server/panel2` is not inside `/www/server/panel`):

- BaoTa is considered present when `/www/server/panel/class/jobs.py` exists. The panel closes
  that directory to ordinary users; being refused there also means that it is present.
- The protected trees are the list shipped in `runtime/protected-paths.json`
  (`/www/server/panel`, `/www/backup`, `/www/enterprise_backup`, `/www/panel-static`,
  `/www/server/total`, `/www/server/speed/total`, `/www/server/cron`, `/www/server/stop`,
  `/www/server/redis`, `/www/server/phpmyadmin`, `/www/server/coll`, the recycle bins and
  BaoTa's session folders), plus every recursive whole-tree entry of the installed `jobs.py`,
  which is only read.
- A deployment stored inside a protected tree is protected even if it is reached through a link
  from elsewhere. A link inside a protected tree that points outside it is not (`chmod -R` does not
  follow links).
- A protected root that is itself a link (for example `/www` on another disk) protects its
  target too.

Docker deployments: the container cannot see the host's paths, so the installer and the host agent
write `host/environment.json` for one container. The container trusts that record only when it was
written for its own container id. A record written for another container (a copy of the
deployment, an older container) counts as unknown until the host agent of this deployment
refreshes it. Source deployments assess their own directory.

## Tianai states

The console (CAPTCHA page → Tianai runtime, and Deployment → Deployment location) shows one of:

| State | Meaning | What to do |
|:---|:---|:---|
| `supported` | The location is supported and the runtime passed its checks | Nothing |
| `protected_environment` | The deployment is inside a BaoTa-protected tree | No repair is needed. Use a remote provider, or deploy outside the tree (below) |
| `pending` | A new container that the host has not recorded yet; Tianai is off meanwhile | Nothing; it takes about a second, 30 at most |
| `unknown` | The location could not be verified (for example no host record for this container) | Check that the host agent runs |
| `restricted` | Tianai is not selected for login | Select it on the CAPTCHA page |
| `runtime_missing` | The bundled Java runtime is not installed | Menu: Component Management → Tianai CAPTCHA Runtime → Install or Repair |
| `permission_denied` | The bundled Java or a directory on its path cannot be executed or entered, or belongs to another user; the console says which | Menu: Component Management → Tianai CAPTCHA Runtime → Install or Repair; it replaces the runtime from its verified archive |
| `integrity_failed` | The bundled runtime or the Tianai JAR differs from what was installed | The runtime: Install or Repair in the menu. The JAR is a file of the extension: `electerm-captcha repair` |
| `unavailable` | Java does not run here (architecture, libraries, version, start failure) | See the reason shown and the [Tianai runtime](install.md#the-built-in-tianai-runtime) |

The location is checked again about once a minute (sooner while it is unknown); on Docker the host agent refreshes its record on the same schedule, so a change shows within about two minutes. When a
deployment is moved outside the protected trees, Tianai becomes eligible again after that check
and the runtime's permission, integrity and health checks pass; no reinstall is needed for the
decision itself. Nothing changes file modes at runtime.

While Tianai is not available, the other selected CAPTCHA providers keep working. A login that
requires Tianai is refused (fail closed) unless you turned on the per-slot fallback character
CAPTCHA (CAPTCHA page → Availability and fallback); CAPTCHA Plus never weakens a login on its own.

## Installing in a protected tree

Installations and upgrades succeed; the Tianai runtime and its self-test are skipped. The component
screen says that this directory does not support Tianai, and "all available components" leaves it
out. A choice recorded by an earlier release is kept, and the first upgrade after the deployment was
moved to a supported place installs Tianai from it; until then it means neither installed nor
damaged. A command that asks for Tianai alone (`install-tianai`, or `--tianai` for the release that
is installed already) gives the reason and ends with status 1, without a backup, a download or a
restart. A failed Tianai setup or self-test in a supported location is reported as a warning and does
not fail the installation either.

## Moving a Docker deployment out of a protected tree

Docker keeps one container per Compose project and service, and the host agent of the old
location manages it from the old Compose file. Move in this order (the old directory stays
untouched until you remove it):

1. Back up the old project directory, including its `.captcha-plus-<service>/` folder.
2. Copy the project to the new location and update the CAPTCHA Plus mounts in the new Compose
   file, or start from a fresh copy of your Compose file without the CAPTCHA Plus lines.
3. Stop and disable the old host agent: `systemctl disable --now captcha-plus-agent-<id>.service`
   (`systemctl list-units 'captcha-plus-agent-*'` lists them). Keep its unit file until the move
   is done.
4. Create the container from the new file without starting it:
   `docker compose -f NEW/docker-compose.yml up --no-start --force-recreate <service>`.
5. Run the installer against the new file:
   `install.sh docker upgrade --compose-file NEW/docker-compose.yml` (or `install` for a fresh
   copy). It installs a verified Java runtime if the copied one lost its permissions.
6. Check the console's Deployment page: the canonical path, the Compose file and every mount should
   name the new location, and Tianai should report `supported`.
7. Uninstall CAPTCHA Plus from the old location once you no longer need it.

If you skip step 3, the installer refuses to add a second host agent for the same Compose project
and service and names the old one. A host agent never recreates a container that was created from
another Compose file: it reports the conflict in its journal and on the console instead.

## Troubleshooting

| Symptom | Cause and fix |
|:---|:---|
| Tianai shows "Not supported in this deployment directory; skipped" | The deployment's real path is inside a protected tree. That is no fault, and no repair changes it: use another provider or move the deployment (above). |
| Tianai worked, then stopped after a panel restart | Typical of BaoTa's permission reset on an older release. This release keeps Tianai disabled in such trees; move the deployment out. |
| Tianai shows "Environment not verified" on Docker | The host has not recorded this container within 30 seconds of its start (before that the console says "Location being checked"). The host agent of this deployment is probably not running. Check `systemctl status 'captcha-plus-agent-*'`. |
| The console reports another Compose file or host agent | Two deployments manage the same Compose project and service. Remove the one that is no longer used (`install.sh docker uninstall --compose-file OLD`) or disable its agent. |
| The installer says the container was created from another Compose file | Follow steps 3 to 5 above. |
| Tianai shows "Integrity check failed" or "Permission denied", also because the runtime belongs to another user | Menu: Component Management → Tianai CAPTCHA Runtime → Install or Repair. It replaces the bundled runtime from its pinned, checksummed archive; it does not change owners or permissions in place and does not restart the service. On read-only storage, make the storage writable or move the deployment first. |
| Tianai shows "Java runtime missing" after a move | The runtime was skipped in the protected location. Use Install or Repair in the menu at the new location. |
| You want to use a system Java instead of the bundled one | Set `TIANAI_ALLOW_SYSTEM_JAVA=1` in the host's environment. Its origin and integrity are then your responsibility. |

## Tested Electerm Web versions

| Version | Source | Used for |
|:---|:---|:---|
| 6.8.9 | Source [`006a58b`](https://github.com/electerm/electerm-web/commit/006a58b662011c45e80cf17dfdd17be6cf27d534) | The newest source tested: unit, browser, source installation and reverse proxy integration tests |
| 6.8.6 | Official image `zxdong262/electerm-web:6.8.6` | The newest official image tested: Compose, root host agent and `docker run` integration tests; the tag a new deployment gets |
| 6.6.6 | Source `5785b2c` | Unit tests |
| `f9bca38` | Source (upstream PR #43, native Settings menu) | Unit tests and the other integration tests |
| 6.3.6 | Source `0ea3040`, official image `6.3.6` | The oldest supported: unit tests, Compose installation and upgrade |

The tests pin the 6.8.6 image by digest: index `sha256:60c3ec0436accf0c7fb8997761f9df63396e8843c81a6540864bc82866ac45fd`, AMD64 `sha256:376d0c93be9a5ba61a44ae3f9dea48a865b58f487169200646295ab6f30a203c`, ARM64 `sha256:c80b8bee1b06a1d417ed036cac8a2f6489f0958444068fd22abf745a5b622758`. These come from the official image as pulled on 2026-12-24; the version was checked inside the container.

Between 6.6.6 and 6.8.9 upstream did not change its login sessions (`browser-auth.js`) or its extension interface (`extensions.js`). It split its frontend by manifest, added downloads to the login page and changed session features, none of which affects this extension. The installer and online updates **never** upgrade Electerm Web itself: an existing deployment keeps its own image or source.

## Deployments and the reverse proxy

| | Source (systemd) | Docker Compose | Container from `docker run` |
|:---|:---|:---|:---|
| Ordinary Linux | Supported | Supported | Supported |
| BaoTa | Supported | Supported | Supported |
| aaPanel | Supported | Supported | Supported |
| Reverse proxy IP repair (console and terminal) | Supported | Supported (administered as root) | Supported (administered as root) |

These are tested in disposable environments with real systemd, sudo, Nginx and Docker, on AMD64 and ARM64. For the reverse proxy repair, a real browser goes through the same flow in all four combinations of source or Docker with distribution Nginx or the BaoTa/aaPanel layout: Repair now in the console, then a CAPTCHA, sign-in, a terminal over its WebSocket, the visitor's own address and sign-out, on two domains beside a second deployment. In these automated tests BaoTa and aaPanel are represented by their directory layout and modes, site formats, Nginx build and init script; the panel application itself is not run. For v0.15.1, and again while v0.16.0 was developed, the source and the Docker flow were also run once on a **genuine aaPanel 8.0.9** installation in a disposable container (Debian 12, AMD64, Nginx 1.26.3 from the panel, one site with the panel's reverse proxy and the others as its Proxy Projects). The Chinese BaoTa edition itself was not run, and no physical ARM64 device was used. Requirements and limits are in [Reverse proxy IP repair](install.md#reverse-proxy-ip-repair).
