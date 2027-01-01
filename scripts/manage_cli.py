#!/usr/bin/env python3
"""electerm-captcha: the management command of Electerm Web CAPTCHA Plus.

The installer writes a launcher that runs this file from an installed copy of
the extension (scripts/manager/command.py). Without arguments it opens the
interactive menu (scripts/tui.py); the subcommands below reuse the menu and
install.py, so every change keeps install.py's single plan, confirmation and
verified result. Read-only commands (help, version, status, --captcha-status,
doctor, limits, logs, config without arguments) change nothing. Nothing is
installed when the command starts.

Every command uses the one list of deployments of manager/inventory.py, with
the numbers `status` shows. A command for one deployment takes the only one it
can mean; if there are several, somebody at a terminal chooses once and
anything else must name it with --deployment. Nothing is ever guessed.
"""

import argparse
import json
import os
import subprocess
import sys
from pathlib import Path

if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
import tui  # noqa: E402
from manager import (  # noqa: E402
    captcha_status,
    command,
    common,
    health,
    inventory,
    login_captcha,
    logs,
    messages,
    overview,
    release,
    standalone,
)

COMMANDS = (
    'menu',
    'help',
    'version',
    'status',
    'doctor',
    'limits',
    'repair',
    'restart',
    'recover-captcha',
    'logs',
    'config',
    'update',
    'uninstall',
)
CAPTCHA = ('captcha-status', *login_captcha.ACTIONS)

