#!/usr/bin/env python3
"""electerm-captcha: the management command of Electerm Web CAPTCHA Plus.

The installer writes a launcher that runs this file from an installed copy of
the extension (scripts/manager/command.py). Without arguments it opens the
interactive menu (scripts/tui.py); the subcommands below reuse the menu and
install.py, so every change keeps install.py's single plan and confirmation.
Read-only commands (help, version, status, doctor, limits, logs, config
without arguments) change nothing. Nothing is installed when the command starts.
"""

import argparse
import contextlib
import json
import os
import subprocess
import sys
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import quick_install as detect  # noqa: E402
import tui  # noqa: E402
from manager import command, common, limits_status, release  # noqa: E402
from manager.redaction import redact  # noqa: E402

COMMANDS = (
    'menu',
    'help',
    'version',
    'status',
    'doctor',
    'limits',
    'repair',
    'restart',
    'logs',
    'config',
    'update',
    'uninstall',
)
CHANGES = ('repair', 'restart', 'update', 'uninstall')

HELP = {
    'zh': """用法：electerm-captcha [命令] [选项]

  （无命令）        打开管理菜单
  help              显示本帮助
  version           显示命令与已安装扩展的版本
  status            部署、扩展版本、服务状态与组件（只读）
  doctor            健康检查、环境与认证安全检查（只读）
  limits [status]   限流与资源保护状态：限制、用量与拒绝统计（只读）
  logs [来源]       查看日志：service（默认）、installer、agent；-n 行数，-f 持续跟踪
  config            显示配置；config language zh|en 设置语言
  update [版本]     升级到最新（或指定）正式版本（显示计划并确认）
  repair            重新安装当前版本并重新注册（显示计划并确认）
  restart           重启 Electerm Web 服务（确认后执行）
  uninstall         注销 CAPTCHA Plus（显示计划并确认）

选项：
  --deployment N|路径   有多个部署时选择其一（编号见 status）
  --lang zh|en          输出语言
  --yes                 update、repair、restart、uninstall：接受显示的计划，不再询问
  --verbose, --debug    显示安装器执行的命令或完整错误

update 与 repair 需要访问 GitHub 下载正式版本；其他命令可离线使用，
且不需要 Electerm Web 正在运行。安全设置请在后台安全控制台中修改。
""",
    'en': """Usage: electerm-captcha [command] [options]

  (no command)      open the management menu
  help              show this help
  version           versions of the command and of each installed extension
  status            deployments, extension versions, service state, components (read-only)
  doctor            health check, environment and authentication security check (read-only)
  limits [status]   rate limiting and resource protection: limits, use and rejections (read-only)
  logs [source]     show logs: service (default), installer, agent; -n lines, -f follow
  config            show the configuration; config language zh|en sets the language
  update [version]  upgrade to the latest (or the given) release (plan and confirmation)
  repair            reinstall the installed release and register it again (plan and confirmation)
  restart           restart the Electerm Web service (after confirmation)
  uninstall         unregister CAPTCHA Plus (plan and confirmation)

Options:
  --deployment N|PATH   choose one of several deployments (numbers as in status)
  --lang zh|en          output language
  --yes                 update, repair, restart, uninstall: accept the shown plan without asking
  --verbose, --debug    show the installer's commands or full error details

update and repair download a release from GitHub; every other command works
offline and without Electerm Web running. Security settings are changed in
the web security console.
""",
}


class Console:
    """tui.UI's terminal on standard input and output."""

    def readline(self):
        return sys.stdin.readline()

    def write(self, text):
        sys.stdout.write(text)

    def flush(self):
        sys.stdout.flush()


def version_of(path):
    try:
        return json.loads((Path(path) / 'package.json').read_text())['version']
    except (OSError, ValueError, KeyError, TypeError):
        return None


def language(option):
    if option:
        return option
    saved = tui.load_config().get('lang')
    if saved in ('zh', 'en'):
        return saved
    return 'zh' if os.environ.get('LANG', '').lower().startswith('zh') else 'en'


def deployments():
    """[(kind, path, unit, service, recorded)]: recorded ones first, else detection."""
    out = [
        (kind, path, unit, service, True)
        for kind, path, unit, service in tui.registered_targets()
        if path.exists()
    ]
    if out:
        return out
    with contextlib.suppress(OSError, ValueError, common.InstallError, subprocess.SubprocessError):
        out += [('docker', p, None, None, False) for p in detect.compose_candidates()]
    with contextlib.suppress(OSError, ValueError, common.InstallError, subprocess.SubprocessError):
        out += [('source', p, None, None, False) for p in detect.source_candidates()]
    return out


