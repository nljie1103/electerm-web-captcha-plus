"""Control and probe the systemd unit of a source host."""

import http.client
import ipaddress
import json
import os
import re
import shutil
import subprocess
import time
from pathlib import Path

from . import common, lang, listeners, progress


def sudo_listing_allows(listing, command):
    """Whether a `sudo -ll` listing lets `command` run as root without a password."""
    decision = False
    for entry in re.split(r'^Sudoers entry:', listing, flags=re.M)[1:]:
        fields = {}
        commands = []
        in_commands = False
        for line in entry.splitlines():
            if in_commands and line.startswith(('\t', '        ')) and line.strip():
                commands.append(line.strip())
                continue
            in_commands = False
            key, sep, value = line.strip().partition(':')
            if not sep:
                continue
            if key == 'Commands':
                in_commands = True
            else:
                fields[key] = value.strip()
        runas = [v.strip() for v in fields.get('RunAsUsers', 'root').split(',')]
        if not ({'root', 'ALL'} & set(runas)):
            continue
        for item in commands:
            negated = item.startswith('!')
            if item.lstrip('!') in ('ALL', command):
                options = fields.get('Options', '').replace(',', ' ').split()
                decision = not negated and '!authenticate' in options
    return decision


def unrestricted_sudo():
    """True when this user may run any command as root without a password.

    Decided from the same `sudo -n -ll` listing as SystemdControl.no_password:
    a passwordless rule for ALL (or for a shell) makes every process of this
    user root-equivalent, whatever narrower rules the installer adds. False
    when it cannot be determined: as root, without sudo, or when listing
    needs a password (then no rule is passwordless for ALL either).
    """
    sudo = shutil.which('sudo')
    if os.geteuid() == 0 or not sudo:
        return False
    result = subprocess.run(
        [sudo, '-n', '-ll'],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
        text=True,
        env={**os.environ, 'LC_ALL': 'C'},
    )
    return result.returncode == 0 and any(
        sudo_listing_allows(result.stdout, shell) for shell in ('/bin/sh', '/usr/bin/sh')
    )


def ask_password(sudo):
    """sudo asks on the terminal, and its answers stay visible there."""
    with progress.waiting():
        common.run(sudo, '-v')


# Units whose stop and start this run performed with fresh, noninteractive sudo.
_proven = {}


def proven(unit):
    return {'stop', 'start'} <= _proven.get(unit, set())


class SystemdControl:
    """Authorize only service management, not npm or the installer itself."""

    def __init__(self, unit):
        common.require(
            re.fullmatch(r'[A-Za-z0-9_.@-]+\.service', unit) and not unit.startswith('-'),
            'Specify a systemd .service unit name.',
        )
        self.unit = unit
        self.binary = shutil.which('systemctl')
        common.require(self.binary, 'systemctl not found; stop manually and use --stopped.')
        self.sudo = None
        self.passwordless = False
        if os.geteuid() != 0:
            self.sudo = shutil.which('sudo')
            common.require(self.sudo, 'sudo not found; stop manually and use --stopped.')
            # Some NOPASSWD policies authorize specific commands but reject
            # sudo -v (e.g. verifypw=all). Inspect exact command permissions.
            # Workers run the exact commands with fresh, noninteractive sudo.
            # A human-readable listing is not an execution authorization test.
            self.passwordless = os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') == '1' or all(
                self.no_password(action) for action in ('stop', 'start')
            )
            if not self.passwordless:
                common.require(
                    os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') != '1',
                    'Noninteractive service authorization unavailable; run the installer on the host to authorize updates.',
                )
                ask_password(self.sudo)
            if os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') != '1':
                for action in ('stop', 'start'):
                    common.run(
                        self.sudo, '-n', '-l', '--', self.binary, action, self.unit, capture=True
                    )

    def no_password(self, action):
        """True if sudoers lets this user run exactly `systemctl <action> <unit>` without a password.

        Reads the full `sudo -n -ll` listing, which sudo.ws and sudo-rs both
        print in the same entry format, without a password whenever any entry
        is NOPASSWD (sudo-rs prints no entries for a listing of one command).
        As in sudoers, the last entry matching the command decides. Only
        exact commands and ALL match; anything else counts as not granted,
        so the installer asks rather than guesses.
        """
        result = subprocess.run(
            [self.sudo, '-n', '-ll'],
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            env={**os.environ, 'LC_ALL': 'C'},
        )
        return result.returncode == 0 and sudo_listing_allows(
            result.stdout, f'{self.binary} {action} {self.unit}'
        )

    def command(self, action):
        if self.sudo:
            # Refresh the existing timestamp; ask again only if it expired.
            if (
                not self.passwordless
                and subprocess.run(
                    [self.sudo, '-n', '-v'], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
                ).returncode
            ):
                common.require(
                    os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') != '1',
                    'Service authorization expired',
                )
                ask_password(self.sudo)
            if self.passwordless:
                # Ignore cached credentials, so the restart itself proves the
                # passwordless rule and needs no separate verification restart.
                common.run(self.sudo, '-k', '-n', '--', self.binary, action, self.unit)
                _proven.setdefault(self.unit, set()).add(action)
            else:
                common.run(self.sudo, '-n', '--', self.binary, action, self.unit)
        else:
            common.run(self.binary, action, self.unit)