HELP = {
    'zh': """用法：electerm-captcha [命令] [选项]

  （无命令）        打开管理菜单
  help              显示本帮助
  version           显示命令与已安装扩展的版本
  status            全部部署及其编号、域名、后端地址、状态与组件（只读）
  doctor            全面健康与安全检查（只读）
  limits [status]   限流与资源保护状态：限制、用量与拒绝统计（只读）
  logs [来源]       查看日志（已脱敏）：service（默认）、installer、agent、update、
                    repair、tianai；-n 行数，-f 持续跟踪
  config            显示配置；config language zh|en 设置语言
  update [版本]     升级到最新（或指定）正式版本（显示计划并确认）
  repair            重新安装当前版本的 CAPTCHA Plus 并重新注册（显示计划并确认）；
                    修复 Nginx 反向代理请用菜单“组件管理 → Nginx 反向代理管理”
  restart           重启 Electerm Web 服务（确认后执行）
  recover-captcha [平台]
                    登录验证码无法通过时，改用本服务器自带的 ALTCHA（显示计划并
                    确认）；指定平台时只更换该平台，其余保持不变；密码、二次验证
                    与其他设置不变
  uninstall         标准卸载，保留扩展数据（显示计划并输入 UNINSTALL 确认）

登录验证码参数（不在菜单中）：
  --captcha-status  各平台是否启用、配置是否完整，以及临时更改的到期时间（只读，
                    不向平台发起请求）
  --enable-captcha 平台
                    启用一个平台。凭据须已在网页安全控制台保存（不要写在命令中），
                    天爱须已安装运行时
  --disable-captcha 平台
                    停用一个平台，已保存的凭据保留；不能停用最后一个
  --disable-captcha 平台 [--disable-captcha 平台]... --temporary 分钟数
                    临时停用一个或几个平台，{low} 到 {high} 分钟；到期由服务自动恢复，
                    与终端是否打开、服务是否重启无关。同一部署同时只能有一个临时更改
  --restore-captcha 撤销最近一次用以上参数做的更改，恢复当时的平台与顺序；重复执行
                    不会再改变。只涉及登录验证码，恢复整个部署请用菜单“备份与恢复”
  启用、停用与恢复会显示计划并确认一次，服务重启一次，登录会话结束。
  平台：turnstile、recaptcha、hcaptcha、tencent、geetest、altcha、image、
        slider、tianai

选项：
  --deployment 编号|路径
                        指定部署（编号见 status）。有多个部署时，在终端中可直接
                        按编号选择；脚本中必须指定，不会猜测
  --lang zh|en          输出语言
  --yes                 update、repair、restart、recover-captcha、uninstall 与登录验证码
                        参数：接受显示的计划，不再询问（不能代替选择部署）
  --verbose, --debug    显示安装器执行的命令或完整错误

update 与 repair 需要访问 GitHub 下载正式版本；其他命令可离线使用。除登录验证码的
启用与停用外，安全设置请在网页安全控制台中修改。
""",
    'en': """Usage: electerm-captcha [command] [options]

  (no command)      open the management menu
  help              show this help
  version           versions of the command and of each installed extension
  status            every deployment with its number, domains, backend address, state and
                    components (read-only)
  doctor            comprehensive health and security check (read-only)
  limits [status]   rate limiting and resource protection: limits, use and rejections (read-only)
  logs [source]     show logs (redacted): service (default), installer, agent, update,
                    repair, tianai; -n lines, -f follow
  config            show the configuration; config language zh|en sets the language
  update [version]  upgrade to the latest (or the given) release (plan and confirmation)
  repair            reinstall the installed release of CAPTCHA Plus and register it again (plan and
                    confirmation); the Nginx reverse proxy is repaired from the menu, Component
                    Management > Nginx Reverse Proxy Management
  restart           restart the Electerm Web service (after confirmation)
  recover-captcha [provider]
                    when nobody can pass the sign-in CAPTCHA: use this server's own ALTCHA
                    instead (plan and confirmation); with a provider only that one is replaced
                    and the others stay; password, second factor and all other settings stay
  uninstall         standard uninstall, keeps the extension data (plan, confirmed by typing UNINSTALL)

Sign-in CAPTCHA parameters (not in the menu):
  --captcha-status  which providers are switched on or completely configured, and when a
                    temporary change ends (read-only; no provider is asked)
  --enable-captcha PROVIDER
                    switch one on. Its credentials must already be saved in the web security
                    console (never put them into a command); Tianai needs its runtime installed
  --disable-captcha PROVIDER
                    switch one off; its saved credentials stay. Never the last one
  --disable-captcha PROVIDER [--disable-captcha PROVIDER]... --temporary MINUTES
                    switch one or several off for {low} to {high} minutes. The service itself puts
                    them back, whether or not a terminal is open and across restarts. One
                    temporary change at a time in a deployment
  --restore-captcha take the last change made with these parameters back, in the original
                    order; a second time changes nothing. Only the sign-in CAPTCHAs: a whole
                    deployment is restored from the menu, Backup and Recovery
  On, off and back each show a plan and ask once; the service restarts once and sessions end.
  Providers: turnstile, recaptcha, hcaptcha, tencent, geetest, altcha, image, slider, tianai

Options:
  --deployment N|PATH   the deployment to act on (numbers as in status). If there are several,
                        somebody at a terminal can choose by number instead; a script must
                        name one, nothing is guessed
  --lang zh|en          output language
  --yes                 update, repair, restart, recover-captcha, uninstall and the CAPTCHA
                        parameters: accept the shown plan without asking (it chooses no
                        deployment)
  --verbose, --debug    show the installer's commands or full error details

update and repair download a release from GitHub; every other command works offline.
Apart from switching sign-in CAPTCHAs on and off, security settings are changed in the web
security console.
""",
}


def help_text(lang):
    low, high = login_captcha.MINUTES
    return HELP[lang].format(low=low, high=high)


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


def target_of(entry):
    return entry.target()


def human():
    """Whether somebody can be asked: both directions are a terminal."""
    return (
        sys.stdin.isatty()
        and sys.stdout.isatty()
        and os.environ.get('CAPTCHA_PLUS_NONINTERACTIVE') != '1'
    )


def unnamed(ui):
    """--deployment was given and names nothing: an unset variable of a script,
    for example. That is no choice, and not the same as leaving it out."""
    return ui.t(
        '--deployment 的值为空（脚本中的变量可能没有设置），没有选中任何部署；未做任何更改。编号与路径见 '
        'electerm-captcha status。',
        '--deployment is empty (perhaps a variable that is not set), so no deployment is chosen; nothing was '
        'changed. Numbers and paths: electerm-captcha status.',
    )


