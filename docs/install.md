# Installation manager

For a built Electerm Web with the official login extension API. Linux/macOS with Bash, Python 3, Git and tar are required. Source mode requires Node.js 24+ and npm; Docker mode uses Node inside the official image and requires Docker Engine, a compatible Compose v2+ CLI and Docker permissions. The installer does not install OS packages or elevate the build process. Managing systemd services may request sudo authorization.

```bash
git clone --branch v0.16.3 --depth 1 https://github.com/nljie1103/electerm-web-captcha-plus.git
cd electerm-web-captcha-plus
```

Without `--version`, the installer uses its repository's committed HEAD, not uncommitted changes. For upgrades, select an exact release tag.

## One plan, one confirmation

Every install, upgrade, uninstall and repair command runs the same way:

1. **Inspect (read-only).** The installer finds the deployment, the extension version, the systemd service, the Tianai runtime, the online update worker and its permission, the repair helper and its rule, and the Nginx site (standard or BT/aaPanel). Reading root-owned state may ask for your sudo password; that is authentication for inspection, not consent to change anything.
2. **Show one plan.** One list names the target and its versions, what is kept, what existing permissions are reused, what is installed or upgraded, any new permission and its limits, any migration, which services restart, and how backup, verification and rollback work. Capabilities that are not available on this host are listed with the reason.
3. **Confirm once.** `Apply everything above? … (y/N)`: only `y` (or `yes`) applies the plan. Any other answer, closed input or no terminal changes nothing. A removal asks for the word `UNINSTALL` or `PURGE` instead. A plan that changes nothing is shown without a question; `status` never asks.
4. **Apply, verify, report.** Each step checks that the host still matches the plan it was confirmed for; if anything changed (a different site, helper or service), the run stops before changing more and asks you to run it again. The run ends by looking at the deployment again and reporting one result: success, partial success (for example the core extension is installed but the Nginx permission failed, with the reason) or failure (the stage, the reason, whether the rollback was verified, the version and the service state found). An installation also reports the sign-in and console addresses, each permission, the management command and the log. Ctrl+C rolls back before it reports, too.

| Command | Confirmations |
| --- | --- |
| New source or Docker installation, new Docker deployment, terminal upgrade and rollback (including the chosen permissions, a helper upgrade, a terminal-repair migration) | 1 |
| Granting or withdrawing one permission, repair, restart, restore, cleaning | 1 |
| Uninstall | 1 (type `UNINSTALL` or `PURGE`) |
| `status`, `verify-proxy`, `backup` | 0 |
| Online update from the console | none in the terminal |

Permissions are never granted silently: a new permission appears under *New permissions* in the plan, and existing ones under *Existing permissions reused*. A new stop/start permission is installed just before the installation's own restart, which then proves it, so the host restarts once. If the installation fails, that new permission is removed again.

### What the terminal shows, and the log

While it works, the installer prints one line for each stage (`==> …`) and how long it took. A stage that lasts says so after 10, 30 and 60 seconds and then every minute. What npm, Docker and the build tools print goes to the operation log only; when one of them fails, its last lines are shown with the reason.

- `--verbose` shows the full output on the terminal as well.
- The log is `~/.local/state/electerm-captcha-plus/logs/<time>-<process>-<action>.log`, mode 0600, with passwords, tokens and keys removed. The result names it. `electerm-captcha logs installer` shows the latest one.

### Options for components and permissions

| Option | Does only this |
| --- | --- |
| `--tianai` | installs the Tianai runtime |
| `--online-update` | lets the console update CAPTCHA Plus |
| `--web-repair` | lets the console repair Nginx with one click; Nginx itself is not changed |

None of them includes another. Since v0.14.2 `--online-update` no longer grants the web repair as well; `--no-web-repair` is still accepted and has no effect. **An upgrade without these options keeps installed components and permissions as they are**: nothing that was not installed is added, nothing that was revoked comes back, and an expired or used repair permission is not renewed.

`--yes` accepts the displayed plan without the question, for administrators scripting the installer; it never applies to online updates, which run without a terminal and change nothing that needs consent.

## One-command setup

Back up existing host data and keys first. Review and trust [bootstrap.sh](../bootstrap.sh). Run in an interactive terminal with curl, Git, Python 3, Bash and tar:

```bash
curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.3/bootstrap.sh | bash
```

This opens the management menu. It first detects deployments read-only (one is selected directly; with several you choose; with none you enter a path or create a new Docker deployment), then shows the system, the deployment, versions, the state of the service, the extension and the Tianai runtime, both permissions, the real client address and the domains. Opening the menu asks GitHub nothing, wakes no sleeping runtime, restarts nothing and changes nothing.