def target_of(item):
    kind, path, unit, service, _ = item
    return tui.Target(kind, path, unit, service)


def pick(ui, items, wanted, change):
    """The deployment a command acts on, or None (reported)."""
    if wanted:
        if wanted.isdecimal() and 1 <= int(wanted) <= len(items):
            return items[int(wanted) - 1]
        path = Path(wanted).expanduser().resolve()
        match = [i for i in items if i[1] == path]
        if match:
            return match[0]
        ui.error(ui.t('未找到该部署：', 'No such deployment: ') + wanted)
        return None
    if len(items) == 1:
        return items[0]
    if not items:
        ui.error(ui.t('未检测到部署。', 'No deployment found.'))
        return None
    if change and sys.stdin.isatty():
        choice = ui.menu(
            ui.t('选择部署', 'Choose a deployment'),
            [(str(i), tui.deployment_label(ui, *item[:4])) for i, item in enumerate(items, 1)]
            + [('0', ui.t('取消', 'Cancel'))],
        )
        return None if choice == '0' else items[int(choice) - 1]
    ui.error(
        ui.t(
            '有多个部署，请用 --deployment 指定（编号见 electerm-captcha status）。',
            'Several deployments: choose one with --deployment (numbers as in electerm-captcha status).',
        )
    )
    return None


def describe(ui, item):
    kind, path, unit, service, _ = item
    return (
        ('Docker Compose ' if kind == 'docker' else ui.t('源码 ', 'Source '))
        + str(path)
        + (f' · {service}' if service else '')
        + (f' · {unit}' if unit else '')
    )


def confirm(ui, question, yes):
    if yes:
        return True
    if not sys.stdin.isatty():
        ui.error(
            ui.t(
                '需要确认；在终端中运行，或加 --yes。',
                'Confirmation needed: run it in a terminal, or add --yes.',
            )
        )
        return False
    return ui.ask(question + ' (y/N)', '').strip().lower() == 'y'


def stream(ui, cmd):
    """Run a read-only command; its output is redacted line by line."""
    try:
        process = subprocess.Popen(
            common.root_command(cmd), stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
        )
    except OSError as exc:
        ui.error(str(exc))
        return 1
    try:
        for line in process.stdout:
            ui.tty.write(redact(line))
            ui.tty.flush()
        return process.wait()
    except KeyboardInterrupt:
        process.terminate()
        return 0


def cmd_version(ui, items, options):
    ui.write(f'electerm-captcha (Electerm Web CAPTCHA Plus) v{version_of(common.ROOT) or "?"}')
    for i, item in enumerate(items, 1):
        installed = target_of(item).installed()
        ui.write(
            f'  {i}. {describe(ui, item)}: '
            + (('v' + installed) if installed else ui.t('未安装', 'not installed'))
        )
    return 0


def cmd_status(ui, items, options):
    if not items:
        ui.warn(ui.t('未检测到部署。', 'No deployment found.'))
        return 1
    chosen = [pick(ui, items, options.deployment, False)] if options.deployment else items
    if None in chosen:
        return 1
    for i, item in enumerate(items, 1):
        if item not in chosen:
            continue
        menu = tui.Menu(ui, options)
        menu.target = target_of(item)
        ui.title(f'{i}. ' + describe(ui, item))
        for line in menu.header():
            ui.write('  ' + line)
        if not item[4]:
            ui.write(
                '  '
                + ui.t(
                    '（检测结果；安装器未记录此部署）',
                    '(detected; not recorded by the installer)',
                )
            )
    return 0


def cmd_doctor(ui, items, options):
    item = pick(ui, items, options.deployment, False)
    if item is None:
        return 1
    target = target_of(item)
    ui.title(ui.t('健康检查', 'Health check'))
    code = stream(ui, ['bash', str(common.ROOT / 'install.sh'), *target.base('status')])
    menu = tui.Menu(ui, options)
    menu.target = target
    menu.diagnostics()
    return 0 if code == 0 else 1


def cmd_limits(ui, items, options):
    if options.arg not in (None, 'status'):
        ui.error(ui.t('用法：limits [status]', 'Usage: limits [status]'))
        return 2
    item = pick(ui, items, options.deployment, False)
    if item is None:
        return 1
    ui.title(ui.t('限流与资源保护', 'Rate limiting & resource protection'))
    try:
        status = limits_status.read(target_of(item))
    except (json.JSONDecodeError, UnicodeDecodeError):
        status = None
    if not isinstance(status, dict):
        ui.warn(
            ui.t(
                '没有状态文件：服务未运行、尚未写入（每 30 秒一次）或未启用管理模式。',
                'No status file: the service is not running, has not written it yet (every 30 seconds), or is not in managed mode.',
            )
        )
        return 1
    limits_status.render(ui, status)
    ui.write(
        '  '
        + ui.t(
            '限制请在后台“限流与资源保护”页面修改。',
            'Change the limits on the console page Rate Limiting & Resource Protection.',
        )
    )
    return 0


