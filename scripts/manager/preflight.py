"""Read-only inspection of a deployment, written into the run's execution plan.

Nothing here changes the host. Each function adds what it found and what the
run would do to a consent.Plan; install.py shows that plan once and runs it
only after the administrator accepts it.
"""

import getpass
import json
import os
from pathlib import Path

from . import common, components, deploy, host_env, lang, persistence, systemd

SAFETY = (
    '先暂存并构建新版本，切换前备份当前扩展与宿主注册；服务未通过健康检查则自动回滚 / '
    'the new release is staged and built first; the current extension and host registration are '
    'backed up before the switch; a failed health check rolls back automatically'
)


def target_version(args):
    """The release this run installs: --version, else this checkout's own version."""
    if args.version:
        return args.version
    return 'v' + json.loads((common.ROOT / 'package.json').read_text())['version']


# The first release that keeps itself registered (persistence); an earlier one
# cannot run the startup guard or the host agent that this one installs.
PERSISTENT_RELEASE = (0, 9, 0)


def predates_persistence(version):
    try:
        return tuple(int(x) for x in version.lstrip('v').split('.')) < PERSISTENT_RELEASE
    except ValueError:
        return False


# The first release whose host task service has separate permissions.
CAPABILITIES_RELEASE = (0, 14, 2)
# The oldest release offered as a rollback target: from here on every release
# also verifies the signature of the next one. Earlier signed releases can
# still be named explicitly on the command line (--version).
ROLLBACK_RELEASE = (0, 14, 0)


def version_tuple(version):
    return tuple(int(x) for x in version.lstrip('v').split('.'))


def predates_capabilities(version):
    return version_tuple(version) < CAPABILITIES_RELEASE


def downgrade(args, installed):
    """Whether this run replaces the installed release with an earlier one."""
    return bool(installed) and version_tuple(target_version(args)) < version_tuple(installed)


DOWNGRADE = (
    '{target} 早于持久化保护，不能直接覆盖安装：先用当前版本卸载，再安装该版本 / '
    '{target} predates persistence and cannot replace this installation: uninstall with the '
    'current release first, then install {target}'
)


def source_unit(args, host):
    """The host's systemd service: --systemd, --stopped, or the only matching unit."""
    if args.systemd or args.stopped:
        return args.systemd
    from quick_install import systemd_candidates

    units = systemd_candidates(host)
    common.require(len(units) == 1, 'Specify --systemd UNIT (or stop the host and pass --stopped)')
    return units[0]


def destination_for(args, host):
    if args.extension_dir:
        return Path(os.path.abspath(Path(args.extension_dir).expanduser()))
    return host.parent / 'electerm-web-captcha-plus-installed'


def installed_version(destination):
    return deploy.version(destination) if deploy.managed(destination) else None


UNRESTRICTED_SUDO = (
    '{user} 可免密码以 root 身份运行任意命令，因此在此主机上，以该用户运行的一切（Electerm Web 进程、'
    '启用时的本地终端、在线更新工作进程）都等同于 root，本安装器授予的有限权限不会增加隔离。'
    '如需隔离，请移除该规则（例如 /etc/sudoers.d/90-cloud-init-users）或改用专用服务用户，'
    '见 docs/install.zh-CN.md / '
    '{user} can run any command as root without a password, so everything that runs as this user '
    '(the Electerm Web process, its local terminal when enabled, the online-update worker) is '
    'equivalent to root on this host; the narrow permissions this installer grants add no '
    'isolation. To isolate it, remove that rule (for example /etc/sudoers.d/90-cloud-init-users) '
    'or use a dedicated service user; see docs/install.md'
)


def privilege_caution(plan):
    """State plainly when the deployment user already has passwordless root."""
    if systemd.unrestricted_sudo():
        plan.note('caution', UNRESTRICTED_SUDO.format(user=getpass.getuser()))