def named(ui, entries, wanted):
    """The one deployment --deployment means, or None (told)."""
    if inventory.blank(wanted):
        ui.error(unnamed(ui))
        return None
    found = inventory.matching(entries, wanted)
    if len(found) == 1:
        return found[0]
    if found:
        numbers = ', '.join(str(entries.index(e) + 1) for e in found)
        ui.error(
            ui.t(
                f'此路径对应多个部署，请改用编号（{numbers}）：',
                f'This path has several deployments; use a number instead ({numbers}): ',
            )
            + wanted
        )
    else:
        ui.error(ui.t('未找到该部署：', 'No such deployment: ') + wanted)
        ui.write(
            ui.t(
                '编号与路径见 electerm-captcha status。',
                'Numbers and paths: electerm-captcha status.',
            )
        )
    return None


def pick(ui, entries, options):
    """The deployment a command acts on, or None (told). It is chosen once and
    from then on known by its path and service, no longer by its number."""
    if options.deployment is not None:
        return named(ui, entries, options.deployment)
    if not entries:
        ui.error(ui.t('未检测到部署。', 'No deployment found.'))
        return None
    # These commands manage an installation: a deployment without one is not
    # what is meant while there are others.
    pool = [e for e in entries if inventory.installed(e)] or entries
    entry = pool[0] if len(pool) == 1 else None
    if entry is None and human():
        numbers = [entries.index(e) + 1 for e in pool]
        choice = ui.menu(
            ui.t('选择部署', 'Choose a deployment'),
            [*tui.chooser(ui, pool, numbers), ('0', ui.t('取消', 'Cancel'))],
        )
        if choice == '0':
            ui.write(ui.t('已取消，未做任何更改。', 'Cancelled; nothing was changed.'))
            return None
        entry = entries[int(choice) - 1]
    if entry is None:
        ui.error(
            ui.t(
                '有多个部署，请用 --deployment 指定其一（编号或路径，见 electerm-captcha status）；未做任何更改。',
                'Several deployments: name one with --deployment (a number or path, see electerm-captcha status); '
                'nothing was changed.',
            )
        )
        return None
    if len(entries) > 1:
        ui.write(ui.t('当前部署：', 'Current deployment: ') + describe(ui, entry))
    return entry


def describe(ui, entry):
    if entry.kind == 'docker' and standalone.is_record(entry.path):
        return overview.named(ui, entry.kind, entry.path)
    return (
        ('Docker Compose ' if entry.kind == 'docker' else ui.t('源码 ', 'Source '))
        + str(entry.path)
        + (f' · {entry.name}' if entry.name else '')
    )


def note_gone(ui, gone):
    for entry in gone:
        ui.warn(tui.gone_text(ui, entry))


def shown(ui, entries, gone, options):
    """[(number, entry)] of a read-only overview, or None (told): all of them,
    or the one that was named."""
    if options.deployment is not None:
        entry = named(ui, entries, options.deployment)
        return None if entry is None else [(entries.index(entry) + 1, entry)]
    if not entries:
        ui.warn(ui.t('未检测到部署。', 'No deployment found.'))
        note_gone(ui, gone)
        return None
    return list(enumerate(entries, 1))


def cmd_version(ui, entries, gone, options):
    ui.write(f'electerm-captcha (Electerm Web CAPTCHA Plus) v{version_of(common.ROOT) or "?"}')
    for i, entry in enumerate(entries, 1):
        installed = target_of(entry).installed()
        ui.write(
            f'  {i}. {describe(ui, entry)}: '
            + (('v' + installed) if installed else ui.t('未安装', 'not installed'))
        )
    return 0


def cmd_status(ui, entries, gone, options):
    chosen = shown(ui, entries, gone, options)
    if chosen is None:
        return 1
    for number, entry in chosen:
        menu = tui.Menu(ui, options)
        menu.target = target_of(entry)
        ui.title(f'{number}. ' + describe(ui, entry))
        for line in menu.header():
            ui.write('  ' + line if line else '')
        if not entry.recorded:
            ui.write(
                '  '
                + ui.t(
                    '（检测结果；安装器未记录此部署）',
                    '(detected; not recorded by the installer)',
                )
            )
    if options.deployment is None:
        note_gone(ui, gone)
    return 0


