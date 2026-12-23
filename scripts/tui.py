"""The interactive installer menu (install.sh without arguments).

It detects deployments read-only before showing anything, then offers

  1 Install / Upgrade   2 Components   3 Reverse proxy repair
  4 Maintenance & diagnostics   5 Uninstall   0 Exit

Every change is made by install.py, with its single plan and confirmation;
the menu only chooses what to run, shows progress and results, and keeps a
redacted log of each operation. One language at a time (saved), colors
unless NO_COLOR is set or the output is not a terminal.
"""

import argparse
import contextlib
import datetime
import fcntl
import json
import os
import re
import subprocess
import sys
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import provision_updater  # noqa: E402
import quick_install as detect  # noqa: E402
from manager import (  # noqa: E402
    command,
    common,
    compose_registration,
    deploy,
    docker_host,
    overview,
    persistence,
    release,
)
from manager.redaction import redact  # noqa: E402

CONFIG = Path.home() / '.config' / 'electerm-captcha-plus'
STATE = Path.home() / '.local' / 'state' / 'electerm-captcha-plus'
COMPONENTS = ('tianai', 'online_update', 'nginx')


class UI:
    """Terminal output in one language, with optional colors."""

    def __init__(self, tty, lang, color):
        self.tty, self.lang, self.color = tty, lang, color

    def t(self, zh, en):
        return zh if self.lang == 'zh' else en

    def paint(self, code, text):
        return f'\033[{code}m{text}\033[0m' if self.color else text

    def write(self, text=''):
        self.tty.write(text + '\n')
        self.tty.flush()

    def title(self, text):
        self.write('')
        self.write(self.paint('1;36', '== ' + text + ' =='))

    def ok(self, text):
        self.write(self.paint('32', '✓ ' + text))

    def warn(self, text):
        self.write(self.paint('33', '! ' + text))

    def error(self, text):
        self.write(self.paint('31', '✗ ' + text))

    def ask(self, prompt, default=None):
        suffix = f' [{default}]' if default else ''
        self.tty.write(self.paint('1', prompt + suffix + ': '))
        self.tty.flush()
        answer = self.tty.readline()
        if not answer:
            raise EOFError
        return answer.strip() or (default or '')

    def menu(self, title, items, header=()):
        """items: [(key, label)]; returns the chosen key."""
        while True:
            self.title(title)
            for line in header:
                self.write('  ' + line)
            if header:
                self.write('')
            for key, label in items:
                self.write(f'  {self.paint("36", key)}. {label}')
            choice = self.ask(self.t('选择', 'Select'))
            if any(choice == key for key, _ in items):
                return choice
            self.warn(self.t('请输入列表中的编号。', 'Enter one of the listed numbers.'))

    def pause(self):
        with contextlib.suppress(EOFError):
            self.ask(self.t('按回车返回', 'Press Enter to go back'))


class Target:
    """The selected deployment."""

    def __init__(self, kind, path, unit=None, service=None):
        self.kind, self.path, self.unit = kind, Path(path), unit
        self.service = self.project = None
        if kind == 'docker' and service:
            # Recorded by the installer (electerm-captcha): no detection needed.
            self.project = detect.compose_project(self.path)
            self.service = service
        elif kind == 'docker':
            self.project = detect.compose_project(self.path)
            try:
                config = json.loads(
                    common.run(*self.compose_cmd(), 'config', '--format', 'json', capture=True)
                )
                names = [
                    n
                    for n, s in config.get('services', {}).items()
                    if re.fullmatch(
                        r'(?:docker\.io/)?zxdong262/electerm-web(?::[^@ ]+|@sha256:[a-f0-9]+)?',
                        s.get('image', ''),
                    )
                ]
                self.service = names[0] if len(names) == 1 else None
            except (common.InstallError, OSError, ValueError, subprocess.SubprocessError):
                self.service = None

    def compose_cmd(self):
        cmd = ['docker', 'compose', '-f', str(self.path)]
        return cmd + (['-p', self.project] if self.project else [])

    @property
    def destination(self):
        if self.kind == 'docker':
            return (
                self.path.parent
                / ('.captcha-plus-' + (self.service or 'electerm-web'))
                / 'extension'
            )
        return self.path.parent / 'electerm-web-captcha-plus-installed'

    def base(self, action):
        if self.kind == 'docker':
            args = ['docker', action, '--compose-file', str(self.path)]
            if self.service:
                args += ['--service', self.service]
            return args + (['--project-name', self.project] if self.project else [])
        args = ['source', action, '--host', str(self.path)]
        return args + (['--systemd', self.unit] if self.unit else ['--stopped'])

    def installed(self):
        try:
            return deploy.version(self.destination) if deploy.managed(self.destination) else None
        except (OSError, ValueError, KeyError):
            return None

    def state(self):
        try:
            if self.kind == 'docker':
                ids = common.run(*self.compose_cmd(), 'ps', '-a', '-q', capture=True).split()
                if not ids:
                    return 'missing'
                return common.run(
                    'docker', 'inspect', '--format', '{{.State.Status}}', ids[0], capture=True
                ).strip()
            if not self.unit:
                return 'manual'
            result = subprocess.run(
                ['systemctl', 'is-active', self.unit], capture_output=True, text=True
            )
            return result.stdout.strip() or 'unknown'
        except (common.InstallError, OSError, subprocess.SubprocessError):
            return 'unknown'

    def deployment(self):
        return docker_host.Deployment(
            self.path, self.service, self.project or self.path.parent.name
        )

    def components(self):
        """Which optional components are currently set up (read-only)."""
        runtime = self.destination / '.runtime'
        out = {
            'tianai': (runtime / 'tianai-enabled').is_file() or (runtime / 'jre').exists(),
            'online_update': False,
            'nginx': False,
        }
        try:
            if self.kind == 'docker' and self.service:
                from proxy_repair import docker_job

                home = docker_host.home_for(self.path, self.service)
                if os.geteuid() == 0 and docker_host.capabilities_file(home).exists():
                    caps = docker_host.capabilities(home)
                    out['online_update'] = bool(caps['update'])
                out['online_update'] = (
                    out['online_update']
                    or (
                        Path('/etc/systemd/system')
                        / provision_updater.unit_name('docker', self.path.resolve(), self.service)
                    ).exists()
                )
                out['nginx'] = docker_job.helper_for(
                    self.path.resolve(), self.service
                ).parent.exists()
            elif self.kind == 'source' and self.unit:
                from proxy_repair import root_helper

                out['online_update'] = (
                    Path('/etc/systemd/system')
                    / provision_updater.unit_name('source', self.path, self.unit)
                ).exists()
                out['nginx'] = root_helper.helper_for(self.path, self.unit).parent.exists()
        except (common.InstallError, OSError, ValueError, subprocess.SubprocessError):
            pass
        return out