def cmd_logs(ui, items, options):
    item = pick(ui, items, options.deployment, False)
    if item is None:
        return 1
    source = options.arg or 'service'
    if source not in ('service', 'installer', 'agent'):
        ui.error(
            ui.t(
                '日志来源：service、installer 或 agent。',
                'Log source: service, installer or agent.',
            )
        )
        return 2
    cmd = tui.log_command(target_of(item), source, options.lines, options.follow)
    if cmd is None:
        ui.warn(
            ui.t('还没有操作日志。', 'No operation logs yet.')
            if source == 'installer'
            else ui.t('没有宿主代理服务。', 'No host agent service.')
        )
        return 1
    return 0 if stream(ui, cmd) == 0 else 1


def cmd_config(ui, items, options):
    if options.arg == 'language':
        if options.value not in ('zh', 'en'):
            ui.error('config language zh|en')
            return 2
        tui.save_config({**tui.load_config(), 'lang': options.value})
        ui.ok(ui.t('语言已设置为 ', 'Language set to ') + options.value)
        return 0
    if options.arg:
        ui.error(ui.t('未知配置项：', 'Unknown setting: ') + options.arg)
        return 2
    ui.title(ui.t('配置', 'Configuration'))
    ui.write('  ' + ui.t('语言：', 'Language: ') + ui.lang)
    ui.write('  ' + ui.t('管理命令：', 'Command: ') + str(command.launcher_path()))
    ui.write('  ' + ui.t('部署记录：', 'Deployment records: ') + str(command.registry_path()))
    ui.write('  ' + ui.t('操作日志：', 'Operation logs: ') + str(tui.STATE / 'logs'))
    for i, entry in enumerate(command.load(), 1):
        ui.write(
            f'  {i}. {entry["kind"]} {entry["path"]}'
            + (f' · {entry["service"]}' if entry['service'] else '')
            + (f' · {entry["unit"]}' if entry['unit'] else '')
        )
        ui.write(
            '     '
            + ui.t('扩展目录：', 'Extension: ')
            + entry['destination']
            + (
                f' (v{version_of(entry["destination"])})'
                if version_of(entry['destination'])
                else ''
            )
        )
    ui.write(
        '  '
        + ui.t(
            '验证码、二次验证与白名单等安全设置请在后台安全控制台中修改。',
            'CAPTCHA, second factor, whitelist and other security settings are changed in the web security console.',
        )
    )
    return 0


def installer_run(ui, options, target, args, title, tag):
    menu = tui.Menu(ui, options)
    menu.target = target
    return 0 if menu.run(args + (['--yes'] if options.yes else []), title, tag) else 1


def upgrade_args(target, tag):
    current = target.components()
    steps = tui.install_steps(target.kind, target.base('upgrade'), current, current)
    return steps[0] + ['--version', tag]


def cmd_update(ui, items, options):
    item = pick(ui, items, options.deployment, True)
    if item is None:
        return 1
    target = target_of(item)
    installed = target.installed()
    if not installed:
        ui.error(
            ui.t(
                '此部署尚未安装扩展；请运行 electerm-captcha 选择“安装”。',
                'The extension is not installed here; run electerm-captcha and choose Install.',
            )
        )
        return 1
    try:
        tag = options.arg or release.latest_tag()
    except common.InstallError as exc:
        ui.error(str(exc))
        return 1
    if not release.TAG.fullmatch(tag):
        ui.error(
            ui.t('请使用完整版本号，例如 v0.10.0。', 'Use an exact release tag, e.g. v0.10.0.')
        )
        return 2
    if not options.arg and not release.newer(tag, 'v' + installed):
        ui.ok(ui.t('已是最新版本：v', 'Already up to date: v') + installed)
        return 0
    ui.write(
        ui.t('当前版本 v', 'Installed: v') + installed + ui.t('；目标版本 ', '; target: ') + tag
    )
    return installer_run(
        ui, options, target, upgrade_args(target, tag), ui.t('升级', 'Update'), tag
    )