def source(args, plan):
    """Plan the extension part of a source run; returns (host, destination, installed)."""
    host = host_env.detect_host(args.host)
    args.host = str(host)
    args.systemd = source_unit(args, host)
    destination = destination_for(args, host)
    installed = installed_version(destination)
    unit = args.systemd
    plan.note(
        'detected',
        lang.t('源码部署：', 'Source deployment: ')
        + str(host)
        + (f' · systemd {unit}' if unit else lang.t(' · 已停止', ' · stopped') + ' (--stopped)'),
    )
    if args.action == 'uninstall':
        common.require(installed, 'No installer-managed extension to unregister.')
        plan.note('detected', lang.t('扩展：', 'Extension: ') + f'v{installed} · {destination}')
        if unit and persistence.state(unit, host, destination) != 'absent':
            plan.note('remove', lang.t('启动保护 ', 'startup guard ') + str(persistence.path(unit)))
        plan.need(
            'extension',
            {'host': str(host), 'destination': str(destination), 'unit': unit, 'version': None},
            'remove',
            '从宿主注销 CAPTCHA Plus / unregister CAPTCHA Plus from the host',
        )
        if unit:
            plan.note(
                'restart',
                unit
                + ' · '
                + lang.t('停止一次，注销后启动', 'stopped once, started after unregistering'),
            )
        return host, destination, installed
    common.require(args.action != 'upgrade' or installed, 'Install first.')
    common.require(
        not destination.exists() or installed,
        'Installation directory exists and is not managed.',
    )
    host_env.check_source_auth(host, args.auth_configured)
    privilege_caution(plan)
    version = target_version(args)
    guard = persistence.state(unit, host, destination) if unit else None
    common.require(
        not (predates_persistence(version) and guard not in (None, 'absent')),
        DOWNGRADE.format(target=version),
    )
    plan.note(
        'detected',
        lang.t('扩展：', 'Extension: ')
        + (f'v{installed}' if installed else lang.t('未安装', 'not installed'))
        + f' → {version}',
    )
    plan.need(
        'extension',
        {'host': str(host), 'destination': str(destination), 'unit': unit, 'version': version},
        'upgrade' if installed else 'install',
        f'CAPTCHA Plus {version} → {destination}',
    )
    plan.note(
        'preserve',
        "宿主程序、.env、数据目录与扩展的安全配置 / the host, its .env and data, and the extension's security settings",
    )
    describe_scope(plan, args, installed, source_version(host))
    describe_tianai(plan, destination, args.tianai)
    if unit and not predates_persistence(version):
        plan.note(
            'preserve' if guard == 'current' else 'install',
            f'启动保护 {persistence.path(unit)}：每次启动前恢复缺失的注册，宿主不再执行 CAPTCHA Plus 时拒绝启动，'
            '启动后 CAPTCHA Plus 未响应则停止服务 / '
            f'startup guard {persistence.path(unit)}: every start restores a missing registration, refuses a host '
            'that would no longer enforce CAPTCHA Plus, and stops the service if CAPTCHA Plus does not answer',
        )
    elif not unit:
        plan.note(
            'caution',
            '没有 systemd 服务：注册保存在宿主 config.js（git 更新与重新构建会保留），但没有启动保护 / '
            'no systemd service: the registration lives in the host config.js (kept by git updates and '
            'rebuilds) but there is no startup guard',
        )
    if unit:
        plan.note(
            'restart',
            unit + ' · ' + lang.t('停止一次，切换后启动', 'stopped once, started after the switch'),
        )
        slow = systemd.slow_stop(unit, destination)
        if slow:
            plan.note(
                'restart',
                lang.t(
                    f'这一次停止可能需要约 {slow} 秒：正在运行的 Electerm Web 收到停止信号后不会自行退出（上游行为），'
                    '需要等到该单元的停止时限；从 v0.16.0 起由 CAPTCHA Plus 在工作完成后结束服务，以后通常只需数秒',
                    f'this one stop can take about {slow} s: the Electerm Web now running does not exit when asked to '
                    "stop (upstream), so the unit's own limit passes first; from v0.16.0 on CAPTCHA Plus ends the "
                    'service when its work is finished, which usually takes seconds',
                ),
            )
    plan.note('safety', SAFETY)
    return host, destination, installed


def source_version(host):
    try:
        return json.loads((Path(host) / 'package.json').read_text())['version']
    except (OSError, ValueError, KeyError):
        return None