| Menu | What it does |
| --- | --- |
| 1 Install / Upgrade | "Install CAPTCHA Plus" while it is not installed: [choose components](#choosing-components), then install. "Upgrade CAPTCHA Plus" afterwards: straight to the newest stable release, without asking about components |
| 2 Component Management | the Tianai runtime (install or repair, uninstall), online update (enable or repair, disable and revoke) and [Nginx reverse proxy management](#reverse-proxy-ip-repair) (detect and verify, authorize the repair in the web console, repair now from the terminal, revoke the console's permission, restore the original configuration) |
| 3 Service Maintenance and Diagnostics | comprehensive health and security check, restart, rate limits and resource protection, six kinds of logs |
| 4 Backup and Recovery | create, view and restore local backups, roll back to an official release, retention, cleaning; see [Backup and recovery](#backup-and-recovery) |
| 5 Uninstallation | standard (keeps the extension data) or complete (removes it); see [Uninstallation](#uninstallation) |
| 6 Language Settings | Simplified Chinese, English |

The menu first settles which deployment it manages. The only one is taken as it is; several are one numbered list, shown once. Each entry starts with the domains, the deployment method, the backend address (the real address and port on this host), the service state and the extension state, followed by the path, the container or systemd unit and the version. Everything in that session then concerns the chosen deployment, which the first line of every submenu and every plan name; opening the menu again asks again. Two services of one Compose file are two deployments, deployments that share a domain, a name or a container port are never merged, and a file reached through a link is one.

Two deployments may use one port on different addresses of the host, for example 127.0.0.1 and 127.0.0.2. A listener, a domain and an answer count for a deployment only at its own address, and only while nothing shows that another program listens there. What stands behind the address says how much was seen:

| Shown | Meaning |
| --- | --- |
| nothing | seen on this host: Docker's published port, or the service's own process listens there |
| configured; the service is not running | from the deployment's configuration |
| configured; nothing listens there now | the service is said to run, but its listener is missing |
| recognized by its configured address; the process cannot be looked at | something listens there; this user may not see whose process it is |
| configured; more than one listener could be its | none is taken for it |
| configured, but another program listens there | the address is not this deployment's at the moment, so no domain in Nginx is shown as its own |

Domains are read from the Nginx configuration this user can read. Where it cannot be read, the recorded ones are shown and marked as such.

`0` goes back in every submenu and exits the main menu. The menu shows one language at a time (chosen on first use and saved; `--lang zh` or `--lang en`), uses colors unless `NO_COLOR` is set or `--no-color` is given, keeps a redacted log of every operation under `~/.local/state/electerm-captcha-plus/logs/`, shows the commands it runs with `--verbose` and full error details with `--debug`, and runs one operation at a time. Security policy (MFA, IP lists, rate limits) is changed in the web security console; sign-in CAPTCHAs can also be [switched on, off and back from the command line](#sign-in-captchas-from-the-command-line), which is not in the menu.

### Choosing components

A first installation, a new Docker deployment included, takes one answer and goes straight on to its checks and the complete plan:

| Input | Installs |
| --- | --- |
| Enter, `4` or `123` | everything (recommended) |
| `1` | core extension + Tianai runtime |
| `2` | core extension + online update permission |
| `3` | core extension + Nginx repair permission |
| `12`, `13`, `23` | core extension + those two components |
| `5` | core extension only |
| `0` | back, nothing is installed |

Installing Tianai does not make it a required sign-in CAPTCHA, and authorizing the Nginx repair does not change Nginx. Without a suitable HTTPS site the plan says why and everything else is still installed. Permissions chosen here are granted with that one confirmation; nothing has to be authorized again afterwards.

Explicit arguments run the same single-plan flow. Without a terminal, add `--yes` to accept the plan, after backup:

```bash
curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.3/bootstrap.sh | bash -s -- docker install --compose-file /opt/electerm/docker-compose.yml --yes
```

## Release signatures

Every release tag since v0.10.0 is signed with the owner's release key, an Ed25519 key with the fingerprint

```text
SHA256:6jRcxpZygFvxY/Raeorho+A5wPsfxfF27AIWMqtmJ0o
```

The same key is listed as a signing key of the GitHub account [nljie1103](https://api.github.com/users/nljie1103/ssh_signing_keys). Since v0.14.0 nothing from a downloaded release is run or installed before its signature is verified. The signed tag names the version and the commit, and the commit names every file, so changed files, a moved tag, one version offered under another's name and a missing or foreign signature are all refused.

| What runs | Where the trusted key comes from |
| --- | --- |
| `bootstrap.sh` (first installation, one-command upgrades) | the key and the checksum of the verifier inside `bootstrap.sh` itself |
| Online update, the `electerm-captcha` command | the key inside the release that is already installed, never the one in the download |

A refusal changes nothing: the installed version keeps running, the terminal names the reason, and the console shows that the release signature could not be verified. Do not work around it; check the [release page](https://github.com/nljie1103/electerm-web-captcha-plus/releases) and report it as described in [SECURITY.md](../SECURITY.md).

What this does and does not cover:

- **The first installation trusts `bootstrap.sh`.** It arrives over HTTPS from GitHub. To check it independently, compare the fingerprint in the script with the one above and with the key GitHub lists for the account, from a device you trust.
- **The update from v0.13.0 or earlier to a later release is not verified by the old version**, which has no verification. Updating with the one-command installer of the new release verifies it; an online update started by v0.13.0 does not. Every update after that is verified by the installed release.
- **Rollback targets**: the menu offers official releases from v0.14.0 on whose signature is valid, because earlier ones do not verify the signature of later updates themselves. Releases before v0.10.0 are not signed and are refused by the command and the online update, too. Local backups follow [their own rules](#backup-and-recovery) and are not affected.
- A manual `git clone` verifies nothing. Check the tag before running `install.sh`:

```bash
printf 'nljie1103 namespaces="git" ssh-ed25519 %s\n' AAAAC3NzaC1lZDI1NTE5AAAAIKaMTru/13DQskVAnExoZ6Uw7By3E/iB/4H89y1O6Jk4 > /tmp/captcha-plus-signers
git -c gpg.ssh.allowedSignersFile=/tmp/captcha-plus-signers tag -v v0.16.3
```

This needs Git 2.34 and OpenSSH 8.2 or newer; the installer's own check needs only Python 3.

**Key rotation.** A new key is announced by a release signed with the current one; every copy that installs that release trusts the new key for later versions. A copy that skipped it refuses the later releases until it installs that release first. If the key were ever compromised, the repository would publish a security advisory with the new fingerprint, and installations would have to be updated once with the new `bootstrap.sh`.

## Existing source host

Back up the complete persistent data directory, especially settings.sqlite and settings.key. Configure ENABLE_AUTH=1, a strong SERVER_PASS and the correct public origin: one HTTPS login domain, set as PUBLIC_ORIGIN, is recommended (see [Login hostnames and several domains](providers.md#login-hostnames-and-several-domains)). The installer detects common adjacent host directories and /opt/electerm-web or /app/electerm-web; ambiguous detection requires --host.

Stop your host, then:

```bash
./install.sh source install --host /opt/electerm-web --stopped
```

The installer matches systemd WorkingDirectory and ExecStart against the selected host. A unique match is used automatically; unknown wrappers or multiple matches require --systemd (or --stopped). After the unprivileged build, the service is stopped and started once; sudo may ask for your password if no passwordless stop/start permission exists. Alternatively, specify the actual unit name instead of --stopped:

```bash
./install.sh source install --host /opt/electerm-web --systemd electerm-web.service
```

The default installation directory is electerm-web-captcha-plus-installed beside the host. Override it with --extension-dir. Existing custom config.js is preserved; manually registered installations should retain the manual upgrade workflow or unregister the old extension safely before migrating. With --stopped, the administrator is responsible for stopping and restarting the host. For authentication injected externally, --auth-configured acknowledges the existing configuration. Run as the actual host service user or ensure it can read the extension and registration. Add --tianai to prepare optional Java.

```bash
./install.sh source status --host /opt/electerm-web
./install.sh source upgrade --host /opt/electerm-web --stopped --version v0.16.3
./install.sh source uninstall --host /opt/electerm-web --stopped
```

Upgrades build a staged candidate first and keep the previous code with the security settings of that moment as an [automatic backup](#backup-and-recovery). The standard uninstall unregisters the extension and withdraws its permissions without deleting code, security data or SSH data; see [Uninstallation](#uninstallation).

### Persistence (source)

CAPTCHA Plus stays registered by default; nothing has to be repeated after an upstream update or a restart:

- The host loads CAPTCHA Plus from its `config.js`, which upstream git does not track: `git pull`, `npm ci` and rebuilds keep it. The extension itself lives outside the host directory.
- With `--systemd`, the installer adds a root-owned drop-in, `/etc/systemd/system/<unit>.d/50-captcha-plus.conf`, so **every start** of the service runs `manage-host.js ensure` first (it restores a missing `config.js`, for example after a fresh clone into the same directory, and refuses to start a host whose `config.js` was replaced or whose sign-in no longer calls the extension) and `manage-host.js verify` afterwards (CAPTCHA Plus must answer on its management route within 45 seconds, otherwise the start fails). Both run as the service user.
- The generated `config.js` also checks the host before loading CAPTCHA Plus: an Electerm Web that would not call it at sign-in does not start at all, rather than accepting the password alone.

So the service runs with CAPTCHA Plus or not at all. Uninstall removes the drop-in before the service starts again. Without a service manager (`--stopped`), the registration in `config.js` still survives updates and rebuilds, but nothing restores it after a fresh clone. Unattended online updates cannot install the drop-in (it needs root): after upgrading from a release before 0.9.0 that way, run the installer once in a terminal. Releases before 0.9.0 cannot replace a guarded installation in place; uninstall first, then install that release.

## Existing official Docker Compose deployment

Supports the standard zxdong262/electerm-web service with /app/electerm-web working directory, a writable persistent /home/electerm/data mount, matching DB_PATH, and enabled host authentication. One HTTPS login domain, set as `PUBLIC_ORIGIN`, is recommended (see [Login hostnames and several domains](providers.md#login-hostnames-and-several-domains)). Back up the volume first.

```bash
./install.sh docker install --compose-file /opt/electerm/docker-compose.yml
```

The installer automatically detects a single eligible service. Specify --service if ambiguous; preserve the existing --project-name if customized. A unique conventional Compose file in the working directory can be detected automatically. Existing image IDs are preserved; a missing image for a new project is pulled.

Dependencies are prepared using the same official image. Only the selected service is recreated, checked over HTTP, and rolled back on a failed switch where possible.

### Persistence (Docker)

CAPTCHA Plus is registered **in the deployment's own Compose file**, so every way the service is recreated keeps it: the panel's rebuild or image update buttons, `docker compose up`, `docker compose pull && docker compose up -d`, and host restarts. The installer adds four long-syntax bind mounts to the service's `volumes:` between two marker comments and changes nothing else (comments and formatting are kept):

```yaml
    volumes:
      - ./data:/home/electerm/data
      # BEGIN Electerm Web CAPTCHA Plus: keeps CAPTCHA Plus loaded when the service is recreated; managed by its installer
      - type: bind
        source: "/opt/electerm/.captcha-plus-electerm-web/extension"
        target: /opt/electerm-captcha-plus
        read_only: true
        …
      # END Electerm Web CAPTCHA Plus
```

The mounts are the extension and the generated `config.js` (read-only), the host state folder `host/` (read-only: how the container is deployed and, after a repair, the proxy trust) and, on hosts administered as root, the console's private request folder. Every edit is first checked with `docker compose config`: the service must come out identical except for exactly these mounts, or nothing is written. The file as it was is kept in `.captcha-plus-<service>/backups/`; uninstall restores it when the file is unchanged since, and otherwise removes only the marked lines. **Keep those lines when you edit the file.** A `volumes` list written in one line (`volumes: [./data:/home/electerm/data]`) is extended where it is. A Compose file the installer cannot edit safely (the whole service in one line, merge keys, `volumes` taken from an alias, tabs, several documents) is refused before anything is asked or changed, with the exact lines to add by hand.

The generated `config.js` checks the image before loading CAPTCHA Plus: an Electerm Web image whose sign-in would not call it does not start, so an upstream image update can stop the service but never runs it with the password alone. On hosts administered as root, the host agent also guards the registration (see below). Releases before 0.9.0 registered CAPTCHA Plus with a separate `compose.override.json`; upgrading moves the registration into the Compose file and retires that file to `backups/`. Releases before 0.9.0 cannot replace this installation in place; uninstall first.

```bash
./install.sh docker status --compose-file /opt/electerm/docker-compose.yml
./install.sh docker upgrade --compose-file /opt/electerm/docker-compose.yml --version v0.16.3
./install.sh docker uninstall --compose-file /opt/electerm/docker-compose.yml
```

Add --tianai if required. Uninstall restores the Compose file and the base service while preserving data. Additional Compose files, custom entrypoints or commands, nonstandard data paths, config.js mounts and multiple replicas require manual integration. Do not adopt a container using a different project's configuration.

## A container started with docker run

When the official image was started directly with `docker run`, without a Compose file, name the container instead of a Compose file:

```bash
./install.sh docker install --container electerm-web
./install.sh docker upgrade --container electerm-web --version v0.16.3
./install.sh docker uninstall --container electerm-web
```

The other Docker commands take `--container` too, and the installation menu lists such containers by itself.

- Docker cannot add a mount to an existing container, so the installer recreates it from its own `docker inspect` definition, adding only the CAPTCHA Plus mounts and one label. Name, image, environment, command, volumes (anonymous ones included), networks and aliases, ports, limits and restart policy stay as they are. The old container is kept until the new one passes its check and comes back after a failure or an interruption.
- With no Compose file to register in, the definition is kept in `/opt/electerm-captcha-plus/<container>/container.json` (root, 0600; it contains the container's environment, so protect it like an .env file). Root is required.
- To change the container later, `docker rm` and `docker run` it as usual: when the root host agent finds the new container without CAPTCHA Plus, it stops it first, then adds the mounts to your new definition and starts it. It never keeps running with the password alone.
- Containers started with `--rm` (Docker deletes them when they stop) and containers of a Compose project (use `--compose-file`) are refused.

## Docker hosts administered as root (BT/aaPanel)

This section applies to every Linux host whose Docker is administered as root; no panel is required.


Most Docker hosts, including BT/aaPanel's Docker Compose (`/www/server/panel/data/compose/<name>/docker-compose.yaml`), are administered as root, and the official image runs as root inside the container. Run the installer as root there; it then sets up the optional host components as a root **host agent**:

```bash
curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.3/bootstrap.sh | bash -s -- docker upgrade --compose-file /www/server/panel/data/compose/<project>/docker-compose.yaml --online-update
```

**Persistence guard.** On these hosts the agent always runs, whatever else is enabled, and keeps CAPTCHA Plus registered: when the CAPTCHA Plus lines are missing from the Compose file (for example the panel saved its own copy) it puts them back (verified as above); when the container runs without the CAPTCHA Plus mounts (for example the panel recreated it from another copy of the file) it recreates it from the registered file; and when CAPTCHA Plus does not answer inside a newly started container, it **stops the container** rather than leave sign-in protected by the host password alone. A container that somebody restarts or stops while it is being asked is not taken for one without an answer; its next start is checked by itself. It never touches a container while an installer runs. `docker status` shows its last action; uninstall stops it before removing the registration.

**What the container gets.** Its private request folder, mounted read-write at `/home/electerm/data/captcha-plus/online-update` from `.captcha-plus-<service>/queue` next to the Compose file, and the read-only mounts described under persistence. It never gets the Docker socket, privileged mode, other host paths or added capabilities. The agent (`captcha-plus-agent-<id>.service`, root, `NoNewPrivileges` and kernel/namespace restrictions) reads that folder through descriptors that follow no links and accepts only small JSON requests that name an operation (never a path, URL, command or service). Its state, journals and grants stay on the host in `.captcha-plus-<service>/agent/` (root, 0700).

**Capabilities are separate.** `agent/capabilities.json` lists what the agent may do; each is granted on its own in the terminal:

| Capability | Granted by | Allows |
| --- | --- | --- |
| Online update | `--online-update`, or `docker authorize-update` | installing the newest stable release of this extension into the registered service |
| Console proxy repair | `--web-repair`, or `docker authorize-repair` | one repair of the HTTPS sites that forward to this service, before its grant expires |

Online update never changes Nginx; a repair grant never installs software; neither is needed for the persistence guard. `docker disable-update` withdraws online update only and `docker revoke-web-repair` the console repair only; neither touches a repaired Nginx, the proxy trust or the other permission, and the agent keeps guarding the registration until uninstall. An upgrade keeps a grant as it is: an unused one with its original expiry, an expired or used one unrenewed.

**Online update.** The agent rechecks that the requested tag is the newest stable release, backs up `settings.sqlite` and `settings.key` inside the container (`captcha-plus/update-backups`), fetches the exact annotated tag over HTTPS, verifies its [signature](#release-signatures) with the key of the installed release, requires its message and package version to match, refuses a tag that later points to another commit than the one this host recorded, and runs that release's own installer, which recreates only the registered service with `--pull never` (the running image is kept; upstream Electerm Web is never updated implicitly). It then verifies the installed and running versions, the registration and that the management routes still require sign-in; a result that is not what was asked for is rolled back with the same installer. Interrupted jobs are not replayed.

**Proxy repair.** Requirements: the container is published on `127.0.0.1` only (for example `127.0.0.1:5577:5577`), is attached to one or more Docker networks, Nginx meets the requirements of [Reverse proxy IP repair](#reverse-proxy-ip-repair), and the Compose file itself does not set `PLUS_LOGIN_IP_SOURCE`, `PLUS_TRUSTED_PROXY_IPS` or `PLUS_TRUSTED_PROXY_TOKEN`. Every connection through Docker's published port comes from the network's gateway (for example `192.0.2.254`; with several networks, the one of the container's default route), so the repair trusts exactly that address **together with** a private token that only Nginx sends; never a subnet, never forwarding headers alone.

```bash
# One console repair, valid 24 hours (1-168 with --grant-hours), single use:
bash -s -- docker authorize-repair --compose-file /www/server/panel/data/compose/<project>/docker-compose.yaml
# Or repair now from the terminal:
bash -s -- docker repair-ip --compose-file …
# Withdraw only the console's permission; repaired sites keep working:
bash -s -- docker revoke-web-repair --compose-file …
# Restore the original proxy configuration: the Nginx sites, the trust and the grant:
bash -s -- docker revoke-repair --compose-file …
```

(A terminal repair neither needs nor uses the console's grant. Prefix each with `curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.3/bootstrap.sh |`.) A repair adds the private proof to the site through the fixed root helper (Nginx tested before reload), writes the matching trust to `host/proxy-trust.env` (root-owned, mounted read-only and read by the generated `config.js`; a value set in the Compose file always wins), restarts the container, and requires the real HTTPS route to prove the client address end to end; any failure rolls everything back. The console prints the exact `docker authorize-repair` command for its own deployment.

**Console states.** Access protection shows one of: *Not configured* (no trusted IP source and nothing needs one), *Configuration required* (a local proxy or Docker gateway is in front, or the whitelist needs a source), *Configured, not verified for this connection* (for example the request bypassed Nginx), *Degraded* (the proxy sends no valid proof, for example after the site was regenerated), *Verified*, *Repair failed (rolled back)*, *Repair failed, nothing was changed*, *Repair failed, not undone completely*.

**Recreated without the extension.** Because the registration is in the Compose file, rebuilding from it keeps CAPTCHA Plus. A container created some other way without the CAPTCHA Plus mounts is reported by `docker status` and the menu, and on hosts administered as root the guard recreates or stops it; `docker upgrade` re-registers it.

## New Docker deployment

Choose the new Docker deployment on the menu's detection screen, give the directory, the port and the login domain and choose the components: one plan does it all (the password is random and kept in a mode-600 `.env`). The same as a command:

```bash
./install.sh docker create --directory /opt/electerm --port 8082 --origin https://login.example.com --online-update --web-repair
```

If it fails, the directory, container and volume it created are removed. To prepare the files yourself, copy the [Compose example](../examples/docker-compose.yml) and [environment example](../examples/docker.env.example) to a dedicated directory. Rename the latter .env, set mode 600, and configure a strong password, the login domain (one is recommended) and the official image tag. The example binds to 127.0.0.1 for local testing or an HTTPS reverse proxy. Leave PUBLIC_ORIGIN empty for local HTTP access; set an exact HTTPS origin without a path or trailing slash behind an HTTPS proxy.

```bash
mkdir -p /opt/electerm
cp examples/docker-compose.yml /opt/electerm/
cp examples/docker.env.example /opt/electerm/.env
chmod 600 /opt/electerm/.env
# Edit .env: set SERVER_PASS and PUBLIC_ORIGIN
./install.sh docker install --compose-file /opt/electerm/docker-compose.yml
```

## Use and limitations

Sign in, open Settings → Login Security. Native menu integration requires the host's PR #43; older compatible hosts use /captcha-settings/ directly, prefixed by BASE_PATH if set. Initial installation does not require enabling CAPTCHA. Removing the extension removes its extra login protection; retain host authentication. The installer never patches host source.

When a CAPTCHA challenge, an email code, the settings store or an update request fails, the browser only receives a status code; the server writes one line to the host's log, for example `[CAPTCHA Plus] login captcha-unavailable: Error ENOENT`. Find these lines with `journalctl -u <Electerm service> | grep 'CAPTCHA Plus'` or `docker compose logs <service> | grep 'CAPTCHA Plus'`. They contain only fixed codes and error classes, never passwords, keys or error messages.

Run `npm run test:installer` for installer regression tests (Docker subprocesses are mocked). Verify the actual image, permissions and data backups in an isolated deployment before using production.

## The security console

`/captcha-settings/` belongs to the Electerm session it is opened in. The host checks that session on every page and every request; the console adds two rules of its own.

| Rule | Setting |
|:---|:---|
| A genuine, unexpired Electerm session of the administrator account, for every page, asset and request | none; it cannot be switched off |
| The Electerm password once per session when the console is first opened | Access protection → **Require Password Verification When Entering the Security Console** (`ENABLE_CONSOLE_PASSWORD`), on by default for new and existing deployments |

After that no change asks for the password again. The verification is kept in the server's memory for this one session. It ends with the session (sign-out, expiry, a new sign-in), after 12 hours at the latest, with a restart, and for every open console when the setting is switched on. Five wrong passwords in five minutes lock this step for the session, twenty in a minute for everyone; the sign-in itself is not affected.

Two things ask for the password once per session even when the setting is off, because an open session alone should not be enough: showing a stored secret, and starting a task on the host (online update, proxy repair). A change of the SMTP server that would send the stored SMTP password somewhere else asks for that password again, or for the Electerm password.

A change that lowers protection (a CAPTCHA, a second factor or the entry password switched off, an allowlist opened) names what it changes and is confirmed once. Binding a new mailbox or authenticator still needs its own code. All of these are written to the audit.

**CAPTCHA tests.** Test saved CAPTCHA uses the saved settings, signs nobody in and changes nothing. It reports each stage on its own: the configuration is valid, the provider answers this server (and accepts the credentials, where the vendor documents a way to ask: Turnstile, hCaptcha, reCAPTCHA), the widget is shown, the challenge is completed, the provider accepted the token when this server asked, and the whole test is finished. Only the server sets the last two. A commercial CAPTCHA is tested in a window of its own on the same domain, because the vendors' widgets need their real origin and hostname; up to v0.14 they ran in a sandboxed frame without an origin, where Turnstile and reCAPTCHA could never finish. That window cannot open the console's pages, read settings or reach any other address of this server than the test.

**Email in three steps.** The page has three groups that are saved separately: the *mail server* (SMTP host, port, account, sender), a *test message* to any one address (at most one in 15 seconds and ten an hour; it uses what is typed, saved or not), and *email verification at sign-in*, which can only be switched on after a code sent to that mailbox was entered. Setting up or testing the server never changes how anyone signs in. Codes last 5 minutes (`EMAIL_CODE_SECONDS`, 60–600), can be sent again after 60 seconds (`EMAIL_RESEND_SECONDS`, 30–600), and a sign-in ends after 5 wrong codes, authenticator codes included (`MFA_MAX_ATTEMPTS`, 3–10). Messages are in Chinese or English like the page that asked for them.

## Online updates

The Online update section checks GitHub stable releases only (no drafts or pre-releases). Choose the online update component on installation, use `--online-update`, or enable it under Component Management → Online Update; the installer then registers an independent systemd host task service that starts at boot. Upgrades keep its present state. **This permission covers updates of CAPTCHA Plus only, not the Nginx repair.** If a standard source systemd service lacks noninteractive stop/start authorization, the run's plan lists exactly those two commands under New permissions; after your one confirmation the installer validates the sudoers rule with visudo and proves it with the installation's own stop/start, using fresh noninteractive sudo without cached credentials (sudo-rs or classic sudo); it reuses existing installer-owned authorization and requires a fresh updater heartbeat. No other privileges are granted. Existing grants are recognized from the sudoers listing on both sudo.ws and sudo-rs (Ubuntu 26.04), so later installs and upgrades do not ask again. On a Docker host administered as root, the root host agent provides online update (see [Docker hosts administered as root](#docker-hosts-administered-as-root-btaapanel)); a non-root administrator with Docker access whose UID matches the container's settings owner can still use the per-user worker described below. No Docker rights are granted to anyone. If requirements are missing, the extension installation still succeeds and terminal upgrades remain available. Without a connected host updater, copy the pinned host installation command. Direct updates are opt-in and use a separate host-side process; the web application cannot supply arbitrary commands, host paths or Docker arguments.

Use a separate trusted release checkout that will not be replaced during upgrades. Back up all host data. For a source deployment, adapt the following to the actual host:

    python3 scripts/update-agent.py --settings-dir /home/ubuntu/electerm-data/captcha-plus --host /home/ubuntu/electerm-web --systemd electerm-web.service

Run as the non-root deployment administrator with Node.js 24+, npm, Git and Python 3 available in PATH. The designated service must be manageable noninteractively; the installer offers explicit narrow authorization when required. The interactive installer can configure a persistent systemd service with permissions limited to that host service after consent. Do not give the web application unrestricted sudo.

For a supported Compose deployment, use:

    python3 scripts/update-agent.py --settings-dir /actual/host/data/captcha-plus --compose-file /opt/electerm/docker-compose.yml --service electerm-web

Supply the actual project name when necessary using --project-name. The host-side process needs Docker permission and must share the private extension settings directory with the same owner UID as the container. When safe directory sharing is unavailable, retain the terminal workflow. Never expose the Docker socket to the web application. Optionally use --tianai.

Updates require the active administrator session, the Electerm password once in it ([The security console](#the-security-console)) and explicit backup/restart confirmation. The worker independently rechecks the latest stable tag, verifies its [signature](#release-signatures), backs up settings.sqlite and settings.key into the private update-backups directory, then invokes the installer. Back up all host data separately. A restart may interrupt the browser connection. Check host logs after a failed/interrupted job; interrupted jobs are not replayed automatically. A failed job shows a fixed reason in the console (for example download failed, release signature not verified, health check failed, helper check failed) without paths, command output or secrets. The independent updater itself requires administrator maintenance and is not installed or elevated by the web application.

On a source host the host task service serves both online updates and the console repair, but each capability is authorized on its own and written into its root-owned unit (`--no-update`, `--no-repair` for one that is not); the console repair also needs the helper's own sudo rule. Withdrawing one leaves the other; when both are withdrawn, the service and the passwordless stop/start permission go too. Backups made before an update: [Backup and recovery](#backup-and-recovery).

Web upgrades display stages and source upgrades verify local HTTP health before accepting the new installation; failed activation attempts restore the previous code.

## Backup and recovery

Menu 4, or `install.sh source|docker backup`, `restore --backup ID` and `clean-backups [--backup ID]`. Backups belong to one deployment and are kept in a private directory of the host (directories 0700, files 0600; `.captcha-plus-<service>/backups/saved` for Docker, `~/.local/state/electerm-captcha-plus/backups` for source hosts). They contain the encryption key and CAPTCHA credentials: protect them like a password.

- **Content**: the extension's files, the security database with its key (CAPTCHA and MFA settings are in it), the proxy trust, version and registration, and a digest of every file. Electerm Web's own data is not included; back it up separately.
- **Manual backups** are complete copies and are deleted only when you choose them. **Automatic backups** are made before an upgrade, a rollback, an online update and a restore; once the new version passes its health check, the newest 2 are kept. Change that under Backup Retention Settings, or with `CAPTCHA_PLUS_KEEP_BACKUPS=N` (1–20); `--keep-backups N` counts for that run only, and its plan says so. `--stopped` installs have no health check and therefore prune nothing.
- **A restore** first checks integrity, that the backup is this deployment's, the version, and that database and key belong together, and shows one plan. It backs up the present state, checks the service and its sign-in protection afterwards, and puts everything back if that fails. The proxy trust is restored only if it was lost and still matches the installed repair.
- **A rollback to an official release** uses only a download with a valid signature. **A local backup** never touches the network and is checked against its own digests. `*-backup-*` directories left by earlier releases are listed too, as having no recorded checksums.
- **Cleaning** lists exactly what it deletes. Electerm data, other deployments' backups, the latest recovery point and whatever an unfinished restore needs are never deleted.

## Uninstallation

| | Standard | Complete |
| --- | --- | --- |
| Command | `uninstall` | `uninstall --purge` |
| Confirmation | type `UNINSTALL` | type `PURGE` |
| Registration, both permissions, host services, Nginx changes made by CAPTCHA Plus, proxy trust | removed | removed |
| Extension files, Tianai runtime, security settings and key, extension backups | kept and used again by a new installation | deleted |
| The manager's own files: language choice and operation logs (`~/.config/electerm-captcha-plus`, `~/.local/state/electerm-captcha-plus`) | kept | deleted with the last deployment, except the log of this run; kept while another deployment uses them |
| Electerm Web, its data, volumes and administrator password, system Java, unrelated sites, other deployments | kept | kept |

Both show one plan, ask once and check at the end that the official service is back. What stays is named with its place and the reason. The `electerm-captcha` command stays while another deployment needs it. Afterwards sign-in is protected by Electerm Web's own password only. Scripts can use `--yes` instead of typing the word.

A standard uninstallation keeps the security settings, and without the extension nothing would end a [temporary change of the sign-in CAPTCHAs](#sign-in-captchas-from-the-command-line). So a change in force is ended first and read back from the settings; only then is anything removed. If that cannot be confirmed, because the service cannot be reached, the settings cannot be read or written, or somebody changed them meanwhile, the command stops with an error, uninstalls nothing and says what to do. If the uninstallation fails later, the original CAPTCHAs stay in force. A different choice made in the web security console, and keys replaced meanwhile, are kept. The complete uninstallation deletes the settings and does not need this.

## Migrating to v0.16.3

A normal upgrade is enough. Settings, CAPTCHA credentials, permissions, backups and a finished Nginx repair stay as they are, and so do the sign-in CAPTCHAs that are on.

- **Saving stricter rules signs people out.** A session that does not meet the new requirements ends, its terminals included. The console asks first and says how many ([what ends and what stays](#sessions-after-a-change)).
- **Fallback** keeps its setting for Turnstile, hCaptcha and reCAPTCHA and does not extend to Tencent and GeeTest. It no longer takes an unreadable answer (HTTP 200 with something else than the vendor's JSON) for an outage.
- Commercial CAPTCHAs are asked less often: see [CAPTCHA availability and fallback](#captcha-availability-and-fallback).
- Settings saved by the host terminal are in force at the next sign-in, not only after the restart that follows.
- Going back: only if the new switch for Tencent and GeeTest was saved, v0.16.2 and earlier refuse the unknown field and do not start. Restore the automatic backup made before the upgrade (menu 4), which brings the version back with its settings.

Coming from v0.16.1 or earlier, also note what v0.16.2 changed:

- Earlier releases took a server error other than HTTP 502, 503 and 504 for the refusal that completes the check of the real visitor address, so a domain could be shown as verified, and a repair as completed, although nothing was proved. Run Detect and Verify once after the upgrade: it says what holds now and dates the last complete verification again. The repair itself does not have to be repeated because of this.

Coming from v0.16.0 or earlier, also note what v0.16.1 changed:

- The main menu, its submenus and their numbers are the same; with several deployments a list to choose from is shown first. The status now starts with the domains, the deployment method, the backend address, the service state and the extension state: a script that reads the output of `status` line by line needs to be adapted.
- `status`, `version` and `config` list every deployment that is found. They used to list only recorded ones as soon as there was a record, so numbers can differ from before. Use `--deployment PATH` in scripts.
- Options can no longer be shortened: `--deploy` must be written `--deployment`.
- The settings database has one more table, for changes made from the terminal. Earlier releases ignore it and a rollback is not affected, except while a temporary change is in force ([why](#sign-in-captchas-from-the-command-line)).

Coming from v0.15.1 or earlier, also note what v0.16.0 changed:

- **Source deployments restart faster, from the second stop on.** Current official hosts do not end when systemd asks them to, so an ordinary service unit waited 90 seconds and then killed the process, at every restart. The extension now ends the process itself when requests in progress are answered, the host's components (its *widgets*, such as the file or SSH server) have stopped and the last audit entries are written; that usually takes one to two seconds. The last line in the journal says what is known:
  - *its components, its answers and the writes of CAPTCHA Plus are finished*: exit code 0.
  - *… given up after 8 seconds*: a request had no answer until then. *… not finished in time and given up* and *… failed, see the log above*: the extension could not finish its own writes or end its Java process. Exit code 1 in each case, so systemd shows the stop as failed; the next start is not affected. A lost audit entry is reported as `audit-write-failed`.
  - *is still stopping: …*: a component needs longer. It is waited for, and only the unit's own limit (or Docker's ten seconds) ends that.
  - *whether its components are cannot be seen with this version*: the host does not say. They get one second.

  A terminal or a file transfer in progress has no end of its own and is cut off by a stop, as before. The upgrade itself still stops the old release, so that one stop can take up to 90 seconds; the plan says so. That is the time the service needs to stop, not the time the site is away: in one measured upgrade in a disposable environment the old process went on answering meanwhile, and the sign-in page was away for less than a second. After an uninstall the host is alone again and as slow as before. A `TimeoutStopSec` of your own stays in force and is not changed.
- Scripts that read the installer's output: npm, Docker and build output is now in the operation log; add `--verbose` to get it on the terminal. Exit codes and the result block are unchanged.
- Going back to an earlier release works as usual (menu 4).

## Migrating to v0.15.0

No configuration change is needed. Saved settings, CAPTCHA credentials, the authenticator and its recovery codes are kept.

- The first visit to the security console asks for the Electerm password once per session. Switch it off under Access protection when you do not want it.
- A CAPTCHA counts for 120 seconds after the server accepted it, for every provider (it used to be several minutes, and different per provider). When visitors need longer to type the password, raise it under Human verification, up to 600 seconds.
- Scripts that call the management API: a `password` field in a request is no longer an authorization. Send it once to `POST /captcha-settings/api/session` in the same session.
- Going back: once v0.15.0 has saved settings, an earlier version refuses the new fields and does not start, rather than ignoring them. Restore the automatic backup made before the upgrade (menu 4, or `restore --backup ID`): it brings back the earlier version together with its settings. A rollback to an official release keeps the present settings; when that release cannot read them, the installer returns to v0.15.0.

## Migrating from v0.14.1

- A normal upgrade is enough. Components, permissions, security settings and backups stay as they are, an existing Nginx repair keeps working, and an installed helper is updated along with a terminal upgrade.
- **Scripts**: `--online-update` no longer grants the web repair as well. Add `--web-repair` where a script needs both; deployments that are already authorized are not affected. The interactive confirmation of `uninstall` is now `UNINSTALL` instead of `y`; `--yes` works as before.
- `revoke-repair` means what it did (restore the original proxy configuration). To withdraw only the console's permission use the new `revoke-web-repair`.
- The menu no longer has "install a specified version", "reinstall the current version" and "switch deployment". Rollback is under Backup and Recovery; to work on another deployment, open the menu again or use `--deployment`; `electerm-captcha repair` reinstalls the current version.
- **Rolling back to v0.14.1**: that release does not know separate permissions. A source host with only the console Nginx repair granted, without online update, has its host task service switched off until it is upgraded and authorized again; otherwise the service keeps working. Sign-in protection is not affected.

## Reverse proxy IP repair

Behind a reverse proxy every connection the extension sees comes from Nginx (with Docker, from the container's gateway), and forwarding headers sent by a browser cannot be believed. The repair adds two request headers to the site's `location /` that only Nginx writes: the visitor's real address and a random private token. The extension accepts an address only from the proxy's own address and with the right token, so rate limits, temporary bans and the allowlist apply to each visitor's own address.

It works on ordinary Linux, BaoTa and aaPanel, for source installations, Docker Compose and containers started with `docker run`; no panel is needed. Docker has its own commands, see [Docker hosts administered as root](#docker-hosts-administered-as-root-btaapanel). The commands below are for source installations; both use the same Nginx analysis, helper and verification.

### Five operations

Component Management → Nginx Reverse Proxy Management, or the matching command:

| Operation | Command | Does |
| --- | --- | --- |
| Detect and Verify | `verify-proxy` | inspects the running Nginx, sites and listening addresses, HTTPS, the backend, CDN settings, the helper, the permission and the proxy trust, and verifies each domain end to end; changes nothing |
| Authorize Repair in the Web Console (permission only) | `authorize-repair` | installs or upgrades the helper and authorizes the console; Nginx is neither changed nor reloaded, the repair itself is still to be started in the console |
| Repair Now from the Terminal | `repair-ip` | every step from the terminal, without the web console; neither needs nor uses the console's permission |
| Revoke Web Repair Authorization | `revoke-web-repair` | the console can no longer start a repair; the repaired configuration, token and trust stay in force |
| Restore Original Proxy Configuration | `revoke-repair` (or `restore-proxy`) | restores the Nginx sites and removes the proxy trust, the helper and the console's permission |

The menu shows three things apart: the **web repair authorization** (whether the console may repair now), the **last repair** (its date, where it was started and how it ended) and the **real client IP** (what holds now, domain by domain). A permission that expired or was used takes no repair back. A domain without a usable answer (no connection, a TLS failure, a timeout, or HTTP 429 or any of 500 to 599 from Nginx) cannot be confirmed at the moment: the reason is named, what was proved before stays as history with its date and does not count as holding now, and it is no reason to repair again, also when it is every domain and none was ever verified. A domain that was added later and could not be confirmed stays in the list until it passes the same complete check as the others. *Last complete verification* means the last time that all domains passed together, and says which ones these were.

### Authorizing and repairing are two steps

1. **Authorize**: install the fixed root helper in the host terminal and let the console use it. This changes nothing in Nginx; the result says so, and names the next step only where a repair is needed. **Choosing the Nginx component on installation already did this; it does not have to be repeated.** If it was not chosen, authorize it in the menu, or run:

        curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.3/bootstrap.sh | bash -s -- source authorize-repair

2. **Repair**: press Repair now under Access protection → Reverse proxy IP repair (the Electerm password is asked once per session), or run it in the host terminal:

        curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.3/bootstrap.sh | bash -s -- source repair-ip

   Both run the same job through the same helper. The terminal shows its plan, asks once and uses your own sudo; on a host without a helper it installs one first but grants no passwordless rule.

**In the console, step by step.** Before you press Repair now, the page says that Nginx is reloaded and Electerm Web restarted once, and that this signs out everybody, you included. While the job runs, its stages are shown and a second one cannot be started. When the restart ends your session, the page says that this belongs to the repair, that the repair goes on and finishes on the host, and offers to sign in. The restart ends every session, open terminal and file transfer in progress. No result is shown before you have signed in and opened the console: then its first page names this deployment and the outcome for every domain: repaired, left as it was with the reason and what to do, or failed and rolled back. An undo restarts Electerm Web a second time, which can mean signing in again. A session that ends for any other reason is reported as before.

**A result is a record, not a promise.** The console shows the date and outcome of the last repair, and separately what holds now, for every domain: verified, not confirmed, no longer in force, or not repaired with the reason. *Not confirmed* means that a site or the host service gave no usable answer when it was asked. It says nothing against the repair and is no reason to repeat it: check that Nginx runs and that the site opens; the host looks again every minute. *No longer in force* means that a site answers without a valid proof, for example because its file was changed, or that it gives the proof to both sources of the check, so that it could not be confirmed that they are told apart; that is what another repair is for. *Original proxy configuration restored* is said only after the repair was really revoked; a missing verification record and a trust setting that was changed since are named as what they are. The time of this check, of the last repair and of the last complete verification are shown apart, and an earlier complete verification counts only for the domains it included. `status`, `doctor` and the menu tell the same states.

**Every look is a complete one.** The proof takes two sources: the visitor it names gets it, and another one does not. Whenever a state is shown, each domain is asked once from both, without waiting for retries. When one of them gets no usable answer (HTTP 429 and 500 to 599 included, which are not the refusal the second source has to get), the domain is not confirmed, with the reason, even though it passed before and the first source still gets the proof. When both get the proof, it could not be confirmed that two sources are told apart, which counts as no longer in force; the check cannot see why. Looking writes nothing and moves neither the date of the last repair nor that of the last complete verification; Detect and Verify asks a source without an answer again for about five seconds, and moves the date of the complete verification only when all domains pass together. While everything is well, the task service on the host goes by a look up to three minutes old, whose time is shown; after Detect and Verify it looks again at once. A record of an earlier release cannot tell that the last check of a domain had no result, so what holds now is always asked for and never taken from the record.

The installer reads the running Nginx, finds every domain whose HTTPS traffic it forwards to this service, and lists the domains, site files, listening addresses, real-IP source and permissions in one plan. `--domain login.example.com` limits a first authorization to one domain; an existing one always follows all sites Nginx has now.

The repair checks the authorized route, backs up, writes the change and tests it with `nginx -t`, reloads Nginx, updates the trust settings and restarts Electerm, and then verifies end to end. **Only that last check counts as success**: from two different local addresses it opens the real HTTPS site with forged X-Forwarded-For, X-Real-IP, CF-Connecting-IP and private headers, and each request must be identified by its own address; the login page and a WebSocket request must answer as they did before. If any step fails, also when a site answers the check with HTTP 429 or 500 to 599 until the retries of about five seconds are over, Nginx and the trust settings are restored and the console shows the stage, the domain and the reason. A job that is interrupted (crash, reboot, power loss) is undone when the host worker starts again. The host does not have to trust the site's certificate (a CDN origin certificate, for example); you are told when it does not.

**What is said after a failure.** When Nginx does not reload, the helper undoes its own change, and that can fail as well. So the job does not go by the absence of an error, but looks again: whether every Nginx change is undone, whether the private proof of each domain is where it was before, whether the proxy trust is as before, and whether the service answers.

- **Rolled back**: all of that is as before the repair, and the first reason is kept. It is looked at also when the trust had not been changed; the service is not restarted for that.
- **Nothing was changed**: the repair stopped before it changed anything.
- **Not undone completely**: something differs from before, or could not be confirmed, for example because the helper did not name a domain again. The first reason is in the status and the log, and the records needed for recovery stay: the next repair completes the undo first, and so does a restart of the task service on the host.

An undo takes back only what the repair wrote. A site file or `.env` that somebody changed since is left as it is; a site file that was changed before the undo was complete is not restored automatically any more: once you are sure that it says what you want to keep, delete `pending.json` in the helper's directory (`/usr/local/lib/captcha-plus-proxy/<id>/`) as root, and repair again, or remove the repair with `revoke-repair`. A helper of v0.14.0 or earlier can only say whether a change is still waiting to be undone, not confirm each domain; run `authorize-repair` once in the terminal to update it.

### Requirements

- Nginx runs on the host itself, not in a container, and its configuration files and directories belong to root and are not writable by others.
- The site has an HTTPS server block with an IPv4 listen whose `location /` (or `location ^~ /`) has a `proxy_pass` to `http://127.0.0.1:<port>`, `http://localhost:<port>` or an `upstream` with only that address, and sets the `Host` header.
- Source installations: `HOST=127.0.0.1`, no `BASE_PATH`, run by systemd.
- The helper and its sudo rule are as the installer wrote them.

Supported Nginx installations: distribution packages (/etc/nginx); BaoTa/aaPanel (/www/server/nginx, including the proxy directory its reverse-proxy feature writes and an Nginx the panel restarted with its own init script); and Nginx or OpenResty at another path or run by another unit. As root, the helper checks that the running master is the only root daemon on the system that executes that very file, in the host's own namespaces; that the configuration read is the one named by the master's own `-p` and `-c`; and that every file and directory it loads (includes, wildcard directories, modules, Lua files) belongs to root and is exactly what `nginx -T` loaded. It runs no init script and reads no PID file. Every configuration file must belong to root, since Nginx reads it as root. A new aaPanel 8.0.9 gives one of its own, `vhost/nginx/0.fastcgi_cache.conf`, to the user of the web server: the installer then changes nothing and names the file with the command that corrects it (`sudo chown root …`), after which you run it again. The panel keeps that owner.

### Conflicting server_name

`nginx -t` prints `conflicting server name … ignored` when two server blocks have the same server_name on the same address and port. Nginx uses the one it loaded first.

- Conflicts between sites that have nothing to do with this service do not matter to the repair and are no longer shown.
- This site is the one in use and another, ignored block repeats its name: the repair goes on and names the file and line of the duplicate.
- Another server block is in use and the one that forwards to this service is ignored: the repair stops before changing anything and names both places. Remove the domain from the `server_name` that should not have it, then run it again. The extension never deletes a server_name for you.

### Cloudflare, CDNs and load balancers

With another proxy in front, Nginx must restore the visitor's address first, or all visitors share the upstream's. Only a setup that can be verified is accepted, and the plan shows it:

- **Cloudflare**: `set_real_ip_from` for [all ranges Cloudflare publishes](https://www.cloudflare.com/ips/) and `real_ip_header CF-Connecting-IP;` in this site. A connection from anywhere else is identified by its own address, whatever that header says.
- **A load balancer on this host or at a known address**: `set_real_ip_from <exact address>;` with `real_ip_header X-Forwarded-For;` (or `X-Real-IP`).
- **PROXY protocol**: `listen 443 ssl proxy_protocol;`, `set_real_ip_from <load balancer address>;` and `real_ip_header proxy_protocol;`.

Trust that is too broad (`0.0.0.0/0`), trust of the check's own address 127.0.0.2, or `real_ip_recursive on` with X-Forwarded-For behind a CDN is refused, naming the directive, file, line and remedy. When the console says that the current trusted IP belongs to Cloudflare or a private network, the upstream's address has not been replaced yet.

### Several domains

All domains that point to one service are one deployment: one authorization, one repair, each verified. If any of them fails its check, the whole repair is rolled back and that domain is named. A domain that cannot be handled safely is left as it was and listed with the reason, in the terminal and in the console, never skipped silently. After adding a domain, run `authorize-repair` or `repair-ip` again; removing one does not affect the others. Several deployments on one host, source or Docker, are told apart by their backend port; each is authorized and repaired on its own. [One HTTPS login domain per deployment is recommended](providers.md#login-hostnames-and-several-domains).

### Upgrading the helper

A terminal upgrade updates an installed helper in the same plan, with no new privilege and no separate authorization command. Online updates have no root permission and never replace it; the console shows its condition with the exact command for that host:

| Condition | Meaning |
| --- | --- |
| From an earlier release | It keeps working, without this release's fixes. A terminal upgrade, an authorization and Repair Now from the Terminal each update it, with the same scope |
| Must be upgraded | Incompatible protocol (v0.6.x). Repairs already made keep working; run the authorization command again |
| Matches no release | Changed or damaged, and not used. Run `revoke-repair`, then authorize again |
| Missing | Authorize again to install it |

The installer replaces a helper only if it is exactly one that was released. The helper runs six fixed operations (check, status, inspect, apply, rollback, commit); the sites and routes are pinned in its root-owned plan. The browser cannot pass a domain, command or path, and nobody gets general sudo rights.

### After the repair

The console keeps checking the current connection. When a panel regenerates the site, the token is missing or the proxy's address changes, it shows "Degraded" and why; repair again. When a recreated Docker network has another gateway, the root host agent updates the trusted address itself (the token stays). A repair survives service restarts, container recreation, reboots and online updates.

Afterwards refresh the console, compare the current trusted IP with your own public address, and only then add allowlist entries. A repair never turns the allowlist on and never adds an address. Never allowlist the address of a CDN or a shared proxy.

### Restoring the original proxy configuration

Unlike withdrawing the console's permission, this undoes the repair. Uninstalling with the designated systemd service, or running

    curl -fsSL https://raw.githubusercontent.com/nljie1103/electerm-web-captcha-plus/v0.16.3/bootstrap.sh | bash -s -- source revoke-repair

removes the passwordless rule first and then, with your own sudo, restores the Nginx site, deletes the private include, helper, plan and backups, and removes the proxy keys from .env if they still hold the authorized values. If an administrator changed the same place since the repair, it stops before changing anything and explains the conflict.

### Limits and manual setup

A site that does forward to this service but cannot be repaired is named, with its file, its own reason and what to do: it has no HTTPS listener, its name is only a regular expression, it forwards a subpath or from a regular expression location, or its `proxy_pass` adds a path. It is never changed.

These need manual setup: Nginx in a container, a site that listens on IPv6 only, a domain matched only by a regular expression server_name, forwarding other than from `location /`, embedded Perl, and a deployment with `BASE_PATH`. Set `PLUS_LOGIN_IP_SOURCE=trusted-proxy`, the exact `PLUS_TRUSTED_PROXY_IPS` and a random `PLUS_TRUSTED_PROXY_TOKEN` (64 hexadecimal digits), and let the proxy write one `X-Electerm-Client-IP` (the visitor's address) and `X-Electerm-Proxy-Token`. Keep the token on the host and in the proxy only. Without a token, the proxy must overwrite, not append to, a single `X-Forwarded-For` value.

## The electerm-captcha management command

After a successful interactive install or upgrade, the installer adds a management command as part of the same plan and ends its result with:

    Electerm Web CAPTCHA Plus installed successfully.
    Open the management menu at any time: electerm-captcha
    For available commands: electerm-captcha help

Installed as root it is `/usr/local/bin/electerm-captcha`, otherwise `~/.local/bin/electerm-captcha` (no sudo; when that directory is not on PATH the result gives the full path). It is a small launcher that runs `scripts/manage_cli.py` from an installed copy of the extension, so it works offline and without Electerm Web running, and opening the menu installs nothing. Run as root, it only runs a copy owned by root that group and others cannot write.

| Command | Does |
|:---|:---|
| `electerm-captcha` | opens the management menu (the installer menu) |
| `help` / `version` | help; versions of the command and of each deployment's extension |
| `status` | every deployment with its number: domains, backend address, state and the rest of the main menu's information (read-only) |
| `doctor` | comprehensive health and security check: core services, components and permissions, network security, every CAPTCHA and MFA method (read-only; wakes nothing; a healthy probe is not reported as a real verification) |
| `limits [status]` | rate limiting and resource protection: limits, current use and rejections from the status file (read-only) |
| `logs [source] [-n lines] [-f]` | logs: `service`, `installer`, `agent`, `update`, `repair`, `tianai`; all redacted, also while following (read-only) |
| `config` / `config language zh\|en` | deployment records and paths; the language |
| `update [vX.Y.Z]` | upgrade to the latest (or the given) release; components and permissions stay as they are |
| `repair` | reinstall the installed release and register it again (settings and data kept). It has nothing to do with Nginx: the [reverse proxy repair](#reverse-proxy-ip-repair) is `repair-ip`, or Repair now in the console |
| `recover-captcha [provider]` | when nobody can pass the sign-in CAPTCHA any more: replace it, or only the named provider, with ALTCHA from the host; see [No usable sign-in CAPTCHA](#no-usable-sign-in-captcha) |
| `--captcha-status`, `--enable-captcha`, `--disable-captcha`, `--restore-captcha` | look at sign-in CAPTCHAs, switch one on or off (also for a limited time) and take that back; see [Sign-in CAPTCHAs from the command line](#sign-in-captchas-from-the-command-line) |
| `restart` | restart the Electerm Web service (one confirmation) |
| `uninstall` | the standard uninstall (the installer's plan, confirmed once by typing `UNINSTALL`) |

Every command uses one list of deployments, with the numbers of `status`. `status` and `--captcha-status` show all of them. Any other command acts on one: the only one there is to manage; if there are several, somebody at a terminal chooses once by number, and a script must name one with `--deployment NUMBER|PATH`. A number that does not exist, an unknown path, a path with several deployments and an empty value are errors that stop the command (an unset variable in `--deployment "$NAME"` never means the current directory; write `.` for that): it never falls back to another deployment and never guesses, and `--yes` accepts a plan but chooses nothing. The order is that of the method and the path, so an upgrade does not renumber anything; a deployment that is added or removed can. Prefer the path in scripts. `status` needs no sudo password: domains it cannot read from Nginx are taken from the deployment's own records and marked so, and an Nginx it cannot see is reported as such, not as missing. `update` and `repair` need GitHub: they download that exact release into a private temporary directory and run its installer, with the same plan and confirmation as a terminal install; `--yes` accepts the shown plan. Apart from switching sign-in CAPTCHAs on and off, security settings are changed in the web console. Uninstalling the last deployment removes the command; a file of that name the installer did not write is never replaced or removed. The online-update worker never installs or changes the command.

## No usable sign-in CAPTCHA

A vendor account that was closed, a deleted key or a blocked network can leave a sign-in that nobody can complete, and then nobody reaches the console that would change it. On the host, run:

    electerm-captcha recover-captcha

(or `install.sh source|docker recover-captcha`). It shows one plan and asks once. Every sign-in CAPTCHA that needs an outside service is replaced by ALTCHA, which this server makes and checks itself and tests first; when you name only the broken one, for example `recover-captcha turnstile`, that one alone is replaced and the others keep their place, order and credentials. If one that would stay cannot be used either, the command says why and stops instead of replacing it along the way. The security settings are backed up, Electerm Web is restarted once, and the sign-in page is checked; if anything fails, the previous CAPTCHA is put back. The password, the second factor, the allowlist, limits and all saved keys stay as they are, no key is shown, and the change is in the audit log. It cannot switch the CAPTCHA off.

ALTCHA stops automated sign-ins less well than a commercial CAPTCHA. Sign in, correct and test the original provider on the console's CAPTCHA page, and switch back.

## Sign-in CAPTCHAs from the command line

These parameters change which CAPTCHAs the sign-in page asks for, from the host, for example to switch one provider off during maintenance. They are not in the menu, only a local user who can manage the deployment can use them, and nothing on the network corresponds to them:

    electerm-captcha --captcha-status
    electerm-captcha --enable-captcha PROVIDER
    electerm-captcha --disable-captcha PROVIDER
    electerm-captcha --disable-captcha PROVIDER --temporary MINUTES
    electerm-captcha --restore-captcha

Providers: `turnstile`, `recaptcha`, `hcaptcha`, `tencent`, `geetest`, `altcha`, `image`, `slider`, `tianai`. With several deployments one is chosen as for every other command.

- **`--captcha-status`** says separately whether each provider is on and completely configured (which fields are missing, never a value), what the running service enforces, what the service's own monitor has seen, whether the last real sign-in proves anything about the present settings, and when a temporary change ends or how it ended. It is read-only and asks no provider. `doctor` remains the deeper check.
- **`--enable-captcha`** switches on the named provider only. Its credentials must already be saved in the web security console; never put them into a command. If one is missing, the command names the field and stops. Tianai needs its runtime installed. Only the configuration is checked: test in the console that the provider accepts your site.
- **`--disable-captcha`** switches off the named provider only and keeps its saved credentials. The last CAPTCHA cannot be switched off, nor one after which no working CAPTCHA would be left.
- **`--temporary`** does that for 5 to 1440 minutes (24 hours). Repeat `--disable-captcha` to switch several providers off in one plan with one end.
- **`--restore-captcha`** takes the last change made with these parameters back, with the original providers in the original order. It concerns the choice of sign-in CAPTCHAs only, unlike restoring a deployment under Backup and Recovery. Running it again changes nothing.

On, off and back each show one plan and ask once. The plan lists the CAPTCHAs before and after, the affected service and the way back. The security settings are backed up, Electerm Web is restarted once (sessions end), and the sign-in page is asked what it really requires. If any step fails, everything is put back, and the result says whether that was confirmed. If things already are as asked, the command says so and restarts nothing. The password, the second factor, recovery codes, the allowlist, limits, keys and other deployments are not touched. Who changed what, when and with which result is kept in the deployment's own settings and in the audit log.

**How a temporary change ends.** Its end and the original choice are in the deployment's settings database, and the running service itself carries it out. No terminal and no timer on the host is involved:

- At the end the service goes back to the original CAPTCHAs without a restart. Sessions stay; a verification obtained before and not used yet no longer counts.
- Restarting the service, recreating the container or restarting the host neither prolongs nor cancels it. If the service is stopped at that time, it happens when it starts, before anybody can sign in.
- Other settings saved and keys replaced meanwhile stay; only the choice of CAPTCHAs goes back. If another choice was made in the web security console, or `recover-captcha` was run, that choice stands and nothing goes back by itself.
- If the credentials of a provider were removed meanwhile, the others come back and the status says which one did not.
- A deployment can have one temporary change at a time, and until it ends no other provider can be switched on or off. Deployments do not affect each other.
- An upgrade does not affect it. A release before v0.16.1 would never end it, so rolling back or restoring to one stops until `--restore-captcha` was run. A standard uninstall ends it first; see [Uninstallation](#uninstallation).

The installer's own actions are `install.sh source|docker enable-captcha`, `disable-captcha` and `restore-captcha`, with `--provider` and `--temporary`.

## CAPTCHA validity and retry

A CAPTCHA the server accepted counts for the **CAPTCHA Verification Validity Period** (console: Human verification; `CAPTCHA_VALIDITY_SECONDS`, 60 to 600 seconds, 120 by default), the same for every provider. The period starts when this server accepts the verification and never gets longer. It is not the life of a vendor's token: a token is sent to its vendor once, within the vendor's own lifetime, and is refused if it appears again.

- Every selected CAPTCHA has its own state and its own clock. When one expires, only that one is done again; the others keep theirs. When all of them expire, all of them stay on the page and can be done again.
- The login page counts the time down. An expired part says so and offers a retry; commercial widgets come back by themselves while the page is visible. After the computer was asleep or the network was away, the page checks again.
- A CAPTCHA that expired just before the sign-in is not a wrong password: the password stays, and only what expired is repeated.
- A challenge that nobody answers is separate: a character image or a slider can be answered for two minutes, then a new one is offered. **New image** or a click on the image replaces it at any time.
- Commercial providers show their own loading, waiting and success states. This extension adds none; it only speaks up when a widget has not appeared after eight seconds or has failed.
- The last page a browser opened is the one that counts; an older tab says that its CAPTCHA has to be done again.
- The second step has a life of its own (five minutes, or as long as an emailed code when that is longer). CAPTCHAs that expire during it are not asked again, because they were used up with the correct password; when the step ends, the sign-in starts over with all of them.
- A change of the period applies to new challenges. Saving settings ends every open one.

## CAPTCHA availability and fallback

The extension checks each enabled CAPTCHA service in the background (on by default; console: Human verification → Availability and fallback). States: unknown, healthy, sleeping, starting, degraded, unavailable, recovering, configuration error.

- Only the monitor's own probes change a state. A wrong answer, a rejected token, a refresh or a forged field is never an outage; a login request can at most ask for one earlier probe (at least 10 seconds apart per service, and within the budget of a commercial one).
- A service is unavailable only after consecutive failures (3 by default). Failures while this process is overloaded (event-loop delay or load average too high, issuance near its budget) are inconclusive, so an attacker cannot trigger failover by causing load.
- The built-in Tianai service is recovered automatically: at most a few restarts (3 by default) per window (300 seconds by default) before it is declared unavailable.
- **Commercial CAPTCHAs** are probed only when fallback is enabled for them. On average, in the long run, that is one request every 5 minutes, for reCAPTCHA every 10 (its assessments may be billed: about 4,500 a month at most). This is not a minimum: a failure, a recovery or a failed sign-in may bring up to 8 (6) of them forward. The minimum between two requests is one minute. After "too many requests" it waits 5 (10) minutes, doubled each time up to an hour. An outage is therefore noticed, and its end as well, within 3 to 8 minutes, for reCAPTCHA within 13.
- **Turnstile, hCaptcha and reCAPTCHA** answer a probe about the verification itself. **Tencent and GeeTest** document nothing like that, so for them the monitor asks the verification interface without any key or proof and learns one thing: whether this server gets an answer ("reachable; verification cannot be checked").
- Not evidence of an outage, whoever reports it: HTTP 429, an unreadable answer, a refused key, a wrong hostname, a risk decision, Tencent's code 21, a ticket its script made by itself (`trerror_`), and a browser that cannot load a widget (such as Tencent's 1002, which is only tried again). A failed probe authorizes the fallback for 30 minutes and no longer, whatever check interval is set; then the original CAPTCHA is asked for again until the outage is confirmed anew. With an interval above 30 minutes a lasting outage therefore needs three new failures each time.
- **Cannot be noticed:** a widget that fails only in browsers, and a verification that fails while the vendor's server still answers. The original CAPTCHA then stays required; `electerm-captcha recover-captcha` on the host is the way out.

**Diagnosis.** For each commercial CAPTCHA in use the console (Current status) and `electerm-captcha --captcha-status` show five separate facts, each with its time: whether a browser brought back an answer of the widget, whether this server reaches the vendor, whether the verification interface answers, whether a person really passed, and what the fallback would do; then one next step. They come from sign-ins and tests since the process started, also with monitoring and fallback off, and cost no request. What nobody has observed is shown as not checked or not known.

During an incident of its own GeeTest lets everybody through and marks such answers "bypass status". Since v0.16.3 they do not count as passed; earlier releases accepted them.

**Fallback is off by default, and separately so for Tencent and GeeTest.** A choice made before v0.16.3 does not include these two: they have a switch of their own, because being out of reach is weaker evidence (always at least three failures in a row). Once an administrator enables it (the console warns that it is weaker), a slot whose service is confirmed unavailable is served by an independent character CAPTCHA:

- For a commercial CAPTCHA, only on a login hostname that is expected to be allowed for it. A hostname that is not listed, or that cannot be judged, gets no fallback even during a real outage; a hostname mismatch, a bad key or a wrong setting never counts as an outage (see [Login hostnames and several domains](providers.md#login-hostnames-and-several-domains)).
- Every other slot stays and must still be passed; in Tianai's "all selected" mode each subtype is its own slot.
- Each fallback challenge has its own answer, ID and deadline, satisfies only the slot it replaces, and only once. Which method serves a slot is decided by the server's record alone; nothing the browser sends changes it.
- Order: the original CAPTCHA → bounded automatic recovery → the native character CAPTCHA → the pure JavaScript character CAPTCHA → sign-in refused. The pure JavaScript renderer uses only Node built-ins (PNG through zlib, crypto randomness, built-in bitmap glyphs): no native module, fonts or network. Both renderers are self-tested at installation.
- The original CAPTCHA returns only after several consecutive successful checks (3 by default), so it does not flap.
- The login page says "A verification service is temporarily unavailable. An alternative verification method is being used." and names the CAPTCHA each fallback replaces.

Every state change, recovery attempt and failover is written to the security audit (one entry per event at most every 10 minutes), without answers, tokens, keys or addresses. Advanced settings (check interval and timeout, failure and recovery thresholds, recovery attempts and window) are in the same section, with initial values from the `CAPTCHA_*` fields of `.env`.

## The built-in Tianai runtime

The built-in Tianai service is a Java process started by the extension. Console: Tianai runtime.

- **Idle sleep** (on by default) and the idle time before it (5, 10, 15, 30, 60 or 120 minutes; 15 by default). Issued challenges that may still be verified keep the service running, so sleep never fails a visitor who is solving one.
- With sleep off the service stays running and is restarted after an unexpected exit (with growing delays).
- Status: running, sleeping, starting, stopping, error, restricted (not supported in this environment) or disabled; its support state and reason; last activity, last start, last ready, last error, outstanding challenges and memory.

**Where Tianai is supported.** Installing CAPTCHA Plus is supported in any directory; Tianai is not supported inside the directory trees BaoTa (BT Panel) resets permissions on, such as `/www/server/panel/data/compose/<project>`, and stays disabled there even while Java still runs. Deploy outside those trees, for example under `/www/docker/<project>`. In them the installer skips the Tianai runtime, and installations and upgrades succeed. The menu, `status`, `doctor` and the console all say that it is not supported in this directory, is skipped and needs no repair; a choice kept from earlier or files left over do not make it a damaged installation, and the menu offers no repair. A request for Tianai alone stops before anything is changed and returns a failure status; whatever else was asked for with it can still be confirmed and carried out. Elsewhere a failed Tianai setup or self-test is a warning, never an installation failure. See [where CAPTCHA Plus and Tianai are supported](compatibility.md), including how to move a deployment and troubleshooting.

**Which Java runs.** Only the bundled runtime that `--tianai` (or `npm run setup`) downloads: a pinned Temurin 21 archive verified by its SHA-256, recorded file by file in `.runtime/jre.manifest.json`. Before each start the runtime is checked against that record (missing or changed files, an executable without its execute bit) and the Tianai JAR against `runtime/SHA256SUMS`; a failed check keeps Tianai off with its reason, and the installer's next update replaces the runtime from the verified archive. A record that is missing, malformed or lists no files proves nothing and counts as damage. Nothing changes file modes at runtime. A system Java (`JAVA_HOME` or `java` on `PATH`) is used only with `TIANAI_ALLOW_SYSTEM_JAVA=1`.

On wake-up the first visitor sees "Starting the verification service" and the request succeeds once the service is ready. Concurrent requests share one start, so no duplicate or orphan Java processes are created; starts are limited (5 in 10 minutes) with a short backoff after a failure, and health probes never wake a sleeping service. Ready means: the port is reported, the health check passes and one challenge of each configured type was generated (warm-up), within a 45-second budget.

**Why it failed after idle before (measured on Instabox).** v0.9.1 gave the health check 3 seconds after Java reported ready and the whole start 15 seconds, then failed every request for 5 seconds after a failure. With the CPU limited to 5%, a cold start after idle timed out in the health check in 2 of 3 trials, and the following requests failed during the cooldown. v0.10.0 uses a bounded start budget, warm-up and a cached Java path; under the same conditions the first request succeeds (measurements in the release notes).

**When it cannot run,** the console names the reason in words with what to do, and `doctor` does the same on the host: Java missing, damaged, not executable, **owned by another user** (for example after a copy made with sudo, or a panel's permission job), or on **read-only storage**. Component Management → Tianai CAPTCHA Runtime → Install or Repair deals with the runtime alone: a new one is prepared beside it from the verified archive and takes its place only after it passed its self-test; otherwise everything stays as it was. The extension is not installed again, no backup is made, the service is not restarted, and the owner and mode of nothing else change. Read-only storage has to be made writable first, or the deployment moved.

**The service file is not part of the Java runtime.** `runtime/tianai-service.jar` and `runtime/SHA256SUMS` are signed and released with the extension; another Java does not repair them. When one is missing, incomplete or changed, the menu, `status` and `doctor` name that part, the menu does not offer Install or Repair, and `install-tianai` stops with status 1 before anything changes. Run `electerm-captcha repair`: it installs the same signed release again, which restores these files and keeps an intact Java runtime, the settings and the sign-in choice.

After a Docker container was recreated, the host records it within about a second; until then Tianai is off and the console says that the location is being checked, for 30 seconds at most. A genuine restriction is one entry in the audit log, and its end another.

## Origin hardening

Verification is enforced on the server: the login endpoint checks the receipt before the host password, CAPTCHA providers bind hostname and action from trusted configuration, and anything that cannot be verified is refused (fail closed). Untrusted headers never influence the whitelist or other exemptions. Still, if an attacker can reach the origin port directly, bypassing the reverse proxy, every property the proxy provides (the real client address, access only through a CDN) is lost. Recommended:

1. Electerm Web listens on loopback only (`HOST=127.0.0.1`; Docker publishes `127.0.0.1:PORT:PORT`); only Nginx is public.
2. Behind a CDN, firewall the origin to the CDN's addresses and require authenticated origin pulls (for example Cloudflare Authenticated Origin Pulls), or use a tunnel that opens no inbound port (for example Cloudflare Tunnel).
3. Give Nginx a default server for unknown host names (`return 444`), so the login page is not reachable by IP or another name.
4. Trust only verified client addresses for the whitelist; never whitelist a CDN or shared proxy address.

The installer never changes firewall or CDN settings; these are for the administrator.

## The remaining persistence window (Docker)

When a panel or someone else recreates the container from a Compose file without the CAPTCHA Plus mounts, the container has no extension at all, and nothing inside it can stop the official service from starting. On hosts administered as root, the host agent (persistence guard) follows the service's container start events and checks at once (a periodic check every few seconds remains the fallback): a container without CAPTCHA Plus is killed immediately, normally before the official service has started answering, then the registration in the Compose file is restored and the container recreated, or it stays stopped when that is not possible, so sign-in is refused rather than allowed with the password alone. Since v0.11.1 the guard only recreates a container that was created from the deployment's own Compose file: a container created from another file (a copy elsewhere, a relocated deployment, or a second deployment with the same project name) is never pulled back to this one. If such a container has no CAPTCHA Plus mount it is stopped and stays stopped, and `electerm-captcha status` names the file it came from (a container from another file that does load CAPTCHA Plus is left running, and the console shows the conflict); recreate it from the registered file, or remove the host agent of the deployment you no longer use. This also holds while an installer is running: the guard then only kills such a container and recreates it once the installer has finished (before v0.10.0 it waited, which left sign-in protected by the password alone for several seconds). The `docker-host` integration scenario samples the published port every 0.2 seconds during these recreations, including one while an installer holds its lock, and fails the release on any sample that shows sign-in without CAPTCHA Plus. **Threat boundary:** this is a race that the guard wins in every measured run, not a guarantee: an extension cannot prevent a container that does not load it from starting, and on a heavily overloaded host the official service could answer before the kill. Docker deployments administered without root have no host agent and are restored only by the next install or a manual recreation. To close the boundary: publish Electerm only on loopback behind a reverse proxy with its own authentication, use a strong `SERVER_PASS`, and never recreate the container from a copy of the Compose file without the marked lines.

## Login protection

Each kind of sign-in request has its own limit; none replaces the host password.

| Request | Limited by |
|:---|:---|
| Getting a CAPTCHA | the extension's issuance limits per verified client, IPv6 prefix, session and globally, with a resource budget per provider ([rate-limiting.md](rate-limiting.md)) |
| Solving one CAPTCHA part | challenges expire and are bound to the browser; a new local challenge counts as an issuance, a commercial widget that is shown again as a regeneration |
| Signing in without a solved CAPTCHA | the extension's sign-in limits, the address's ban (when enabled) and the host's backoff (below) |
| Wrong password, or a wrong email or TOTP code | the per-account backoff, the address's ban, the global pause (both when enabled) and the host's backoff |

- **Address ban** (`ENABLE_LOGIN_IP_BAN`): too many failures from one address within the window ban that address, allowlisted or not. An IPv6 address is banned with its network (`RL_IPV6_PREFIX`, /64 by default).
- **Trusted IP source.** `direct` takes the TCP peer as the client only when it is not a local hop: a loopback peer, or the container's gateway inside a container (every visitor of a local proxy or of Docker's published port shares it), is never taken for the visitor, and the console reports *local proxy peer* instead. `trusted-proxy` accepts only exact peer addresses; a container gateway is trusted only together with the private proxy token. Cloud CAPTCHA providers receive the verified client address (or the TCP peer when none is verified), never a forwarding header.
- **Global pause** (`ENABLE_LOGIN_GLOBAL_PAUSE`): too many failures from all addresses within the window pause every sign-in. Only failures after a solved CAPTCHA count, since a request without one costs nothing to send. An address on the IP allowlist, as verified by the trusted IP source, is not held by the pause; it still needs the password, and its own ban still applies. Forwarding headers from outside the trusted proxy never count as the allowlisted address.

## The host's login backoff behind a proxy

The official host keeps its own sign-in backoff (`src/app/lib/browser-auth.js`, unchanged from 2026-11-25 to at least 8.0.6, including every pinned host). It counts failures per TCP peer: after 5 failures within 15 minutes it answers 429 for 1 s, doubling up to 60 s. Exposed directly, each client has a budget of its own. Behind a proxy every visitor arrives from one address and shares one.

**With a repaired proxy IP each visitor waits for his own failures (since v0.16.3).** When the trusted IP source proves a visitor's address, CAPTCHA Plus keeps the same count, with the same numbers, for that visitor (an IPv6 visitor is his network), and the host does not count those failures for everybody as well. Wrong passwords, refused CAPTCHAs, wrong codes and abandoned sign-ins all count. Another visitor and an allowlisted administrator sign in meanwhile; the one who failed waits, also with the right password. Nobody gets more attempts than the host allows one address.

It stays shared, as the host has it, where visitors cannot be told apart:

- the proxy IP is not repaired, or a request carries no valid proof; headers a browser sends never count as one;
- the host has a `browser-auth.js` that CAPTCHA Plus does not know. What it relies on is not in the host's extension contract, so it is used only with files that were checked ([host-extension-api.md](host-extension-api.md));
- more than 4096 visitors have failed recently: those beyond that share the host's count.

`electerm-captcha limits`, `doctor` and the console (Rate limiting) say which of these holds. Separately from all this, the host answers one sign-in at a time per connection address. A second one in the same instant gets 429 with `Retry-After: 1`, and the sign-in page repeats it by itself.

What to do while it is shared:

1. Repair the proxy IP ([Reverse proxy IP repair](#reverse-proxy-ip-repair)).
2. Where administrators sign in from known networks, restrict the site in Nginx (`allow`/`deny`) or put it behind a VPN or an access gateway.
3. To recover at once, restart the service. This clears the backoff and signs everyone out.

## Sessions after a change

A saved change applies to sign-ins that begin after it. Since v0.16.3 a stricter one also applies to browsers that are already signed in: a session ends when a new sign-in would now need something that it never showed. Ending means signing out at the host: the session is refused from then on and its terminals close. The console says before saving how many sessions a change ends, and whether yours is one of them.

| Change | Ends | Stays |
|:---|:---|:---|
| Email verification or the authenticator is switched on | sessions without that second factor | sessions that gave it; yours when its code confirmed the change; allowlisted addresses |
| Another authenticator, or another recipient of the email code | sessions that showed only the old one | yours, confirmed with the new one |
| “Either one” becomes “both” | sessions that gave only one | sessions that gave both |
| Allowlist switched off, or an address removed | sessions that skipped something because of it, if anything beyond the password is required now | all others |
| “Restore previous settings” | as the change it amounts to | as the change it amounts to |
| CAPTCHAs, limits, bans, SMTP server, texts, anything that is made looser, nothing changed | none | all |
| A save that is refused (wrong code, conflict, invalid value) | none | all |
| Console password switched on | no Electerm session; every open console asks for the password | all terminals |
| A restart: password changed in `.env`, upgrade, proxy repair, changes from the host terminal | all, because the host keeps sessions in memory | none |

Steps of a sign-in that began under other settings (a CAPTCHA, a pending code) do not count any more; the page asks again. If the host does not confirm that a session has ended, the console refuses that session at once, CAPTCHA Plus tries again every 15 seconds, and the console and `doctor` say so. Until the host confirms it, that browser can go on using Electerm Web and its terminals; restarting the service ends it for certain.

CAPTCHA Plus follows at most 4096 signed-in sessions of one process. A session beyond that is not ended by a stricter change and is not in the number the console shows: it lasts until its user signs out, for twelve hours at most, or until a restart. Ending a session relies on the host's own sign-out; the host has no interface for it ([host-extension-api.md](host-extension-api.md)).

If your own session ended and you cannot sign in: a recovery code replaces the authenticator, `electerm-captcha recover-captcha` replaces a CAPTCHA that nobody can pass, and the menu's Backup and Recovery restores earlier settings.

## One site, one process

Run one Electerm Web process for a site. Two that serve it at the same time are **not supported**, whatever is set; a second one that waits on the same machine is (below). The host keeps its sessions, terminals and sign-in backoff in that process, and CAPTCHA Plus its challenges, receipts and limits. With two processes behind a load balancer a signed-in browser is refused whenever the other one answers, sticky routing or not: after a restart or a move the session is gone. Nothing is accepted twice, because each process knows only its own challenges, and authenticator and recovery codes are used up for both; but limits count per process.

CAPTCHA Plus notices another live process on the same settings directory within about a minute and says so in the console (Rate limiting), `limits` and `doctor`. It cannot notice processes that have settings directories of their own, or that run on another machine: to each of them the site looks like its own.

To have a second process ready, set `PLUS_SINGLE_ACTIVE=1` in the environment of both (for two systemd units with one `DB_PATH`, or two containers with one data volume). Only one of them listens at a time; the other one waits with its port closed, so an ordinary `upstream` with both addresses reaches the right one:

```nginx
upstream electerm { server 127.0.0.1:5577 max_fails=1 fail_timeout=1s; server 127.0.0.1:5578 max_fails=1 fail_timeout=1s; }
```

It takes over within about a second of a clean stop and within about 16 seconds of a crash, with the settings of that moment; everybody signs in again. Use `Restart=always`: a process that lost its turn ends. When the settings directory cannot be used, nobody answers after 15 seconds rather than two of them. The turn is a file lock: it is right for processes on one machine, not for a network file system. Before an upgrade, a proxy repair or a change from the host terminal, stop the waiting process, and start it again afterwards: the installer restarts one service and expects an answer from it. Do not use this with a Docker deployment that the host agent guards; the agent takes a waiting container for one that does not start.

## Privileges of the deployment user

Electerm Web, its local terminal when enabled and the host task service run as the deployment user. Only after you authorize it does the installer add passwordless stop and start of the one service unit (needed by online updates and by the console repair) and the root helper's fixed operations (the console repair only); both are removed again with the capability that needs them.

When that user can already run every command as root without a password (cloud images often create `/etc/sudoers.d/90-cloud-init-users` with `NOPASSWD:ALL`), the plan says so under **Caution**: anything running as that user is then equivalent to root, and the narrow grants add no isolation. The installer never edits or removes such a rule.

For stronger isolation, remove the passwordless rule and keep sudo with a password for administration, keep `DISABLE_LOCAL_TERMINAL=1` unless you need the local terminal, and enable TOTP. Running Electerm Web as a separate service user is not managed by the installer: it grants its permissions to the user who runs it, so such a layout is a manual deployment that needs its own review.