class Menu:
    def __init__(self, ui, options):
        self.ui, self.options = ui, options
        self.target = None

    # Running install.py -------------------------------------------------

    def run(self, args, title, release_tag=None):
        """Run install.sh with args; stream and log its output. True on success.

        From an installed copy (the electerm-captcha command) installs and
        upgrades run the installer of an exact release downloaded for the
        run: release_tag ('latest' or vX.Y.Z), else --version in args, else
        the deployment's installed release.
        """
        ui = self.ui
        if args[1] in ('install', 'upgrade') and not release.checkout_available():
            tag = release_tag
            if '--version' in args:
                tag = args[args.index('--version') + 1]
            if not tag:
                installed = self.target.installed() if self.target else None
                tag = ('v' + installed) if installed else 'latest'
            try:
                if tag == 'latest':
                    tag = release.latest_tag()
                ui.write(ui.t('下载正式版本 ', 'Downloading release ') + tag + ' …')
                with release.checkout(tag) as repo:
                    return self.run_installer(repo, args, title)
            except common.InstallError as exc:
                ui.error(str(exc))
                return False
        return self.run_installer(common.ROOT, args, title)

    def run_installer(self, root, args, title):
        ui = self.ui
        STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
        (STATE / 'logs').mkdir(exist_ok=True, mode=0o700)
        lock = os.open(STATE / 'menu.lock', os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(lock)
            ui.error(
                ui.t(
                    '另一个安装菜单正在执行操作。',
                    'Another installer menu is running an operation.',
                )
            )
            return False
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        log = STATE / 'logs' / f'{stamp}-{args[1]}.log'
        env = {**os.environ, 'CAPTCHA_PLUS_LANG': ui.lang, 'PYTHONUNBUFFERED': '1'}
        if self.options.verbose:
            env['CAPTCHA_PLUS_VERBOSE'] = '1'
        if self.options.debug:
            env['CAPTCHA_PLUS_DEBUG'] = '1'
        ui.title(title)
        ui.write(
            ui.t(
                '进度：先显示完整计划并请求确认一次，确认前不做任何更改。',
                'Progress: the full plan is shown and confirmed once; nothing changes before that.',
            )
        )
        try:
            with open(log, 'w', encoding='utf8') as out:
                os.chmod(log, 0o600)
                out.write('$ install.sh ' + redact(' '.join(args)) + '\n')
                process = subprocess.Popen(
                    ['bash', str(Path(root) / 'install.sh'), *args],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    env=env,
                )
                for line in process.stdout:
                    out.write(redact(line))
                    ui.tty.write(line)
                    ui.tty.flush()
                code = process.wait()
                out.write(f'\nexit {code}\n')
        finally:
            os.close(lock)
        if code == 0:
            ui.ok(ui.t('完成。', 'Done.') + ' ' + ui.t('日志：', 'Log: ') + str(log))
            return True
        ui.error(
            ui.t('未完成（退出码 ', 'Not completed (exit ')
            + str(code)
            + ui.t(
                '）。已执行的更改会自动回滚；详情见日志：',
                '). Changes made are rolled back automatically; see the log: ',
            )
            + str(log)
        )
        return False

    # Deployment selection ---------------------------------------------

    def detect(self):
        ui = self.ui
        recorded = registered_targets()
        chosen = getattr(self.options, 'deployment', None)
        if chosen is not None:
            self.target = chosen
            return True
        found = [('docker', p) for p in detect.compose_candidates()] + [
            ('source', p) for p in detect.source_candidates()
        ]
        # Deployments recorded by the installer, also when detection misses
        # them (Docker stopped, a path outside the usual places).
        found += [
            (kind, path)
            for kind, path, _, _ in recorded
            if (kind, path) not in found and path.exists()
        ]
        # One entry per deployment: a file reached under two names is still
        # one deployment, and several domains in front of one service are
        # shown on that entry (manager/overview.py).
        found = list(dict.fromkeys((k, Path(command.canonical(p))) for k, p in found))
        if len(found) == 1 and any((k, p) == found[0] for k, p, _, _ in recorded):
            kind, path, unit, service = next(r for r in recorded if (r[0], r[1]) == found[0])
            self.target = Target(kind, path, unit, service)
            return True
        if len(found) == 1:
            kind, path = found[0]
        else:
            services = {(r[0], r[1]): (r[2], r[3]) for r in recorded}
            items = [
                (str(i + 1), deployment_label(ui, k, p, *services.get((k, p), (None, None))))
                for i, (k, p) in enumerate(found)
            ]
            items += [
                ('m', ui.t('手动输入路径', 'Enter a path manually')),
                ('n', ui.t('全新 Docker 部署', 'New Docker deployment')),
                ('0', ui.t('退出', 'Exit')),
            ]
            header = (
                [ui.t('检测到多个部署，请选择：', 'Several deployments found; choose one:')]
                if found
                else [ui.t('未检测到部署。', 'No deployment detected.')]
            )
            choice = ui.menu(ui.t('选择部署', 'Choose a deployment'), items, header)
            if choice == '0':
                return False
            if choice == 'n':
                detect.create_new(ui.tty)
                return self.detect()
            if choice == 'm':
                raw = Path(
                    ui.ask(
                        ui.t(
                            'Compose 文件或 Electerm Web 目录',
                            'Compose file or Electerm Web directory',
                        )
                    )
                ).expanduser()
                kind, path = ('docker' if raw.is_file() else 'source'), raw.resolve()
            else:
                kind, path = found[int(choice) - 1]
        match = next((r for r in recorded if (r[0], r[1]) == (kind, path)), None)
        if match:
            self.target = Target(kind, path, match[2], match[3])
            return True
        unit = detect.choose_unit(ui.tty, path) if kind == 'source' else None
        self.target = Target(kind, path, unit)
        return True

    def header(self):
        ui, t = self.ui, self.target
        version = t.installed()
        state = t.state()
        comps = t.components()
        mark = {True: ui.paint('32', ui.t('已启用', 'on')), False: ui.t('未启用', 'off')}
        lines = [
            ui.t('部署：', 'Deployment: ')
            + ('Docker Compose ' if t.kind == 'docker' else ui.t('源码 ', 'Source '))
            + str(t.path),
            *deployment_details(ui, t),
            ui.t('扩展版本：', 'Extension: ')
            + (('v' + version) if version else ui.t('未安装', 'not installed')),
            ui.t('服务状态：', 'Service: ') + state,
            ui.t('组件：', 'Components: ')
            + ' · '.join(f'{self.label(c)} {mark[comps[c]]}' for c in COMPONENTS),
        ]
        if t.kind == 'docker' and os.geteuid() == 0 and t.service and version:
            with contextlib.suppress(
                common.InstallError, OSError, ValueError, subprocess.SubprocessError
            ):
                if t.deployment().registration() in ('base', 'partial'):
                    lines.append(
                        ui.paint(
                            '31',
                            ui.t(
                                '警告：容器正在不带 CAPTCHA Plus 运行，登录只受宿主密码保护；请选择 1 重新注册。',
                                'WARNING: the container runs WITHOUT CAPTCHA Plus (password-only sign-in); choose 1 to re-register.',
                            ),
                        )
                    )
        return lines

    def label(self, component):
        ui = self.ui
        return {
            'tianai': ui.t('Tianai 验证码运行时', 'Tianai CAPTCHA runtime'),
            'online_update': ui.t('在线更新', 'Online update'),
            'nginx': ui.t('Nginx 反向代理管理', 'Nginx reverse proxy management'),
        }[component]

    # Screens ------------------------------------------------------------

    def main(self):
        ui = self.ui
        if not self.detect():
            return
        while True:
            choice = ui.menu(
                'Electerm Web CAPTCHA Plus',
                [
                    ('1', ui.t('安装 / 升级', 'Install / Upgrade')),
                    ('2', ui.t('组件管理', 'Component management')),
                    ('3', ui.t('反向代理修复', 'Reverse proxy repair')),
                    ('4', ui.t('维护与诊断', 'Maintenance & diagnostics')),
                    ('5', ui.t('卸载', 'Uninstall')),
                    ('0', ui.t('退出', 'Exit')),
                ],
                self.header(),
            )
            if choice == '0':
                return
            {
                '1': self.install,
                '2': self.components,
                '3': self.proxy,
                '4': self.maintenance,
                '5': self.uninstall,
            }[choice]()

    def select_components(self, fresh, current):
        """Toggle optional components; returns the selection or None (back)."""
        ui = self.ui
        chosen = {c: True for c in COMPONENTS} if fresh else dict(current)
        while True:
            ui.title(ui.t('选择组件', 'Choose components'))
            for i, c in enumerate(COMPONENTS, 1):
                box = ui.paint('32', '[x]') if chosen[c] else '[ ]'
                ui.write(f'  {ui.paint("36", str(i))}. {box} {self.label(c)}')
            ui.write('')
            ui.write(
                '  '
                + ui.t(
                    '输入编号切换；回车继续；0 返回。',
                    'Enter a number to toggle; Enter to continue; 0 to go back.',
                )
            )
            if not fresh:
                ui.write(
                    '  '
                    + ui.t(
                        '取消勾选不会移除已安装的组件；移除请到“组件管理”。',
                        'Unchecking does not remove an installed component; use Component management.',
                    )
                )
            choice = ui.ask(ui.t('选择', 'Select'), '')
            if choice == '':
                return chosen
            if choice == '0':
                return None
            if choice in ('1', '2', '3'):
                key = COMPONENTS[int(choice) - 1]
                chosen[key] = not chosen[key]

    def install(self):
        ui, t = self.ui, self.target
        installed = t.installed()
        current = t.components()
        chosen = self.select_components(not installed, current)
        if chosen is None:
            return
        if t.kind == 'docker' and chosen['nginx'] and os.geteuid() != 0:
            ui.warn(
                ui.t(
                    'Docker 的 Nginx 反向代理管理需要 root，本次跳过。',
                    'Nginx management for Docker needs root; skipped this time.',
                )
            )
            chosen['nginx'] = False
        steps = install_steps(
            t.kind, t.base('upgrade' if installed else 'install'), chosen, current
        )
        ok = self.run(steps[0], ui.t('安装 / 升级', 'Install / Upgrade'), 'latest')
        if ok and len(steps) > 1:
            ui.write(
                ui.t(
                    '接下来授权后台一键反向代理修复（单独一份计划）。',
                    'Next: authorize the console proxy repair (a separate plan).',
                )
            )
            self.run(steps[1], ui.t('授权反向代理修复', 'Authorize proxy repair'))
        ui.pause()

    def components(self):
        ui, t = self.ui, self.target
        while True:
            comps = t.components()
            state = {True: ui.t('已启用', 'enabled'), False: ui.t('未启用', 'disabled')}
            choice = ui.menu(
                ui.t('组件管理', 'Component management'),
                [
                    ('1', f'{self.label("tianai")} ({state[comps["tianai"]]})'),
                    ('2', f'{self.label("online_update")} ({state[comps["online_update"]]})'),
                    ('3', f'{self.label("nginx")} ({state[comps["nginx"]]})'),
                    ('0', ui.t('返回', 'Back')),
                ],
            )
            if choice == '0':
                return
            if choice == '1':
                sub = ui.menu(
                    self.label('tianai'),
                    [
                        (
                            '1',
                            ui.t(
                                '启用或修复运行时（升级时准备 Java）',
                                'Enable or repair the runtime (prepares Java on upgrade)',
                            ),
                        ),
                        ('0', ui.t('返回', 'Back')),
                    ],
                    [
                        ui.t(
                            '停用：在后台改选其他验证码即可；运行时保留。',
                            'To stop using it, choose another CAPTCHA in the console; the runtime is kept.',
                        )
                    ],
                )
                if sub == '1':
                    self.run(t.base('upgrade') + ['--tianai'], self.label('tianai'))
                    ui.pause()
            elif choice == '2':
                sub = ui.menu(
                    self.label('online_update'),
                    [
                        ('1', ui.t('启用', 'Enable')),
                        (
                            '2',
                            ui.t(
                                '停用（移除宿主服务；不影响反向代理修复）',
                                'Disable (removes the host service; proxy repair is unaffected)',
                            ),
                        ),
                        ('0', ui.t('返回', 'Back')),
                    ],
                )
                if sub == '1':
                    self.run(t.base('upgrade') + ['--online-update'], self.label('online_update'))
                    ui.pause()
                elif sub == '2':
                    self.run(t.base('disable-update'), self.label('online_update'))
                    ui.pause()
            elif choice == '3':
                sub = ui.menu(
                    self.label('nginx'),
                    [
                        ('1', ui.t('授权后台一键修复', 'Authorize the console repair')),
                        ('2', ui.t('撤销（恢复 Nginx 站点）', 'Revoke (restores the Nginx site)')),
                        ('0', ui.t('返回', 'Back')),
                    ],
                )
                if sub in ('1', '2'):
                    self.run(
                        t.base('authorize-repair' if sub == '1' else 'revoke-repair'),
                        self.label('nginx'),
                    )
                    ui.pause()

    def proxy(self):
        ui, t = self.ui, self.target
        while True:
            choice = ui.menu(
                ui.t('反向代理修复', 'Reverse proxy repair'),
                [
                    ('1', ui.t('状态与诊断', 'Status and diagnosis')),
                    (
                        '2',
                        ui.t(
                            '授权后台一键修复（限时、仅一次）',
                            'Authorize the console repair (expiring, single use)',
                        ),
                    ),
                    ('3', ui.t('立即在终端修复', 'Repair now from this terminal')),
                    ('4', ui.t('撤销修复', 'Revoke the repair')),
                    ('5', ui.t('纵深防御建议', 'Defense in depth')),
                    ('0', ui.t('返回', 'Back')),
                ],
            )
            if choice == '0':
                return
            if choice == '1':
                self.run(t.base('status'), ui.t('状态', 'Status'))
            elif choice in ('2', '3', '4'):
                action = {'2': 'authorize-repair', '3': 'repair-ip', '4': 'revoke-repair'}[choice]
                self.run(t.base(action), ui.t('反向代理修复', 'Reverse proxy repair'))
            else:
                self.defense()
            ui.pause()

    def defense(self):
        ui = self.ui
        ui.title(ui.t('纵深防御建议', 'Defense in depth'))
        for zh, en in (
            (
                '只让 Nginx 对外：Electerm 只发布在 127.0.0.1（如 127.0.0.1:5577:5577）。',
                'Only Nginx is public: publish Electerm on 127.0.0.1 only (for example 127.0.0.1:5577:5577).',
            ),
            (
                '使用 CDN 时，源站防火墙只放行 CDN 的回源地址，并启用回源认证（如 Cloudflare Authenticated Origin Pulls）。',
                'Behind a CDN, firewall the origin to the CDN only and require authenticated origin pulls.',
            ),
            (
                '一键修复只信任“容器网关/本机地址 + 私有令牌”，从不信任整个网段或单独的转发头。',
                'The repair trusts only the gateway or loopback address plus a private token, never a subnet or forwarding headers alone.',
            ),
            (
                'CDN 或多层代理链请手动配置，修复器会拒绝无法验证的结构。',
                'Configure CDN or multi-proxy chains manually; the repair refuses layouts it cannot verify.',
            ),
            (
                '白名单只免除验证码和二次验证，账户密码始终需要。',
                'The whitelist skips only CAPTCHA and the second factor; the password is always required.',
            ),
        ):
            ui.write('  - ' + ui.t(zh, en))

    def maintenance(self):
        ui, t = self.ui, self.target
        while True:
            choice = ui.menu(
                ui.t('维护与诊断', 'Maintenance & diagnostics'),
                [
                    ('1', ui.t('健康检查', 'Health check')),
                    ('2', ui.t('查看日志', 'Logs')),
                    ('3', ui.t('备份与回滚', 'Backups and rollback')),
                    (
                        '4',
                        ui.t(
                            '高级诊断（含认证安全检查）',
                            'Advanced diagnostics (with an authentication security check)',
                        ),
                    ),
                    ('5', ui.t('语言 / Language', 'Language / 语言')),
                    ('0', ui.t('返回', 'Back')),
                ],
            )
            if choice == '0':
                return
            if choice == '1':
                self.run(t.base('status'), ui.t('健康检查', 'Health check'))
                ui.pause()
            elif choice == '2':
                self.logs()
            elif choice == '3':
                self.backups()
            elif choice == '4':
                self.diagnostics()
                ui.pause()
            else:
                self.ui.lang = choose_language(self.ui, force=True)

    def logs(self):
        ui, t = self.ui, self.target
        source = ui.menu(
            ui.t('查看日志', 'Logs'),
            [
                ('1', ui.t('安装器操作日志（已脱敏）', 'Installer operation logs (redacted)')),
                ('2', ui.t('Electerm 服务日志', 'Electerm service logs')),
                ('3', ui.t('宿主代理日志', 'Host agent logs')),
                ('0', ui.t('返回', 'Back')),
            ],
        )
        if source == '0':
            return
        mode = ui.menu(
            ui.t('查看方式', 'View'),
            [
                ('1', ui.t('最近 50 行', 'Last 50 lines')),
                ('2', ui.t('最近 200 行', 'Last 200 lines')),
                ('3', ui.t('持续跟踪（Ctrl+C 结束）', 'Follow (Ctrl+C to stop)')),
            ],
        )
        lines = {'1': '50', '2': '200', '3': '50'}[mode]
        follow = mode == '3'
        cmd = log_command(
            t, {'1': 'installer', '2': 'service', '3': 'agent'}[source], lines, follow
        )
        if cmd is None:
            ui.warn(
                ui.t('还没有操作日志。', 'No operation logs yet.')
                if source == '1'
                else ui.t('没有宿主代理服务。', 'No host agent service.')
            )
            ui.pause()
            return
        with contextlib.suppress(KeyboardInterrupt):
            result = subprocess.run(common.root_command(cmd), capture_output=not follow, text=True)
            if not follow:
                ui.write(redact(result.stdout + result.stderr))
        ui.pause()

    def backups(self):
        ui, t = self.ui, self.target
        ui.title(ui.t('备份与回滚', 'Backups and rollback'))
        dest = t.destination
        found = (
            sorted(
                (p for p in dest.parent.glob(dest.name + '-backup-*') if deploy.managed(p)),
                key=lambda p: p.lstat().st_ctime_ns,
                reverse=True,
            )
            if dest.parent.is_dir()
            else []
        )
        for p in found:
            with contextlib.suppress(OSError, ValueError, KeyError):
                ui.write(f'  - v{deploy.version(p)}  {p}')
        if not found:
            ui.write('  ' + ui.t('没有已保留的扩展备份。', 'No retained extension backups.'))
        ui.write(
            '  '
            + ui.t(
                '在线更新前的安全设置备份保存在数据目录的 captcha-plus/update-backups。',
                'Security settings backed up before online updates are in captcha-plus/update-backups of the data directory.',
            )
        )
        tag = ui.ask(
            ui.t(
                '回滚到指定正式版本（v0.9.0 或更新；更早版本请先卸载），回车返回',
                'Roll back to an exact release (v0.9.0 or later; for earlier ones uninstall first); Enter to go back',
            ),
            '',
        )
        if re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', tag):
            self.run(t.base('upgrade') + ['--version', tag], ui.t('回滚', 'Rollback'))
            ui.pause()
        elif tag:
            ui.warn(ui.t('请输入完整版本号。', 'Enter an exact release tag.'))

    def diagnostics(self):
        ui, t = self.ui, self.target
        ui.title(ui.t('高级诊断', 'Advanced diagnostics'))
        for name, cmd in (
            ('Python', [sys.executable, '--version']),
            ('Docker', ['docker', '--version']),
            ('Compose', ['docker', 'compose', 'version']),
            ('systemd', ['systemctl', '--version']),
            ('Nginx', ['nginx', '-v']),
        ):
            try:
                result = subprocess.run(cmd, capture_output=True, text=True, timeout=10)
                ui.write(
                    f'  {name}: '
                    + ((result.stdout or result.stderr).strip().splitlines() or ['-'])[0]
                )
            except (OSError, subprocess.SubprocessError):
                ui.write(f'  {name}: ' + ui.t('未找到', 'not found'))
        ui.title(ui.t('认证安全检查', 'Authentication security check'))
        for level, text in security_check(t, ui):
            {'ok': ui.ok, 'warn': ui.warn, 'error': ui.error}[level](text)

    def uninstall(self):
        ui, t = self.ui, self.target
        ui.title(ui.t('卸载', 'Uninstall'))
        ui.warn(
            ui.t(
                '将注销 CAPTCHA Plus、移除在线更新服务并撤销反向代理修复；Electerm 数据与扩展安全数据库保留。',
                'This unregisters CAPTCHA Plus, removes online update and revokes proxy repair; Electerm data and the security database are kept.',
            )
        )
        if ui.ask(ui.t('输入 UNINSTALL 确认', 'Type UNINSTALL to confirm'), '') != 'UNINSTALL':
            ui.write(ui.t('已取消。', 'Cancelled.'))
            return
        self.run(t.base('uninstall'), ui.t('卸载', 'Uninstall'))
        ui.pause()


def deployment_facts(target):
    """overview.facts of a deployment, or None when nothing could be read."""
    try:
        return overview.facts(target)
    except overview.READ_ERRORS:
        return None


def deployment_label(ui, kind, path, unit=None, service=None):
    """A chooser entry that tells deployments apart (manager/overview.py).

    Falls back to type and path when the deployment cannot be read.
    """
    plain = ('Docker Compose: ' if kind == 'docker' else ui.t('源码部署：', 'Source: ')) + str(path)
    try:
        item = deployment_facts(Target(kind, path, unit, service))
    except overview.READ_ERRORS:
        item = None
    return overview.label(ui, item) if item else plain


def deployment_details(ui, target):
    """Compose project and service or unit, container, backend and domains."""
    item = deployment_facts(target)
    if not item:
        return []
    return [
        line
        for key, line in overview.rows(ui, item)
        if key in ('compose', 'container', 'unit', 'backend', 'domains')
    ]


def registered_targets():
    """(kind, path, unit, service) of the deployments the installer recorded."""
    return [(e['kind'], Path(e['path']), e['unit'], e['service']) for e in command.load()]


def agent_unit(t):
    if t.kind == 'docker' and t.service:
        names = [
            provision_updater.docker_agent_name(t.path.resolve(), t.service),
            provision_updater.unit_name('docker', t.path.resolve(), t.service),
        ]
    elif t.kind == 'source' and t.unit:
        names = [provision_updater.unit_name('source', t.path, t.unit)]
    else:
        names = []
    return next((n for n in names if (Path('/etc/systemd/system') / n).exists()), None)


def log_command(t, source, lines, follow):
    """The read-only command that shows a log: installer, service or agent; None if absent."""
    lines = str(lines)
    if source == 'installer':
        logs = sorted((STATE / 'logs').glob('*.log')) if (STATE / 'logs').is_dir() else []
        if not logs:
            return None
        return ['tail', '-n', lines] + (['-f'] if follow else []) + [str(logs[-1])]
    if source == 'service':
        if t.kind == 'docker':
            return t.compose_cmd() + ['logs', '--tail', lines] + (['-f'] if follow else [])
        return [
            'journalctl',
            '-u',
            t.unit or 'electerm-web.service',
            '-n',
            lines,
            '--no-pager',
        ] + (['-f'] if follow else [])
    unit = agent_unit(t)
    if not unit:
        return None
    return ['journalctl', '-u', unit, '-n', lines, '--no-pager'] + (['-f'] if follow else [])


def install_steps(kind, base, chosen, current):
    """The install.sh runs for a component selection: [install or upgrade(, authorize)].

    Source hosts: web proxy repair needs the online update worker, and is left
    out with --no-web-repair. Docker: online update is the host agent's update
    capability; Nginx management is authorized in a second run (its own plan).
    Unchecking never removes anything.
    """
    args = list(base)
    if chosen['tianai']:
        args.append('--tianai')
    if chosen['online_update'] or (kind == 'source' and chosen['nginx']):
        args.append('--online-update')
    if kind == 'source' and not chosen['nginx']:
        args.append('--no-web-repair')
    steps = [args]
    if kind == 'docker' and chosen['nginx'] and not current['nginx']:
        steps.append([base[0], 'authorize-repair', *base[2:]])
    return steps


def security_check(t, ui):
    """Read-only checks of the sign-in protection; never prints secret values."""
    out = []
    env = {}
    if t.kind == 'docker' and t.service:
        try:
            ids = common.run(*t.compose_cmd(), 'ps', '-q', t.service, capture=True).split()
            info = docker_host.inspect(ids[0]) if ids else {}
            env = docker_host.container_env(info) if info else {}
            if info:
                home = t.path.parent / ('.captcha-plus-' + t.service)
                with contextlib.suppress(OSError, ValueError, common.InstallError):
                    trust = docker_host.parse_trust((home / 'host' / 'proxy-trust.env').read_text())
                    env = {**trust, **env}
                state, _ = compose_registration.status(t.path, home)
                out.append(
                    {
                        'registered': (
                            'ok',
                            ui.t(
                                'CAPTCHA Plus 已写入 Compose 文件：重建后仍会加载。',
                                'CAPTCHA Plus is in the Compose file: recreations keep it.',
                            ),
                        ),
                        'absent': (
                            'error',
                            ui.t(
                                'Compose 文件中没有 CAPTCHA Plus：按它重建的容器不会加载。',
                                'CAPTCHA Plus is not in the Compose file: containers recreated from it run without it.',
                            ),
                        ),
                    }.get(
                        state,
                        (
                            'warn',
                            ui.t(
                                'Compose 文件中 CAPTCHA Plus 的行被修改过。',
                                'The CAPTCHA Plus lines in the Compose file were edited.',
                            ),
                        ),
                    )
                )
                if docker_host.registration(info, home) == 'extension':
                    out.append(
                        (
                            'ok',
                            ui.t('容器已加载 CAPTCHA Plus。', 'The container loads CAPTCHA Plus.'),
                        )
                    )
                else:
                    out.append(
                        (
                            'error',
                            ui.t(
                                '容器未加载 CAPTCHA Plus：登录只受密码保护。',
                                'The container does not load CAPTCHA Plus: password-only sign-in.',
                            ),
                        )
                    )
                with contextlib.suppress(common.InstallError):
                    docker_host.published_port(info, int(env.get('PORT') or 5577))
                    out.append(
                        ('ok', ui.t('只在 127.0.0.1 发布端口。', 'Published on 127.0.0.1 only.'))
                    )
                if not any(level == 'ok' and '127.0.0.1' in text for level, text in out):
                    out.append(
                        (
                            'warn',
                            ui.t(
                                '端口没有只发布在 127.0.0.1：访客可能绕过 Nginx。',
                                'The port is not published on 127.0.0.1 only: visitors may bypass Nginx.',
                            ),
                        )
                    )
        except (common.InstallError, OSError, ValueError, IndexError, subprocess.SubprocessError):
            out.append(
                (
                    'warn',
                    ui.t(
                        '无法读取容器（需要 root 或 docker 组）。',
                        'Cannot inspect the container (needs root or the docker group).',
                    ),
                )
            )
    elif t.kind == 'source':
        with contextlib.suppress(OSError, ValueError):
            from proxy_repair import env_file

            env = env_file.parse_env((t.path / '.env').read_text())
        if t.unit:
            with contextlib.suppress(OSError, common.InstallError):
                guarded = persistence.state(t.unit, t.path, t.destination) == 'current'
                out.append(
                    (
                        'ok' if guarded else 'warn',
                        ui.t(
                            '启动检查已安装：每次启动前恢复注册，没有 CAPTCHA Plus 不会启动。',
                            'Startup guard installed: every start restores the registration and needs CAPTCHA Plus.',
                        )
                        if guarded
                        else ui.t(
                            '没有启动检查：请在终端运行一次安装 / 升级。',
                            'No startup guard: run Install / Upgrade once in a terminal.',
                        ),
                    )
                )
    if env:
        auth = env.get('ENABLE_AUTH') in ('1', 'true')
        out.append(
            (
                'ok' if auth else 'error',
                ui.t('ENABLE_AUTH 已开启。', 'ENABLE_AUTH is on.')
                if auth
                else ui.t('ENABLE_AUTH 未开启。', 'ENABLE_AUTH is off.'),
            )
        )
        source = env.get('PLUS_LOGIN_IP_SOURCE', 'disabled') or 'disabled'
        token = bool(env.get('PLUS_TRUSTED_PROXY_TOKEN'))
        proxies = [p for p in (env.get('PLUS_TRUSTED_PROXY_IPS') or '').split(',') if p]
        if source == 'trusted-proxy':
            out.append(
                (
                    'ok' if token else 'warn',
                    ui.t('可信代理带私有令牌。', 'The trusted proxy carries a private token.')
                    if token
                    else ui.t(
                        '可信代理没有私有令牌：本机任何进程都可伪造来源 IP。',
                        'The trusted proxy has no private token: any local process can forge the client IP.',
                    ),
                )
            )
            if any('/' in p for p in proxies):
                out.append(
                    ('error', ui.t('可信代理不能是网段。', 'Trusted proxies must not be networks.'))
                )
        elif source == 'direct':
            out.append(
                (
                    'ok',
                    ui.t(
                        '直连模式：本机/网关地址不会被当作访客。',
                        'Direct mode: loopback or gateway peers are never taken for visitors.',
                    ),
                )
            )
        else:
            out.append(
                (
                    'ok',
                    ui.t(
                        '未启用可信 IP 来源：所有访客都需要验证码。',
                        'No trusted IP source: every visitor gets the CAPTCHA.',
                    ),
                )
            )
    return out


def load_config():
    try:
        return json.loads((CONFIG / 'menu.json').read_text())
    except (OSError, ValueError):
        return {}


def save_config(data):
    CONFIG.mkdir(parents=True, exist_ok=True, mode=0o700)
    (CONFIG / 'menu.json').write_text(json.dumps(data))


def choose_language(ui, force=False):
    config = load_config()
    if not force and config.get('lang') in ('zh', 'en'):
        return config['lang']
    ui.write('')
    ui.write('  1. 中文')
    ui.write('  2. English')
    ui.tty.write('语言 / Language [1]: ')
    ui.tty.flush()
    answer = ui.tty.readline().strip()
    lang = 'en' if answer == '2' else 'zh'
    save_config({**config, 'lang': lang})
    return lang


def main(argv=None, target=None):
    """The menu; target: a Target chosen by the electerm-captcha command."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--lang', choices=['zh', 'en'])
    parser.add_argument('--no-color', action='store_true')
    parser.add_argument(
        '--verbose', action='store_true', help='show the commands the installer runs'
    )
    parser.add_argument('--debug', action='store_true', help='show full error details')
    options = parser.parse_args(argv)
    options.deployment = target
    try:
        with open('/dev/tty', encoding='utf-8') as reader, open(
            '/dev/tty', 'w', encoding='utf-8', buffering=1
        ) as writer:

            class Terminal:
                readline = reader.readline
                write = writer.write
                flush = writer.flush

            color = (
                not options.no_color
                and not os.environ.get('NO_COLOR')
                and os.environ.get('TERM') != 'dumb'
                and writer.isatty()
            )
            ui = UI(Terminal(), 'zh', color)
            if options.lang:
                save_config({**load_config(), 'lang': options.lang})
            ui.lang = options.lang or choose_language(ui)
            Menu(ui, options).main()
    except (EOFError, KeyboardInterrupt):
        print()
        return 0
    except OSError as exc:
        print(
            'Installer menu needs a terminal ('
            + str(exc)
            + '). For unattended use run install.sh with explicit arguments, e.g. install.sh docker upgrade --compose-file FILE --yes',
            file=sys.stderr,
        )
        return 1
    except (common.InstallError, subprocess.CalledProcessError, ValueError) as exc:
        print('Installer menu:', exc, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