def cmd_captcha_status(ui, entries, gone, options):
    """Which CAPTCHAs are selected and usable, and what a change from here
    still will do (manager/captcha_status.py)."""
    chosen = shown(ui, entries, gone, options)
    if chosen is None:
        return 1
    for number, entry in chosen:
        ui.title(f'{number}. ' + describe(ui, entry))
        captcha_status.show(ui, target_of(entry))
    if options.deployment is None:
        note_gone(ui, gone)
    return 0


def cmd_doctor(ui, entries, gone, options):
    entry = pick(ui, entries, options)
    if entry is None:
        return 1
    # As before v0.14.2: 0 when the check was carried out; its findings are the output.
    health.show(ui, target_of(entry))
    return 0


def cmd_limits(ui, entries, gone, options):
    if options.arg not in (None, 'status'):
        ui.error(ui.t('用法：limits [status]', 'Usage: limits [status]'))
        return 2
    entry = pick(ui, entries, options)
    if entry is None:
        return 1
    ui.title(ui.t('限流与资源保护', 'Rate limiting & resource protection'))
    return 0 if tui.show_limits(ui, target_of(entry)) else 1


def cmd_logs(ui, entries, gone, options):
    entry = pick(ui, entries, options)
    if entry is None:
        return 1
    source = 'service' if options.arg is None else options.arg
    if source not in logs.SOURCES:
        ui.error(ui.t('日志来源：', 'Log source: ') + ', '.join(logs.SOURCES))
        return 2
    return 0 if tui.show_log(ui, target_of(entry), source, options.lines, options.follow) else 1


def cmd_config(ui, entries, gone, options):
    if options.arg == 'language':
        if options.value not in ('zh', 'en'):
            ui.error('config language zh|en')
            return 2
        tui.save_config({**tui.load_config(), 'lang': options.value})
        ui.ok(ui.t('语言已设置为 ', 'Language set to ') + options.value)
        return 0
    if options.arg is not None:
        ui.error(ui.t('未知配置项：', 'Unknown setting: ') + options.arg)
        return 2
    ui.title(ui.t('配置', 'Configuration'))
    ui.write('  ' + ui.t('语言：', 'Language: ') + ui.lang)
    ui.write('  ' + ui.t('管理命令：', 'Command: ') + str(command.launcher_path()))
    ui.write('  ' + ui.t('部署记录：', 'Deployment records: ') + str(command.registry_path()))
    ui.write('  ' + ui.t('操作日志：', 'Operation logs: ') + str(tui.STATE / 'logs'))
    records = {command.key(r): r for r in command.load()}
    for i, entry in enumerate(entries, 1):
        ui.write(f'  {i}. {describe(ui, entry)}')
        record = records.get((entry.kind, str(entry.path), entry.service, entry.unit))
        if record:
            version = version_of(record['destination'])
            ui.write(
                '     '
                + ui.t('扩展目录：', 'Extension: ')
                + record['destination']
                + (f' (v{version})' if version else '')
            )
    note_gone(ui, gone)
    ui.write(
        '  '
        + ui.t(
            '安全设置在网页安全控制台中修改；登录验证码也可在此启用、停用或恢复（electerm-captcha help）。',
            'Security settings are changed in the web security console; sign-in CAPTCHAs can also be switched on, off '
            'and back from here (electerm-captcha help).',
        )
    )
    return 0


def installer_run(ui, options, target, args, title, tag):
    menu = tui.Menu(ui, options)
    menu.target = target
    return 0 if menu.run(args + (['--yes'] if options.yes else []), title, tag) else 1


def upgrade_args(target, tag):
    """An upgrade keeps components and permissions by itself: no options needed."""
    return [*target.base('upgrade'), '--version', tag]


def cmd_update(ui, entries, gone, options):
    entry = pick(ui, entries, options)
    if entry is None:
        return 1
    target = target_of(entry)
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
        tag = release.latest_tag() if options.arg is None else options.arg
    except common.InstallError as exc:
        ui.error(messages.explain(exc, ui.lang))
        return 1
    if not release.TAG.fullmatch(tag):
        ui.error(
            ui.t('请使用完整版本号，例如 v0.10.0。', 'Use an exact release tag, e.g. v0.10.0.')
        )
        return 2
    if options.arg is None and not release.newer(tag, 'v' + installed):
        ui.ok(ui.t('已是最新版本：v', 'Already up to date: v') + installed)
        return 0
    ui.write(
        ui.t('当前版本 v', 'Installed: v') + installed + ui.t('；目标版本 ', '; target: ') + tag
    )
    return installer_run(
        ui, options, target, upgrade_args(target, tag), ui.t('升级', 'Update'), tag
    )