def describe_scope(plan, args, installed, host_version):
    """What every install, upgrade and rollback plan states: the host's version
    and that it stays, whose data is kept, how the release is verified."""
    plan.note(
        'detected',
        lang.t('Electerm Web 版本：', 'Electerm Web version: ')
        + (host_version or lang.t('未知', 'unknown')),
    )
    plan.note(
        'preserve',
        'Electerm Web 官方版本、管理员密码，以及无关的 Nginx 站点 / '
        'the official Electerm Web version, its administrator password and unrelated Nginx sites',
    )
    if installed and not (args.tianai or args.online_update or getattr(args, 'web_repair', False)):
        plan.note(
            'preserve',
            '已有组件与宿主授权的现状：未安装的不会安装，已撤销、已过期或已使用的授权不会恢复 / '
            'the components and host permissions as they are: nothing uninstalled is installed, and '
            'no revoked, expired or used permission is renewed',
        )
    if args.version:
        plan.note(
            'safety',
            f'{args.version} 下载后先校验发布签名，通过后才构建 / '
            f'the release signature of {args.version} is verified after the download, before anything is built',
        )
        if version_tuple(args.version) < ROLLBACK_RELEASE:
            plan.note(
                'caution',
                f'{args.version} 自身不校验后续版本的发布签名 / '
                f'{args.version} does not itself verify the signature of later releases',
            )
    else:
        from . import release

        tag = release.verified_checkout()
        plan.note(
            'safety' if tag else 'detected',
            f'{tag} 的发布签名已校验 / the release signature of {tag} is verified'
            if tag
            else '从本地源码目录安装，不是经签名校验的发布版本 / '
            'installing from a local checkout, not from a signature-verified release',
        )


def describe_tianai(plan, destination, wanted):
    """Whether the runtime can be used where the deployment is comes first,
    then what this run does about it."""
    present = components.runtime_present(destination)
    if not present and not wanted:
        plan.note(
            'preserve',
            '天爱 Java 运行时：未选择，不安装 / Tianai Java runtime: not selected, not installed',
        )
        return
    place = components.place(destination)
    if place['state'] != 'supported' and wanted:
        plan.note(
            'caution',
            lang.t(
                '安装或修复内置天爱：无法执行。',
                'Installing or repairing the built-in Tianai is not possible. ',
            )
            + components.unsupported(place)
            + lang.t('本计划只执行其余操作。', ' This plan carries out only the rest.'),
        )
    elif place['state'] != 'supported':
        # Chosen in an earlier release, and skipped as before.
        plan.note('detected', lang.t(*components.unsupported_text(place)[0]))
    elif present:
        plan.note('preserve', '天爱 Java 运行时 / the existing Tianai Java runtime')
    else:
        plan.note(
            'install',
            '天爱 Java 运行时（扩展私有，经校验的内置 Java 21）；不会因此成为必需的登录验证码 / '
            'Tianai Java runtime (private to the extension, the verified bundled Java 21); this does not '
            'make it a required sign-in CAPTCHA',
        )


def image_version(service):
    """The Electerm Web version an official image tag names, or None (latest)."""
    tag = (service.get('image') or '').split('@')[0].rpartition(':')[2]
    return tag if tag[:1].isdigit() else None


def running_version(path, name, project):
    """The Electerm Web version as the status of the deployment reads it: from
    the container, whose image tag may name none (latest, a digest)."""
    from .target import Target

    return Target('docker', path, service=name, project=project).host_version()


