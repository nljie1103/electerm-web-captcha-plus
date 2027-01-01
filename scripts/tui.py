"""The terminal management center (install.sh without arguments, electerm-captcha).

It finds the deployment, shows its real state (manager/status.py) and offers

  1 Install or upgrade           4 Backup and recovery
  2 Component management         5 Uninstallation
  3 Service maintenance and      6 Language settings
    diagnostics                  0 Exit

with 0 as the way back in every submenu. Every change is made by install.py,
with its single plan, its single confirmation and its verified result; the
menu only chooses what to run and keeps a redacted log of each operation.
Security policies (CAPTCHA providers, MFA, allowlist, rate limits) belong to
the web security console and are only shown here.

One language at a time (saved), colors unless NO_COLOR is set or the output
is not a terminal.
"""

import argparse
import contextlib
import datetime
import fcntl
import json
import os
import subprocess
import sys
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import quick_install as detect  # noqa: E402
from manager import (  # noqa: E402
    backups,
    common,
    components,
    deploy,
    health,
    inventory,
    limits_status,
    logs,
    messages,
    overview,
    preflight,
    release,
    status,
)
from manager.redaction import redact  # noqa: E402
from manager.target import READ_ERRORS, Target  # noqa: E402

CONFIG = Path.home() / '.config' / 'electerm-captcha-plus'
STATE = Path.home() / '.local' / 'state' / 'electerm-captcha-plus'
COMPONENTS = components.COMPONENTS
RULE = '─' * 40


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
        colon = '：' if self.lang == 'zh' else ': '
        self.tty.write(self.paint('1', prompt + suffix + colon))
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
                self.write(line)
            if header:
                self.write(RULE)
            for key, label in items:
                self.write(f'{self.paint("36", key)}. {label}')
            choice = ''
            while not choice:
                # Enter alone chooses nothing: often it was meant for the
                # screen before. It is no wrong choice to complain about.
                choice = self.ask(self.t('请选择', 'Select'))
            if any(choice == key for key, _ in items):
                return choice
            self.invalid()

    def invalid(self):
        self.warn(
            self.t(
                '无效的输入，请输入列表中的编号。',
                'Not a valid choice; enter one of the listed numbers.',
            )
        )

    def pause(self):
        with contextlib.suppress(EOFError):
            self.ask(self.t('按回车键返回', 'Press Enter to go back'))