def cmd_repair(ui, entries, gone, options):
    entry = pick(ui, entries, options)
    if entry is None:
        return 1
    target = target_of(entry)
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


def cmd_restart(ui, entries, gone, options):
    """install.py's restart: one plan, then CAPTCHA Plus must load again."""
    entry = pick(ui, entries, options)
    if entry is None:
        return 1
    target = target_of(entry)
    if target.kind == 'docker' and not target.service:
        ui.error(ui.t('无法确定 Electerm Web 服务。', 'Cannot determine the Electerm Web service.'))
        return 1
    if target.kind == 'source' and not target.unit:
        ui.error(
            ui.t(
                '此部署没有 systemd 服务；请用原来的方式重启。',
                'This deployment has no systemd service; restart it the way it was started.',
            )
        )
        return 1
    if not options.yes and not sys.stdin.isatty():
        ui.error(
            ui.t(
                '需要确认；在终端中运行，或加 --yes。',
                'Confirmation needed: run it in a terminal, or add --yes.',
            )
        )
        return 1
    return installer_run(
        ui, options, target, target.base('restart'), ui.t('重启服务', 'Restart'), None
    )


def cmd_recover_captcha(ui, entries, gone, options):
    """Another sign-in CAPTCHA when nobody can pass the configured one
    (manager/login_captcha.py): install.py's plan and confirmation."""
    # An empty name is no request to replace all of them.
    if options.arg is not None and options.arg not in login_captcha.NAMES:
        ui.error(ui.t('未知的验证码平台：', 'Unknown CAPTCHA provider: ') + options.arg)
        return 2
    entry = pick(ui, entries, options)
    if entry is None:
        return 1
    target = target_of(entry)
    args = target.base('recover-captcha') + (['--replace', options.arg] if options.arg else [])
    title = ui.t('更换登录验证码', 'Replace the Sign-in CAPTCHA')
    return installer_run(ui, options, target, args, title, None)


CAPTCHA_TITLES = {
    'enable-captcha': ('启用登录验证码', 'Switch a Sign-in CAPTCHA On'),
    'disable-captcha': ('停用登录验证码', 'Switch a Sign-in CAPTCHA Off'),
    'restore-captcha': ('恢复登录验证码', 'Take the Last CAPTCHA Change Back'),
}


def captcha_change(ui, entries, options):
    """--enable-captcha, --disable-captcha, --restore-captcha: install.py's plan
    and confirmation (manager/login_captcha.py)."""
    entry = pick(ui, entries, options)
    if entry is None:
        return 1
    target = target_of(entry)
    args = target.base(options.command)
    for provider in options.providers:
        args += ['--provider', provider]
    if options.temporary is not None:
        args += ['--temporary', options.temporary]
    return installer_run(ui, options, target, args, ui.t(*CAPTCHA_TITLES[options.command]), None)