def cmd_repair(ui, items, options):
    item = pick(ui, items, options.deployment, True)
    if item is None:
        return 1
    target = target_of(item)
    installed = target.installed()
    if not installed:
        ui.error(ui.t('此部署尚未安装扩展。', 'The extension is not installed here.'))
        return 1
    tag = 'v' + installed
    ui.write(
        ui.t(
            '将重新安装 ' + tag + ' 并重新注册（保留设置与数据），沿用已启用的组件。',
            'Reinstalls '
            + tag
            + ' and registers it again (settings and data kept), with the components already enabled.',
        )
    )
    return installer_run(
        ui, options, target, upgrade_args(target, tag), ui.t('修复', 'Repair'), tag
    )


def cmd_restart(ui, items, options):
    item = pick(ui, items, options.deployment, True)
    if item is None:
        return 1
    target = target_of(item)
    if target.kind == 'docker':
        if not target.service:
            ui.error(
                ui.t('无法确定 Electerm Web 服务。', 'Cannot determine the Electerm Web service.')
            )
            return 1
        cmd = target.compose_cmd() + ['restart', target.service]
    elif target.unit:
        cmd = ['sudo', 'systemctl', 'restart', target.unit]
    else:
        ui.error(
            ui.t(
                '此部署没有 systemd 服务；请用原来的方式重启。',
                'This deployment has no systemd service; restart it the way it was started.',
            )
        )
        return 1
    ui.title(ui.t('执行计划：重启', 'Execution plan: restart'))
    ui.write('  - ' + describe(ui, item))
    ui.write('  - ' + ' '.join(common.root_command(cmd)))
    ui.write(
        '  - '
        + ui.t(
            '重启期间无法登录；设置与数据不变。',
            'Sign-in is unavailable during the restart; settings and data are unchanged.',
        )
    )
    if not confirm(ui, ui.t('执行？', 'Proceed?'), options.yes):
        ui.write(ui.t('已取消。', 'Cancelled.'))
        return 1
    result = subprocess.run(common.root_command(cmd))
    if result.returncode == 0:
        ui.ok(ui.t('已重启。', 'Restarted.'))
        return 0
    ui.error(ui.t('重启失败，退出码 ', 'Restart failed, exit ') + str(result.returncode))
    return 1


def cmd_uninstall(ui, items, options):
    """install.py's uninstall plan and its single confirmation (or --yes)."""
    item = pick(ui, items, options.deployment, True)
    if item is None:
        return 1
    return installer_run(
        ui,
        options,
        target_of(item),
        target_of(item).base('uninstall'),
        ui.t('卸载', 'Uninstall'),
        None,
    )


def parse(argv):
    parser = argparse.ArgumentParser(prog='electerm-captcha', add_help=False)
    parser.add_argument('command', nargs='?', default='menu')
    parser.add_argument('arg', nargs='?')
    parser.add_argument('value', nargs='?')
    parser.add_argument('--deployment')
    parser.add_argument('--lang', choices=['zh', 'en'])
    parser.add_argument('--yes', action='store_true')
    parser.add_argument('-n', '--lines', type=int, default=50)
    parser.add_argument('-f', '--follow', action='store_true')
    parser.add_argument('--no-color', action='store_true')
    parser.add_argument('--verbose', action='store_true')
    parser.add_argument('--debug', action='store_true')
    parser.add_argument('-h', '--help', action='store_true')
    return parser.parse_args(argv)


def main(argv=None):
    try:
        options = parse(sys.argv[1:] if argv is None else argv)
    except SystemExit:
        print(HELP['en'], file=sys.stderr)
        return 2
    if options.help or options.command in ('-h', '--help'):
        options.command = 'help'
    ui = tui.UI(Console(), language(options.lang), False)
    if options.command not in COMMANDS:
        ui.error(ui.t('未知命令：', 'Unknown command: ') + options.command)
        ui.write(HELP[ui.lang])
        return 2
    if options.command == 'help':
        ui.write(HELP[ui.lang])
        return 0
    if not 1 <= options.lines <= 10000:
        ui.error('-n 1-10000')
        return 2
    items = deployments()
    if options.command == 'menu':
        menu_args = (['--lang', options.lang] if options.lang else []) + [
            flag
            for flag, on in (
                ('--no-color', options.no_color),
                ('--verbose', options.verbose),
                ('--debug', options.debug),
            )
            if on
        ]
        target = None
        if options.deployment:
            item = pick(ui, items, options.deployment, False)
            if item is None:
                return 1
            target = target_of(item)
        return tui.main(menu_args, target)
    handler = globals()['cmd_' + options.command]
    try:
        return handler(ui, items, options)
    except (EOFError, KeyboardInterrupt):
        ui.write('')
        return 1
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        ui.error(str(exc))
        return 1


if __name__ == '__main__':
    sys.exit(main())