class Menu:
    def __init__(self, ui, options):
        self.ui, self.options = ui, options
        # One deployment for the whole session, chosen before the main menu,
        # and what was last seen of it.
        self.target = self.state = None

    # Running install.py -------------------------------------------------

    def run(self, args, title, release_tag=None):
        """Run install.sh with args; stream and log its output. True unless it
        failed or was cancelled (a partial success is reported as such).

        Installs, upgrades and new deployments stage a release from a Git
        checkout. From an installed copy (the electerm-captcha command) that
        is the exact, signature-verified release_tag, downloaded for the run;
        a checkout (bootstrap.sh) uses itself unless a newer one was asked for.
        """
        ui = self.ui
        if args[1] not in ('install', 'upgrade', 'create'):
            return self.run_installer(common.ROOT, args, title)
        tag = release_tag
        if not tag and '--version' in args:
            tag = args[args.index('--version') + 1]
        if release.checkout_available() and tag in (None, own_version()):
            return self.run_installer(common.ROOT, args, title)
        if not tag:
            installed = self.target.installed() if self.target else None
            tag = ('v' + installed) if installed else 'latest'
        try:
            if tag == 'latest':
                tag = release.latest_tag()
            ui.write(ui.t('下载并校验正式版本 ', 'Downloading and verifying release ') + tag + ' …')
            with release.checkout(tag) as repo:
                return self.run_installer(repo, args, title)
        except common.InstallError as exc:
            ui.error(messages.text(exc, ui.lang))
            return False

    def run_installer(self, root, args, title):
        ui = self.ui
        folder = STATE / 'logs'
        STATE.mkdir(parents=True, exist_ok=True, mode=0o700)
        folder.mkdir(exist_ok=True, mode=0o700)
        lock = os.open(STATE / 'menu.lock', os.O_CREAT | os.O_RDWR, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            os.close(lock)
            ui.error(
                ui.t(
                    '另一个管理菜单正在执行操作。',
                    'Another management menu is running an operation.',
                )
            )
            return False
        stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
        log = folder / f'{stamp}-{args[1]}.log'
        outcome = folder / f'.{stamp}-{os.getpid()}.result'
        env = {
            **os.environ,
            'CAPTCHA_PLUS_LANG': ui.lang,
            'PYTHONUNBUFFERED': '1',
            'CAPTCHA_PLUS_LOG': str(log),
            # Both write at its end: the installer what its programs print.
            'CAPTCHA_PLUS_LOG_APPEND': '1',
            'CAPTCHA_PLUS_RESULT': str(outcome),
        }
        if self.options.verbose:
            env['CAPTCHA_PLUS_VERBOSE'] = '1'
        if self.options.debug:
            env['CAPTCHA_PLUS_DEBUG'] = '1'
        ui.title(title)
        try:
            with open(log, 'a', encoding='utf8', buffering=1) as out:
                os.chmod(log, 0o600)
                out.write('$ install.sh ' + redact(' '.join(args)) + '\n')
                process = subprocess.Popen(
                    ['bash', str(Path(root) / 'install.sh'), *args],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    errors='replace',
                    env=env,
                )
                self.follow(process, out)
                code = process.wait()
                out.write(f'\nexit {code}\n')
            return self.judge(args, code, outcome, log)
        finally:
            outcome.unlink(missing_ok=True)
            os.close(lock)

    def follow(self, process, out):
        """Copy the installer's output. Ctrl+C reaches the installer too, which
        rolls back and says so: keep reading until it is done."""
        while True:
            try:
                for line in process.stdout:
                    line = redact(line)
                    out.write(line)
                    self.ui.tty.write(line)
                    self.ui.tty.flush()
                return
            except KeyboardInterrupt:
                # The terminal shows ^C where the cursor was, often in a question.
                self.ui.tty.write('\n')
                self.ui.warn(
                    self.ui.t(
                        '已收到中断，正在等待安装器停止；已开始的更改会回滚……',
                        'Interrupted; waiting for the installer to stop. What it had begun is rolled back...',
                    )
                )

    def judge(self, args, code, outcome, log):
        """The operation's own verified result; never the exit status alone."""
        ui = self.ui
        try:
            result = json.loads(outcome.read_text(encoding='utf8'))['status']
        except (OSError, ValueError, KeyError, TypeError):
            result = None
        if result is None:
            # An installer of an earlier release reports only its exit status:
            # look at the deployment instead of believing it.
            result = 'success' if code == 0 and self.confirmed(args) else 'failed'
            if result == 'failed':
                ui.error(
                    ui.t(
                        f'操作没有确认成功（退出码 {code}）。',
                        f'The operation could not be confirmed (exit {code}).',
                    )
                )
        if result in ('success', 'partial'):
            return True
        if result == 'failed':
            ui.write(ui.t('详情见操作日志：', 'See the operation log for details: ') + str(log))
        return False

    def confirmed(self, args):
        if not self.target or args[1] not in ('install', 'upgrade'):
            return True
        if '--version' in args:
            wanted = args[args.index('--version') + 1]
            if 'v' + str(self.target.installed()) != wanted:
                return False
        return self.target.answers() == 'loaded'

    # Deployment selection ---------------------------------------------

    def detect(self):
        """Choose the deployment once, before the main menu: the only one is
        taken as it is, several are one numbered list of actual instances
        (manager/inventory.py), with what tells them apart."""
        ui = self.ui
        chosen = getattr(self.options, 'deployment', None)
        if chosen is not None:
            self.target = chosen
            return True
        while True:
            entries, gone = inventory.listed()
            if len(entries) == 1:
                return self.take(entries[0])
            header = [
                ui.t('检测到多个部署，请选择：', 'Several deployments found; choose one:')
                if entries
                else ui.t('未检测到部署。', 'No deployment detected.'),
                *(gone_text(ui, entry) for entry in gone),
            ]
            choice = ui.menu(
                ui.t('选择部署', 'Choose a deployment'),
                [
                    *chooser(ui, entries),
                    ('m', ui.t('手动输入路径', 'Enter a path manually')),
                    ('n', ui.t('全新 Docker 部署', 'New Docker deployment')),
                    ('0', ui.t('退出', 'Exit')),
                ],
                header,
            )
            if choice == '0':
                return False
            if choice == 'n':
                self.create()
                continue
            entry = self.typed() if choice == 'm' else entries[int(choice) - 1]
            if entry:
                return self.take(entry)

    def typed(self):
        """The deployment of a path typed by the administrator, or None (told)."""
        ui = self.ui
        text = ui.ask(
            ui.t('Compose 文件或 Electerm Web 目录', 'Compose file or Electerm Web directory')
        )
        if inventory.blank(text):
            # Never the directory the command was started in: back to the list.
            ui.error(
                ui.t('没有输入路径，未选择部署。', 'No path was entered; no deployment is chosen.')
            )
            return None
        path = Path(text).expanduser()
        if not path.exists():
            ui.error(ui.t('路径不存在：', 'No such path: ') + str(path))
            return None
        found = inventory.at('docker' if path.is_file() else 'source', path)
        if len(found) == 1:
            return found[0]
        choice = ui.menu(
            ui.t('选择部署', 'Choose a deployment'),
            [*chooser(ui, found), ('0', ui.t('返回', 'Back'))],
            [ui.t('此路径有多个部署，请选择：', 'This path has several deployments; choose one:')],
        )
        return None if choice == '0' else found[int(choice) - 1]

    def take(self, entry):
        unit = entry.unit
        if entry.kind == 'source' and not unit and not entry.recorded:
            unit = detect.choose_unit(self.ui.tty, entry.path)
        self.target = Target(entry.kind, entry.path, unit or None, entry.service)
        return True

    def look(self):
        """Read the current deployment again."""
        self.state = status.collect(self.target)
        return self.state

    def submenu(self, title, items, header=()):
        """A screen about the current deployment, which its first line names."""
        return self.ui.menu(title, items, [self.here(), *header])

    def here(self):
        return overview.short(self.ui, self.state or self.look())

    def create(self):
        """A new Docker deployment: a few facts, the same component screen, one plan."""
        ui = self.ui
        ui.title(ui.t('全新 Docker 部署', 'New Docker Deployment'))
        directory = ui.ask(
            ui.t('新部署目录', 'New deployment directory'),
            str(Path.home() / 'electerm-captcha-deploy'),
        )
        port = ui.ask(ui.t('本地监听端口', 'Local port'), '8082')
        origin = ui.ask(
            ui.t(
                'HTTPS 登录域名，建议只用一个，例如 https://login.example.com（没有则直接回车）',
                'HTTPS login address, one is recommended, e.g. https://login.example.com (Enter if there is none)',
            ),
            '',
        )
        tag = self.install_version()
        if tag is None:
            return False
        chosen = components.choose(ui, tag, Path(directory).expanduser().absolute())
        if chosen is components.BACK:
            return False
        args = ['docker', 'create', '--directory', directory, '--port', port]
        args += ['--origin', origin] if origin else []
        ok = self.run(
            args + components.flags(chosen), ui.t('全新 Docker 部署', 'New Docker Deployment'), tag
        )
        ui.pause()
        return ok

    # The main menu ------------------------------------------------------

    def header(self, state=None):
        """The status block, also printed by `electerm-captcha status`."""
        return status.lines(self.ui, state or self.look())

    def main(self):
        ui = self.ui
        if not self.detect():
            return
        while True:
            if not inventory.exists(self.target.path):
                # Never another one in its place: the next start chooses anew.
                ui.error(
                    ui.t('当前部署已不存在：', 'The current deployment no longer exists: ')
                    + str(self.target.path)
                )
                return
            state = self.look()
            installed = state['version']
            notes = [ui.paint('31', line) for line in status.warnings(ui, state)]
            choice = ui.menu(
                'Electerm Web CAPTCHA Plus',
                [
                    (
                        '1',
                        ui.t('升级 CAPTCHA Plus', 'Upgrade CAPTCHA Plus')
                        if installed
                        else ui.t('安装 CAPTCHA Plus', 'Install CAPTCHA Plus'),
                    ),
                    ('2', ui.t('组件管理', 'Component Management')),
                    ('3', ui.t('服务维护与诊断', 'Service Maintenance and Diagnostics')),
                    ('4', ui.t('备份与恢复', 'Backup and Recovery')),
                    ('5', ui.t('卸载', 'Uninstallation')),
                    ('6', ui.t('语言设置', 'Language Settings')),
                    ('0', ui.t('退出', 'Exit')),
                ],
                [
                    ui.t('终端管理中心', 'Terminal Management Center') + ' · ' + own_version(),
                    RULE,
                    *self.header(state),
                    *notes,
                ],
            )
            if choice == '0':
                return
            if choice == '1':
                (self.upgrade if installed else self.install)(*([state] if installed else []))
            elif choice == '5':
                if self.uninstall(state):
                    return
            else:
                {
                    '2': self.components,
                    '3': self.maintenance,
                    '4': self.backups,
                    '6': self.language,
                }[choice]()

    # Installation and upgrade ---------------------------------------------

    def install_version(self):
        """The release a first installation gets, or None (told) when unknown."""
        if release.checkout_available():
            return own_version()
        try:
            return release.latest_tag()
        except common.InstallError as exc:
            self.ui.error(messages.text(exc, self.ui.lang))
            return None

    def install(self):
        """Components, then one plan with every permission, then one result."""
        ui, t = self.ui, self.target
        tag = self.install_version()
        if tag is None:
            ui.pause()
            return
        chosen = components.choose(ui, tag, t.destination)
        if chosen is components.BACK:
            return
        args = t.base('install') + components.flags(chosen)
        self.run(args, ui.t('安装 CAPTCHA Plus', 'Install CAPTCHA Plus'), tag)
        ui.pause()

    def upgrade(self, state):
        """To the newest release; components and permissions stay as they are."""
        ui, t = self.ui, self.target
        installed = 'v' + state['version']
        own = own_version() if release.checkout_available() else None
        tag = own
        try:
            latest = release.latest_tag()
            if own is None or release.newer(latest, own):
                tag = latest
        except common.InstallError as exc:
            if own is None:
                ui.error(messages.text(exc, ui.lang))
                ui.pause()
                return
            ui.warn(messages.text(exc, ui.lang))
        broken = state['extension'] == 'not-loaded' or state.get('registration') in (
            'base',
            'partial',
        )
        if not release.newer(tag, installed):
            if not broken:
                ui.ok(ui.t('已是最新正式版本：', 'Already the latest release: ') + installed)
                ui.pause()
                return
            # Not an upgrade: the same release is registered again.
            tag = installed
        self.run(t.base('upgrade'), ui.t('升级 CAPTCHA Plus', 'Upgrade CAPTCHA Plus'), tag)
        ui.pause()

    def needs_installation(self):
        """True (told) while there is nothing here to manage yet."""
        if self.target.registered():
            return False
        self.ui.warn(
            self.ui.t(
                '此部署还没有安装 CAPTCHA Plus，请先在主菜单选择 1 安装。',
                'CAPTCHA Plus is not installed in this deployment; choose 1 in the main menu first.',
            )
        )
        self.ui.pause()
        return True

    # Components --------------------------------------------------------------

    def components(self):
        ui = self.ui
        while not self.needs_installation():
            state = self.look()
            host = {'absent': None}.get(state['host_service'], state['host_service'])
            names, recorded = state['domains'], state.get('recorded_domains') or ()
            choice = self.submenu(
                ui.t('组件管理', 'Component Management'),
                [
                    (
                        '1',
                        ui.t(*components.NAMES['tianai'])
                        + '\n   '
                        + status.tianai_text(ui, state['tianai']),
                    ),
                    (
                        '2',
                        ui.t('在线更新', 'Online Update')
                        + '\n   '
                        + status.shown(ui, state['update'])
                        + ui.t(' / 宿主服务：', ' / Host Service: ')
                        + (status.shown(ui, host) if host else status.shown(ui, 'not-installed')),
                    ),
                    (
                        '3',
                        ui.t('Nginx 反向代理管理', 'Nginx Reverse Proxy Management')
                        + '\n   '
                        + ui.t('修复器：', 'Repair Helper: ')
                        + status.shown(ui, state['helper'])
                        + '\n   '
                        + ui.t('网页修复授权：', 'Web Repair Authorization: ')
                        + status.repair_text(ui, state)
                        + '\n   '
                        + ui.t('真实访客 IP：', 'Real Client IP: ')
                        + status.real_ip_text(ui, state)
                        + '\n   '
                        + ui.t('登录域名：', 'Sign-in Domains: ')
                        + (
                            str(len(names))
                            if names is not None
                            else f'{len(recorded)}' + ui.t('（记录）', ' (recorded)')
                            if recorded
                            else ui.t('未知', 'Unknown')
                        ),
                    ),
                    ('0', ui.t('返回', 'Back')),
                ],
            )
            if choice == '0':
                return
            {'1': self.tianai, '2': self.online_update, '3': self.nginx}[choice]()

    def tianai(self):
        """Whether the runtime can be used where the deployment is comes
        first: only then its files, its state and a repair mean anything."""
        ui, t = self.ui, self.target
        title = ui.t(*components.NAMES['tianai'])
        while True:
            place = components.place(t.destination)
            if place['state'] != 'supported':
                if not self.tianai_unusable(title, place):
                    return
                continue
            ui.write(ui.t('正在核对运行时文件……', 'Checking the runtime files...'))
            state = self.look()
            deep = components.local_state(t.destination, deep=True, record=place)
            # A part of the extension itself: no other Java puts it right, so
            # the runtime alone is not offered (components.SERVICE_REMEDY).
            fault = components.service_fault(t.destination)
            integrity = {'installed': 'verified'}.get(deep, deep)
            summary = t.settings_summary() or {}
            choice = self.submenu(
                title,
                [
                    *([] if fault else [('1', ui.t('安装或修复', 'Install or Repair'))]),
                    ('2', ui.t('卸载运行时', 'Uninstall Runtime')),
                    ('0', ui.t('返回', 'Back')),
                ],
                [
                    ui.t('安装状态：', 'Installation: ')
                    + status.shown(ui, 'not-installed' if deep == 'absent' else 'installed'),
                    *(
                        []
                        if deep == 'absent'
                        else [
                            ui.t('完整性：', 'Integrity: ') + status.shown(ui, integrity),
                            ui.t('运行状态：', 'Runtime: ') + status.shown(ui, state['tianai']),
                            ui.t('空闲休眠：', 'Idle Sleep: ') + self.idle_text(summary),
                        ]
                        if not fault
                        else [ui.t('完整性：', 'Integrity: ') + status.shown(ui, integrity)]
                    ),
                    *(
                        ui.paint('31', ui.t(*line))
                        for line in (components.service_text(fault) if fault else ())
                    ),
                    *self.external_tianai(summary),
                ],
            )
            if choice == '0':
                return
            if choice == '1':
                # The runtime alone: missing or damaged files are replaced from
                # the verified archive, the extension stays as it is.
                self.run(
                    t.base('install-tianai'),
                    title + ' · ' + ui.t('安装或修复', 'Install or Repair'),
                )
            elif deep == 'absent':
                ui.warn(ui.t('没有安装天爱运行时。', 'The Tianai runtime is not installed.'))
            else:
                self.run(
                    t.base('remove-tianai'),
                    title + ' · ' + ui.t('卸载运行时', 'Uninstall Runtime'),
                )
            ui.pause()

    def idle_text(self, summary):
        ui, tianai = self.ui, summary.get('tianai') or {}
        sleep, minutes = tianai.get('sleep'), tianai.get('idleMinutes')
        if sleep is None:
            return ui.t('未知', 'Unknown')
        if not sleep:
            return ui.t('已关闭，保持运行', 'Off, kept running')
        return ui.t('已启用', 'Enabled') + (
            ui.t(f'（{minutes} 分钟）', f' ({minutes} minutes)') if minutes else ''
        )

    def external_tianai(self, summary):
        """A Tianai service of its own elsewhere has nothing to do with the
        runtime on this disk."""
        if not (summary.get('tianai') or {}).get('external'):
            return []
        return [
            self.ui.t(
                '外部天爱服务：已配置，登录使用外部服务，不使用此处的运行时。',
                'External Tianai service: configured; sign-in uses it, not the runtime here.',
            )
        ]

    def tianai_unusable(self, title, place):
        """Why there is nothing to install or repair here, and the way back.
        True when the screen is to be shown again."""
        ui, t = self.ui, self.target
        summary = t.settings_summary() or {}
        tianai = summary.get('tianai') or {}
        required = 'tianai' in ((summary.get('captcha') or {}).get('types') or ())
        files = components.runtime_files(t.destination)
        header = [ui.t(*line) for line in components.unsupported_text(place)]
        if files:
            header.append(
                ui.t(
                    '磁盘上有未使用的运行时文件，不影响使用，可用 2 删除。',
                    'There are unused runtime files on the disk; they do no harm and 2 removes them.',
                )
            )
        header += self.external_tianai(summary)
        if required and not tianai.get('external'):
            header.append(
                ui.paint(
                    '31',
                    ui.t(
                        '注意：当前登录要求内置天爱，登录可能无法完成。请在安全控制台改用其他验证码；无法登录时，'
                        '在宿主机运行 electerm-captcha recover-captcha。',
                        'Attention: sign-in requires the built-in Tianai, so it may not be possible to sign in. Choose '
                        'another CAPTCHA in the security console; if nobody can sign in, run electerm-captcha '
                        'recover-captcha on this host.',
                    ),
                )
            )
        choice = self.submenu(
            title,
            [
                *([('2', ui.t('卸载运行时', 'Uninstall Runtime'))] if files else []),
                ('0', ui.t('返回', 'Back')),
            ],
            header,
        )
        if choice == '0':
            return False
        self.run(t.base('remove-tianai'), title + ' · ' + ui.t('卸载运行时', 'Uninstall Runtime'))
        ui.pause()
        return True

    def online_update(self):
        ui, t = self.ui, self.target
        title = ui.t('在线更新', 'Online Update')
        while True:
            now = status.permissions(t)
            choice = self.submenu(
                title,
                [
                    ('1', ui.t('启用或修复授权', 'Enable or Repair Authorization')),
                    ('2', ui.t('停用并撤销授权', 'Disable and Revoke Authorization')),
                    ('0', ui.t('返回', 'Back')),
                ],
                [
                    ui.t('授权状态：', 'Authorization: ') + status.shown(ui, now['update']),
                    ui.t('宿主任务服务：', 'Host Task Service: ')
                    + (
                        status.shown(ui, 'not-installed')
                        if now['host_service'] == 'absent'
                        else status.shown(ui, now['host_service'])
                    ),
                    ui.t('发布签名校验：', 'Release Signature Verification: ')
                    + ui.t('已启用', 'Enabled'),
                    ui.t('授权方式：', 'Mechanism: ') + self.mechanism('update'),
                ],
            )
            if choice == '0':
                return
            action = {'1': 'authorize-update', '2': 'disable-update'}[choice]
            self.run(t.base(action), title)
            ui.pause()

    def mechanism(self, capability):
        """How this deployment type really grants it."""
        ui, t = self.ui, self.target
        if t.kind == 'source':
            return {
                'update': ui.t(
                    '以部署用户运行的任务服务，sudo 仅允许启停本服务',
                    'a task service running as the deployment user; sudo allows only stopping and starting this service',
                ),
                'repair': ui.t(
                    '任务服务 + root 修复器的 sudo 固定操作，直到撤销前有效',
                    'the task service plus fixed operations of a root helper through sudo, valid until revoked',
                ),
            }[capability]
        return {
            'update': ui.t(
                'root 宿主代理的独立权限，只更新此部署',
                'a separate permission of the root host agent, for this deployment only',
            ),
            'repair': ui.t(
                'root 宿主代理的一次性授权，默认 24 小时内有效',
                'a single-use grant of the root host agent, valid for 24 hours by default',
            ),
        }[capability]

    def nginx(self):
        ui, t = self.ui, self.target
        title = ui.t('Nginx 反向代理管理', 'Nginx Reverse Proxy Management')
        actions = {
            '1': ('verify-proxy', '检测与验证', 'Detect and Verify'),
            '2': (
                'authorize-repair',
                '授权在网页中修复（仅授权）',
                'Authorize Repair in the Web Console (permission only)',
            ),
            '3': ('repair-ip', '在终端立即修复', 'Repair Now from the Terminal'),
            '4': ('revoke-web-repair', '撤销网页修复授权', 'Revoke Web Repair Authorization'),
            '5': ('revoke-repair', '恢复原始代理配置', 'Restore Original Proxy Configuration'),
        }
        while True:
            state = self.look()
            choice = self.submenu(
                title,
                [(key, ui.t(zh, en)) for key, (_, zh, en) in actions.items()]
                + [('0', ui.t('返回', 'Back'))],
                [
                    # Names, not deployments: they all lead to this one.
                    ui.t('登录域名：', 'Sign-in Domains: ')
                    + overview.domains_text(ui, state, '0', counted=True),
                    *(
                        [
                            ui.t('Nginx 站点文件：', 'Nginx Site Files: ')
                            + str(len(state['site_files']))
                            + ui.t(' 个', '')
                        ]
                        if state.get('site_files')
                        else []
                    ),
                    ui.t('修复器：', 'Repair Helper: ') + status.shown(ui, state['helper']),
                    ui.t('网页修复授权：', 'Web Repair Authorization: ')
                    + status.repair_text(ui, state),
                    ui.t('授权方式：', 'Mechanism: ') + self.mechanism('repair'),
                    ui.t('上次修复：', 'Last Repair: ') + status.last_repair_text(ui, state),
                    ui.t('真实访客 IP：', 'Real Client IP: ') + status.real_ip_text(ui, state),
                ],
            )
            if choice == '0':
                return
            if t.kind == 'docker' and os.geteuid() != 0:
                ui.warn(
                    ui.t(
                        'Docker 部署的 Nginx 管理需要 root，请用 sudo electerm-captcha 运行。',
                        'Nginx management of a Docker deployment needs root; run sudo electerm-captcha.',
                    )
                )
            elif t.kind == 'source' and not t.unit:
                ui.warn(
                    ui.t(
                        'Nginx 管理需要由 systemd 管理的服务。',
                        'Nginx management needs a service managed by systemd.',
                    )
                )
            else:
                action, zh, en = actions[choice]
                self.run(t.base(action), ui.t(zh, en))
            ui.pause()

    # Maintenance -----------------------------------------------------------------

    def maintenance(self):
        ui, t = self.ui, self.target
        while True:
            choice = self.submenu(
                ui.t('服务维护与诊断', 'Service Maintenance and Diagnostics'),
                [
                    ('1', ui.t('全面健康与安全检查', 'Comprehensive Health and Security Check')),
                    ('2', ui.t('重启服务', 'Restart Service')),
                    ('3', ui.t('查看限流与资源保护', 'View Rate Limits and Resource Protection')),
                    ('4', ui.t('查看日志', 'View Logs')),
                    ('0', ui.t('返回', 'Back')),
                ],
            )
            if choice == '0':
                return
            if choice == '1':
                health.show(ui, t)
            elif choice == '2':
                self.run(t.base('restart'), ui.t('重启服务', 'Restart Service'))
            elif choice == '3':
                self.limits()
            else:
                self.logs()
                continue
            ui.pause()

    def limits(self):
        ui = self.ui
        ui.title(ui.t('限流与资源保护', 'Rate Limits and Resource Protection'))
        ui.write(self.here())
        show_limits(ui, self.target)

    def logs(self):
        ui, t = self.ui, self.target
        names = {
            '1': ('installer', '安装器操作日志', 'Installer Operation Logs'),
            '2': ('service', 'Electerm Web 服务日志', 'Electerm Web Service Logs'),
            '3': ('agent', '宿主代理日志', 'Host Agent Logs'),
            '4': ('update', '在线更新日志', 'Online Update Logs'),
            '5': ('repair', 'Nginx 修复日志', 'Nginx Repair Logs'),
            '6': ('tianai', '天爱运行时日志', 'Tianai Runtime Logs'),
        }
        while True:
            choice = self.submenu(
                ui.t('查看日志', 'View Logs'),
                [(key, ui.t(zh, en)) for key, (_, zh, en) in names.items()]
                + [('0', ui.t('返回', 'Back'))],
            )
            if choice == '0':
                return
            source, zh, en = names[choice]
            self.log(source, ui.t(zh, en), t)

    def log(self, source, name, target):
        ui = self.ui
        while True:
            choice = ui.menu(
                ui.t('日志查看方式', 'Log Viewing Mode') + ' · ' + name,
                [
                    ('1', ui.t('最近 50 行', 'Last 50 Lines')),
                    ('2', ui.t('最近 200 行', 'Last 200 Lines')),
                    ('3', ui.t('最近 500 行', 'Last 500 Lines')),
                    ('4', ui.t('自定义行数', 'Custom Number of Lines')),
                    ('5', ui.t('持续跟踪（按 Ctrl+C 返回）', 'Follow Logs (Ctrl+C to Return)')),
                    ('0', ui.t('返回', 'Back')),
                ],
            )
            if choice == '0':
                return
            lines = {'1': 50, '2': 200, '3': 500, '5': 50}.get(choice)
            if lines is None:
                text = ui.ask(
                    ui.t(f'行数（1-{logs.MAX_LINES}）', f'Lines (1-{logs.MAX_LINES})'), ''
                )
                if not text.isdecimal() or not 1 <= int(text) <= logs.MAX_LINES:
                    ui.invalid()
                    continue
                lines = int(text)
            show_log(ui, target, source, lines, choice == '5')

    # Backup and recovery ----------------------------------------------------------

    def backups(self):
        ui, t = self.ui, self.target
        while True:
            keep = backups.retention(t)
            header = [
                ui.t(
                    f'自动备份保留最近 {keep} 个；',
                    f'The newest {keep} automatic backups are kept; ',
                )
                + ui.t('手动备份不会被自动删除。', 'manual ones are never removed automatically.')
            ]
            if backups.restoring(t):
                header.append(
                    ui.paint(
                        '33',
                        ui.t(
                            '上次恢复没有完成：所有备份均受保护，请选择 2 重新恢复。',
                            'The last restore did not finish: every backup is protected; choose 2 to restore again.',
                        ),
                    )
                )
            choice = self.submenu(
                ui.t('备份与恢复', 'Backup and Recovery'),
                [
                    ('1', ui.t('创建备份', 'Create Backup')),
                    ('2', ui.t('查看与恢复本地备份', 'View and Restore Local Backups')),
                    ('3', ui.t('回滚到指定正式版本', 'Roll Back to a Specified Official Release')),
                    ('4', ui.t('备份保留设置', 'Backup Retention Settings')),
                    ('5', ui.t('清理历史备份', 'Clean Historical Backups')),
                    ('0', ui.t('返回', 'Back')),
                ],
                header,
            )
            if choice == '0':
                return
            if not t.installed():
                ui.warn(
                    ui.t(
                        '此部署没有安装 CAPTCHA Plus，没有可以管理的备份。',
                        'CAPTCHA Plus is not installed in this deployment; there are no backups to manage.',
                    )
                )
                ui.pause()
                continue
            if choice == '1':
                self.run(t.base('backup'), ui.t('创建备份', 'Create Backup'))
                ui.pause()
            else:
                {
                    '2': self.restore,
                    '3': self.rollback,
                    '4': self.retention,
                    '5': self.clean,
                }[choice]()

    def listed(self, title, check):
        """The backups of this deployment as a numbered list; None (told) if none."""
        ui, t = self.ui, self.target
        problem = backups.unavailable(t)
        found = backups.entries(t)
        ui.title(title)
        ui.write(self.here())
        if problem:
            ui.warn(messages.text(problem, ui.lang))
        if not found:
            ui.write(ui.t('还没有备份。', 'There are no backups yet.'))
            ui.pause()
            return None
        if check:
            ui.write(ui.t('正在校验备份……', 'Checking the backups...'))
        for i, entry in enumerate(found, 1):
            ok, reason = backups.compatibility(t, entry)
            text = backups.describe(entry, backups.integrity(entry) if check else None)
            if check:
                text += ' · ' + (
                    ui.t('可恢复到此部署', 'Compatible') if ok else messages.text(reason, ui.lang)
                )
            ui.write(f'{ui.paint("36", str(i))}. {text}')
        ui.write(f'{ui.paint("36", "0")}. ' + ui.t('返回', 'Back'))
        return found

    def restore(self):
        ui, t = self.ui, self.target
        while True:
            found = self.listed(ui.t('查看与恢复本地备份', 'View and Restore Local Backups'), True)
            if not found:
                return
            choice = ui.ask(ui.t('选择要恢复的备份', 'Backup to restore'))
            if choice == '0':
                return
            if not choice.isdecimal() or not 1 <= int(choice) <= len(found):
                ui.invalid()
                continue
            entry = found[int(choice) - 1]
            self.run(
                [*t.base('restore'), '--backup', entry['id']], ui.t('恢复备份', 'Restore Backup')
            )
            ui.pause()
            return

    def rollback(self):
        """Signed official releases only, installed by the current release's installer."""
        ui, t = self.ui, self.target
        installed = 'v' + t.installed()
        title = ui.t('回滚到指定正式版本', 'Roll Back to a Specified Official Release')
        ui.title(title)
        ui.write(self.here())
        try:
            tags = [
                tag
                for tag in release.tags()
                if release.newer(installed, tag)
                and preflight.version_tuple(tag) >= preflight.ROLLBACK_RELEASE
            ]
        except common.InstallError as exc:
            ui.error(messages.text(exc, ui.lang))
            ui.pause()
            return
        oldest = 'v' + '.'.join(map(str, preflight.ROLLBACK_RELEASE))
        ui.write(ui.t('当前版本：', 'Installed: ') + installed)
        ui.write(
            ui.t(
                f'可回滚到 {oldest} 及以后、带有效发布签名的正式版本；下载后先校验签名。更早的版本自身不校验发布签名，'
                '不提供网络回滚；如有对应的本地备份，请使用“查看与恢复本地备份”。',
                f'Targets are official releases from {oldest} on with a valid release signature, which is verified after '
                'the download. Earlier releases do not verify release signatures themselves and are not offered; if there '
                'is a local backup of one, use View and Restore Local Backups.',
            )
        )
        if not tags:
            ui.write(ui.t('没有更早的可用版本。', 'There is no earlier release to roll back to.'))
            ui.pause()
            return
        for i, tag in enumerate(tags, 1):
            ui.write(f'{ui.paint("36", str(i))}. {tag}')
        ui.write(f'{ui.paint("36", "0")}. ' + ui.t('返回', 'Back'))
        while True:
            choice = ui.ask(ui.t('编号或版本号', 'Number or version'))
            if choice == '0':
                return
            tag = tags[int(choice) - 1] if choice.isdecimal() and 1 <= int(choice) <= len(tags) else choice  # fmt: skip
            if tag in tags:
                break
            ui.warn(ui.t('只能选择列表中的版本。', 'Only the listed releases can be chosen.'))
        # This release's installer does it: it knows how to keep the present
        # permissions apart, to back up and to check the result.
        self.run([*t.base('upgrade'), '--version', tag], title, installed)
        ui.pause()

    def retention(self):
        ui, t = self.ui, self.target
        ui.title(ui.t('备份保留设置', 'Backup Retention Settings'))
        ui.write(self.here())
        ui.write(
            ui.t(
                '升级、回滚与恢复前自动创建的备份只保留最近的若干个（默认 2）。手动备份不受影响。',
                'Only the newest backups made automatically before upgrades, rollbacks and restores are kept '
                '(2 by default). Manual backups are not affected.',
            )
        )
        text = ui.ask(
            ui.t(
                '保留的自动备份数量（1-20，0 返回）',
                'Automatic backups to keep (1-20, 0 to go back)',
            ),
            str(backups.retention(t)),
        )
        if text == '0':
            return
        try:
            backups.set_retention(t, int(text) if text.isdecimal() else 0)
            ui.ok(
                ui.t(
                    f'已设为 {text} 个，下次升级后生效。',
                    f'Set to {text}; applied after the next upgrade.',
                )
            )
        except (common.InstallError, OSError) as exc:
            ui.error(messages.text(exc, ui.lang))
        ui.pause()

    def clean(self):
        ui, t = self.ui, self.target
        while True:
            found = self.listed(ui.t('清理历史备份', 'Clean Historical Backups'), False)
            if not found:
                return
            for backup_id, reason in backups.protected(t, found).items():
                index = next(i for i, e in enumerate(found, 1) if e['id'] == backup_id)
                ui.write(
                    ui.t(f'第 {index} 个受保护：', f'Number {index} is protected: ')
                    + messages.text(reason, ui.lang)
                )
            choice = ui.ask(
                ui.t(
                    '输入要删除的编号，用逗号分隔；a 清理超出保留数量的自动备份与失败副本',
                    'Numbers to delete, separated by commas; a for automatic backups beyond the retention and failed copies',
                )
            )
            if choice == '0':
                return
            args = t.base('clean-backups')
            if choice.lower() != 'a':
                parts = [p.strip() for p in choice.replace('，', ',').split(',')]
                if not all(p.isdecimal() and 1 <= int(p) <= len(found) for p in parts):
                    ui.invalid()
                    continue
                for part in dict.fromkeys(parts):
                    args += ['--backup', found[int(part) - 1]['id']]
            self.run(args, ui.t('清理历史备份', 'Clean Historical Backups'))
            ui.pause()
            return

    # Uninstallation --------------------------------------------------------------

    def uninstall(self, state):
        """True when a complete uninstall removed the deployment from the menu."""
        ui, t = self.ui, self.target
        while True:
            choice = self.submenu(
                ui.t('卸载', 'Uninstallation'),
                [
                    (
                        '1',
                        ui.t(
                            '标准卸载（保留扩展数据）',
                            'Standard Uninstallation (Preserve Extension Data)',
                        ),
                    ),
                    (
                        '2',
                        ui.t(
                            '完全卸载（删除扩展数据）',
                            'Complete Uninstallation (Remove Extension Data)',
                        ),
                    ),
                    ('0', ui.t('返回', 'Back')),
                ],
            )
            if choice == '0':
                return False
            if not t.installed() or (choice == '1' and not t.registered()):
                ui.warn(
                    ui.t(
                        '此部署没有安装 CAPTCHA Plus。'
                        + ('仍保留的扩展数据可用“完全卸载”删除。' if t.installed() else ''),
                        'CAPTCHA Plus is not installed in this deployment.'
                        + (
                            ' The extension data that was kept can be removed with the complete uninstallation.'
                            if t.installed()
                            else ''
                        ),
                    )
                )
                ui.pause()
                continue
            if choice == '1':
                self.run(t.base('uninstall'), ui.t('标准卸载', 'Standard Uninstallation'))
                ui.pause()
                return False
            self.run([*t.base('uninstall'), '--purge'], ui.t('完全卸载', 'Complete Uninstallation'))
            ui.pause()
            # The files this menu runs from may be gone now.
            return not t.installed()

    # Language ----------------------------------------------------------------------

    def language(self):
        ui = self.ui
        choice = ui.menu(
            ui.t('语言设置', 'Language Settings'),
            [('1', '简体中文'), ('2', 'English'), ('0', ui.t('返回', 'Back'))],
        )
        if choice != '0':
            set_language(ui, {'1': 'zh', '2': 'en'}[choice])
            ui.ok(ui.t('语言已设为简体中文。', 'The language is now English.'))


def own_version():
    """The release this menu belongs to."""
    return 'v' + deploy.version(common.ROOT)


def install_steps(kind, base, chosen, current=None):
    """The install.sh runs for a component selection: always exactly one, with
    one plan that holds every permission. kind and current are kept for
    callers; each permission has its own option and implies no other."""
    return [list(base) + components.flags([c for c in COMPONENTS if chosen[c]])]


def show_limits(ui, target):
    """The protection's own status file, read-only. False when there is none."""
    try:
        data = limits_status.read(target)
    except READ_ERRORS:
        data = None
    if not isinstance(data, dict):
        ui.warn(
            ui.t(
                '没有状态文件：服务未运行、尚未写入（每 30 秒一次）或未启用管理模式。',
                'No status file: the service is not running, has not written it yet (every 30 seconds), or is not in managed mode.',
            )
        )
        return False
    limits_status.render(ui, data)
    ui.write(
        '  '
        + ui.t(
            '限制请在安全控制台的“限流与资源保护”页面修改。',
            'Change the limits on the console page Rate Limiting & Resource Protection.',
        )
    )
    return True


MISSING_LOG = {
    'installer': ('还没有安装器操作日志。', 'There are no installer operation logs yet.'),
    'service': (
        '此部署没有可以读取的服务日志。',
        'This deployment has no service log that can be read.',
    ),
    'agent': (
        '此部署没有宿主代理或任务服务。',
        'This deployment has no host agent or task service.',
    ),
    'update': (
        '没有在线更新日志：没有宿主代理或任务服务。',
        'No online update logs: there is no host agent or task service.',
    ),
    'repair': ('还没有 Nginx 修复日志。', 'There are no Nginx repair logs yet.'),
    'tianai': (
        '此部署没有可以读取的服务日志。',
        'This deployment has no service log that can be read.',
    ),
}


def show_log(ui, target, source, lines, follow):
    """One log, redacted line by line. False when there is nothing to show."""
    found = None
    try:
        found = logs.source(target, source, lines, follow)
        if found is None:
            ui.warn(ui.t(*MISSING_LOG[source]))
            return False
        cmd, keep = found
        ui.write(RULE)
        if follow:
            ui.write(ui.t('正在跟踪，按 Ctrl+C 返回。', 'Following; press Ctrl+C to go back.'))

        def write(line):
            ui.tty.write(line if line.endswith('\n') else line + '\n')
            ui.tty.flush()

        shown, code = logs.view(write, cmd, keep, lines, follow)
    except READ_ERRORS as exc:
        ui.error(messages.explain(exc, ui.lang))
        return False
    ui.write(RULE)
    if code and not shown:
        ui.warn(
            ui.t('无法读取日志（可能需要 root）。', 'The log could not be read (it may need root).')
        )
        return False
    if not shown and not follow:
        ui.write(ui.t('没有相关的日志内容。', 'The log has no matching lines.'))
    return True


def deployment_label(ui, kind, path, unit=None, service=None):
    """A chooser entry that tells deployments apart (manager/overview.py).

    Falls back to type and path when the deployment cannot be read.
    """
    try:
        return overview.label(ui, overview.read(Target(kind, path, unit, service)))
    except overview.READ_ERRORS:
        name = service or unit
        return overview.named(ui, kind, path) + (f' · {name}' if name else '')


def chooser(ui, entries, numbers=None):
    """[(number, entry)] for a menu; numbers: those of a longer list."""
    return [
        (str(number), deployment_label(ui, e.kind, e.path, e.unit, e.service))
        for number, e in zip(numbers or range(1, len(entries) + 1), entries)
    ]


def gone_text(ui, entry):
    """A record whose files are no longer there: told, never offered."""
    name = f' · {entry.name}' if entry.name else ''
    return ui.t('记录中的部署已不存在：', 'A recorded deployment no longer exists: ') + (
        f'{overview.named(ui, entry.kind, entry.path)}{name}'
    )


def load_config():
    try:
        return json.loads((CONFIG / 'menu.json').read_text())
    except (OSError, ValueError):
        return {}


def save_config(data):
    CONFIG.mkdir(parents=True, exist_ok=True, mode=0o700)
    (CONFIG / 'menu.json').write_text(json.dumps(data))


def set_language(ui, lang):
    """Use a language from now on, here and in everything the menu starts."""
    save_config({**load_config(), 'lang': lang})
    ui.lang = lang
    os.environ['CAPTCHA_PLUS_LANG'] = lang


def choose_language(ui, force=False):
    config = load_config()
    if not force and config.get('lang') in ('zh', 'en'):
        return config['lang']
    ui.write('')
    ui.write('1. 简体中文')
    ui.write('2. English')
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
    ui = None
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
            set_language(ui, options.lang or choose_language(ui))
            try:
                Menu(ui, options).main()
            except KeyboardInterrupt:
                ui.write('')
                ui.write(ui.t('已退出。', 'Exited.'))
            except EOFError:
                ui.write('')
                ui.write(ui.t('输入已关闭，已退出。', 'Input closed; exited.'))
    except (EOFError, KeyboardInterrupt):
        print()
        return 0
    except OSError as exc:
        print(
            messages.text(
                'Installer menu needs a terminal ('
                + str(exc)
                + '). For unattended use run install.sh with explicit arguments, e.g. install.sh docker upgrade --compose-file FILE --yes'
            ),
            file=sys.stderr,
        )
        return 1
    except (common.InstallError, subprocess.SubprocessError, ValueError) as exc:
        print(
            (ui.t('安装菜单：', 'Installer menu: ') if ui else 'Installer menu: ')
            + messages.explain(exc),
            file=sys.stderr,
        )
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