def span(text):
    """Seconds of a systemd time span such as "1min 30s"; None for infinity
    or anything else."""
    units = {'us': 1e-6, 'ms': 1e-3, 's': 1, 'min': 60, 'h': 3600, 'd': 86400}
    parts = [re.fullmatch(r'([0-9.]+)(us|ms|s|min|h|d)', part) for part in text.split()]
    if not parts or None in parts:
        return None
    return round(sum(float(p.group(1)) * units[p.group(2)] for p in parts))


def slow_stop(unit, destination):
    """The unit's own stop limit in seconds when the service now running will
    use all of it, else None.

    Electerm Web handles SIGTERM without exiting (upstream,
    src/app/widgets/load-widget.js), so systemd waits and then kills it. From
    v0.16.0 on the extension ends the process (runtime/graceful-stop.js); an
    earlier one, or a host without it, is stopped the slow way once more. The
    limit is the administrator's and is not changed.
    """
    if (destination / 'runtime' / 'graceful-stop.js').is_file():
        return None
    try:
        shown = common.run(
            'systemctl', 'show', unit, '-p', 'ActiveState', '-p', 'TimeoutStopUSec', capture=True
        )
    except (OSError, subprocess.SubprocessError):
        return None
    values = dict(line.split('=', 1) for line in shown.splitlines() if '=' in line)
    limit = span(values.get('TimeoutStopUSec', ''))
    return limit if values.get('ActiveState') == 'active' and limit and limit >= 15 else None


def source_listen(host, unit):
    """(address, port, base path) the host is configured to listen on: from its
    running process, else from its .env. '' for the address: every interface,
    which is what the host does without HOST. Reads only these coordinates."""
    code = """const fs=require('node:fs'),u=require('node:util');const p=process.argv[1];const e=fs.existsSync(p)?u.parseEnv(fs.readFileSync(p,'utf8')):{};console.log(JSON.stringify({PORT:e.PORT,BASE_PATH:e.BASE_PATH,HOST:e.HOST}));"""
    env = json.loads(common.run('node', '-e', code, host / '.env', capture=True))
    pid = (
        common.run('systemctl', 'show', unit, '-p', 'MainPID', '--value', capture=True).strip()
        if unit
        else ''
    )
    if pid.isdecimal() and int(pid) > 0:
        try:
            for item in (Path('/proc') / pid / 'environ').read_bytes().split(b'\0'):
                key, sep, value = item.partition(b'=')
                if sep and key in (b'PORT', b'BASE_PATH', b'HOST'):
                    env[key.decode()] = value.decode()
        except OSError:
            pass
    port = int(env.get('PORT') or 5577)
    common.require(1 <= port <= 65535, 'Invalid host listener port')
    base = (env.get('BASE_PATH') or '').strip('/')
    common.require(
        not base or re.fullmatch(r'[A-Za-z0-9._~/-]+', base),
        'Unsupported BASE_PATH for local health probe',
    )
    return env.get('HOST') or '', port, '/' + base if base else ''


def source_probe_config(host, unit):
    """The same for a request from this host. Never an externally supplied URL
    or name: a wildcard and anything that is no address mean the loopback."""
    address, port, base = source_listen(host, unit)
    return probe_address(address, port), port, base


def probe_address(host, port):
    """The address a request from this host uses for a service with HOST=host."""
    try:
        found = ipaddress.ip_address(host)
        return ('::1' if found.version == 6 else '127.0.0.1') if found.is_unspecified else str(found)  # fmt: skip
    except ValueError:
        pass
    # localhost is 127.0.0.1 or ::1, whichever the service got.
    here = [a for a in listeners.accepted(host) if host and ipaddress.ip_address(a).is_loopback]
    seen = {s.address for s in listeners.sockets(port) or ()}
    return next((a for a in here if a in seen), '127.0.0.1')


def check_source_http(unit, config, extension=True):
    """Wait for the running service: its page answers and CAPTCHA Plus refuses
    the console without a session. extension=False, after an uninstall: the
    page answers without CAPTCHA Plus."""
    address, port, base = config

    def get(path):
        conn = http.client.HTTPConnection(address, port, timeout=1.5)
        try:
            conn.request('GET', base + path)
            return conn.getresponse().status
        finally:
            conn.close()

    for _ in range(30):
        progress.tick()
        try:
            if (
                get('/') == 200
                and (get('/captcha-settings/') in (401, 403)) == extension
                and subprocess.run(['systemctl', 'is-active', '--quiet', unit]).returncode == 0
            ):
                print(lang.t('HTTP 启动检查通过。', 'HTTP startup probe passed.'))
                return
        except (OSError, http.client.HTTPException):
            pass
        time.sleep(1)
    raise common.InstallError(
        'Updated service did not pass the local HTTP health check', 'health-check-failed'
    )