def docker(args, plan):
    """Plan the extension part of a Docker Compose run; returns (compose file, service, installed)."""
    from . import compose_registration, docker_install, standalone

    path, _, name, service = docker_install.compose_base(args)
    home = path.parent / ('.captcha-plus-' + name)
    destination = home / 'extension'
    installed = installed_version(destination)
    registered, _ = compose_registration.status(path, home)
    alone = path.parent.name if standalone.is_record(path) else None
    plan.note(
        'detected',
        lang.t('独立容器：', 'Standalone container: ') + alone
        if alone
        else f'Docker Compose: {path} · ' + lang.t('服务 ', 'service ') + name,
    )
    if args.action == 'uninstall':
        common.require(installed, 'No installer-managed extension to remove.')
        plan.need(
            'extension',
            {'compose': str(path), 'service': name, 'version': None},
            'remove',
            f'从容器 {alone} 移除 CAPTCHA Plus 挂载，其余配置不变 / '
            f'remove the CAPTCHA Plus mounts from container {alone}, keeping everything else'
            if alone
            else f'从 {path} 删除 CAPTCHA Plus 挂载（文件未被改动时恢复为安装前的备份） / '
            f'remove the CAPTCHA Plus mounts from {path} (restoring the pre-install backup when the file is unchanged)',
        )
        plan.note(
            'restart',
            name + ': ' + lang.t('重建容器一次', 'container recreated once'),
        )
        return path, name, installed
    common.require(args.action != 'upgrade' or installed, 'Install first.')
    owner = compose_registration.owner(path) if registered == 'edited' else None
    common.require(
        owner in (None, name),
        lang.t(
            f'此 Compose 文件中的服务 {owner} 已安装 CAPTCHA Plus；同一文件目前只支持为一个服务安装，未做任何更改',
            f'CAPTCHA Plus is already installed for the service {owner} of this Compose file; one service per file is '
            'supported, nothing was changed',
        ),
    )
    common.require(
        registered != 'edited',
        'The CAPTCHA Plus mounts in ' + str(path) + ' were edited; restore or remove them first',
    )
    if registered == 'absent' and not alone:
        compose_registration.writable(path)
        compose_registration.supported(path, name, home, os.geteuid() == 0)
    version = target_version(args)
    common.require(
        not (predates_persistence(version) and registered != 'absent'),
        DOWNGRADE.format(target=version),
    )
    plan.note(
        'detected',
        lang.t('扩展：', 'Extension: ')
        + (f'v{installed}' if installed else lang.t('未安装', 'not installed'))
        + f' → {version}',
    )
    plan.need(
        'extension',
        {'compose': str(path), 'service': name, 'version': version},
        'upgrade' if installed else 'install',
        f'CAPTCHA Plus {version} → {destination}',
    )
    if alone:
        plan.note(
            'install' if registered == 'absent' else 'preserve',
            f'容器 {alone} 按原有配置重建并加入 CAPTCHA Plus 挂载：名称、镜像、环境变量、数据卷、网络、端口和重启策略均不变，'
            f'新容器正常运行后才删除旧容器（记录：{path}） / container {alone} is recreated as it is, with the CAPTCHA Plus mounts: '
            'same name, image, environment, volumes, networks, ports and restart policy; the old container is '
            f'removed only once the new one runs (record: {path})',
        )
    elif registered == 'absent':
        plan.note(
            'install',
            f'在 {path} 的服务 {name} 中加入 CAPTCHA Plus 挂载（标记注释之间，其余内容不变，先备份）：'
            '面板重建、更新镜像或 docker compose up 都会保留 CAPTCHA Plus / '
            f'CAPTCHA Plus mounts in {path}, service {name} (between marker comments; nothing else changes; '
            'backed up first): rebuilds, image updates and docker compose up keep CAPTCHA Plus',
        )
    else:
        plan.note('preserve', f'{path} 中的 CAPTCHA Plus 挂载 / the CAPTCHA Plus mounts in {path}')
    if (home / docker_install.LEGACY_OVERRIDE).is_file():
        plan.note(
            'migrate',
            '旧版覆盖文件 compose.override.json（移入 backups/，不再需要） / the pre-0.9.0 override file (moved to backups/)',
        )
    plan.note(
        'preserve',
        "服务数据卷与 Compose 文件其余内容 / the service's data volume and the rest of the Compose file"
        if not alone
        else "容器的数据卷 / the container's volumes",
    )
    found = running_version(path, name, args.project_name)
    describe_scope(plan, args, installed, found or image_version(service))
    describe_tianai(plan, destination, args.tianai)
    plan.note('restart', name + ': ' + lang.t('重建容器一次', 'container recreated once'))
    plan.note('safety', SAFETY)
    return path, name, installed