def captcha_request(ui, options):
    """Make the CAPTCHA parameters, if there are any, the one command of this
    run. Returns what is wrong with them, checked before anything is looked
    at, or None. They are no commands by these names, and not in the menu."""
    given = [
        ('captcha-status', '--captcha-status', options.captcha_status),
        ('enable-captcha', '--enable-captcha', options.enable_captcha),
        ('disable-captcha', '--disable-captcha', options.disable_captcha),
        ('restore-captcha', '--restore-captcha', options.restore_captcha),
    ]
    used = [(command, flag) for command, flag, value in given if value]
    if not used:
        if options.temporary is None:
            return None
        return ui.t(
            '--temporary 只能与 --disable-captcha 一起使用。',
            '--temporary is used with --disable-captcha only.',
        )
    if len(used) > 1 or options.command:
        names = ', '.join(
            [flag for _, flag in used] + ([options.command] if options.command else [])
        )
        return ui.t('一次只能执行一项操作：', 'One operation at a time: ') + names
    options.command, options.captcha = used[0][0], True
    options.providers = options.enable_captcha or options.disable_captcha or []
    if options.temporary is not None and options.command != 'disable-captcha':
        return ui.t(
            '--temporary 只能与 --disable-captcha 一起使用。',
            '--temporary is used with --disable-captcha only.',
        )
    for provider in options.providers:
        if provider not in login_captcha.NAMES:
            return (
                ui.t('未知的验证码平台：', 'Unknown CAPTCHA provider: ')
                + provider
                + ui.t('；可用：', '; known: ')
                + ', '.join(login_captcha.NAMES)
            )
        if options.providers.count(provider) > 1:
            return ui.t('重复指定了同一平台：', 'The same provider was given twice: ') + provider
    if options.command == 'enable-captcha' and len(options.providers) > 1:
        return ui.t('一次只能启用一个平台。', 'One provider can be switched on at a time.')
    if options.temporary is None:
        if len(options.providers) > 1:
            return login_captcha.explain({'error': 'one-at-a-time'})
        return None
    low, high = login_captcha.MINUTES
    minutes = options.temporary
    if not (minutes.isascii() and minutes.isdecimal()) or not low <= int(minutes) <= high:
        return login_captcha.minutes_text()
    return None


def cmd_uninstall(ui, entries, gone, options):
    """install.py's uninstall plan and its single confirmation (or --yes)."""
    entry = pick(ui, entries, options)
    if entry is None:
        return 1
    return installer_run(
        ui,
        options,
        target_of(entry),
        target_of(entry).base('uninstall'),
        ui.t('卸载', 'Uninstall'),
        None,
    )


def parse(argv):
    # No abbreviations: a shortened option must not become a change.
    parser = argparse.ArgumentParser(prog='electerm-captcha', add_help=False, allow_abbrev=False)
    parser.add_argument('command', nargs='?')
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
    parser.add_argument('--captcha-status', action='store_true')
    parser.add_argument('--enable-captcha', action='append', metavar='PROVIDER')
    parser.add_argument('--disable-captcha', action='append', metavar='PROVIDER')
    parser.add_argument('--temporary', metavar='MINUTES')
    parser.add_argument('--restore-captcha', action='store_true')
    parser.set_defaults(captcha=False, providers=[])
    return parser.parse_args(argv)


def main(argv=None):
    try:
        options = parse(sys.argv[1:] if argv is None else argv)
    except SystemExit:
        print(help_text(language(None)), file=sys.stderr)
        return 2
    ui = tui.UI(Console(), language(options.lang), False)
    # The installer's own texts (manager/lang.py) in the same language.
    os.environ['CAPTCHA_PLUS_LANG'] = ui.lang
    if options.help:
        options.command = 'help'
    elif (problem := captcha_request(ui, options)) is not None:
        ui.error(problem)
        return 2
    options.command = 'menu' if options.command is None else options.command
    if options.command not in (CAPTCHA if options.captcha else COMMANDS):
        ui.error(ui.t('未知命令：', 'Unknown command: ') + options.command)
        ui.write(help_text(ui.lang))
        return 2
    if options.command == 'help':
        ui.write(help_text(ui.lang))
        return 0
    if not 1 <= options.lines <= 10000:
        ui.error('-n 1-10000')
        return 2
    if options.deployment is not None and inventory.blank(options.deployment):
        # Before anything is looked at, also for commands that take no deployment.
        ui.error(unnamed(ui))
        return 1
    listing = options.command != 'menu' or options.deployment is not None
    entries, gone = inventory.listed() if listing else ([], [])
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
        if options.deployment is not None:
            entry = pick(ui, entries, options)
            if entry is None:
                return 1
            target = target_of(entry)
        return tui.main(menu_args, target)
    try:
        if options.command in CAPTCHA_TITLES:
            return captcha_change(ui, entries, options)
        handler = globals()['cmd_' + options.command.replace('-', '_')]
        return handler(ui, entries, gone, options)
    except (EOFError, KeyboardInterrupt):
        ui.write('')
        return 1
    except (common.InstallError, OSError, subprocess.SubprocessError, ValueError) as exc:
        ui.error(messages.explain(exc, ui.lang))
        return 1


if __name__ == '__main__':
    sys.exit(main())
