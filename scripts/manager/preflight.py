"""Read-only inspection of a deployment, written into the run's execution plan.

Nothing here changes the host. Each function adds what it found and what the
run would do to a consent.Plan; install.py shows that plan once and runs it
only after the administrator accepts it.
"""

import getpass
import json
import os
from pathlib import Path

from . import common, deploy, host_env, persistence, systemd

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


DOWNGRADE = (
    '{target} 早于持久化保护，不能直接覆盖安装：先用当前版本卸载，再安装该版本 / '
    '{target} predates persistence and cannot replace this installation: uninstall with the '
    'current release first, then install {target}'
)


def tianai_state(destination, wanted):
    runtime = destination / '.runtime'
    if (runtime / 'tianai-enabled').is_file() or (runtime / 'jre').exists():
        return 'preserve'
    return 'install' if wanted else 'none'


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
        f'源码部署 / Source deployment: {host}'
        + (f' · systemd {unit}' if unit else ' · 已停止 / stopped (--stopped)'),
    )
    if args.action == 'uninstall':
        common.require(installed, 'No installer-managed extension to unregister.')
        plan.note('detected', f'扩展 / Extension: v{installed} · {destination}')
        if unit and persistence.state(unit, host, destination) != 'absent':
            plan.note('remove', f'启动保护 / startup guard {persistence.path(unit)}')
        plan.need(
            'extension',
            {'host': str(host), 'destination': str(destination), 'unit': unit, 'version': None},
            'remove',
            '从宿主注销 CAPTCHA Plus；扩展代码与安全配置数据库保留 / '
            'unregister CAPTCHA Plus from the host; its code and security database are kept',
        )
        if unit:
            plan.note(
                'restart',
                f'{unit}: 停止一次，注销后启动 / stopped once, started after unregistering',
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
        '扩展 / Extension: '
        + (f'v{installed}' if installed else '未安装 / not installed')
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
    describe_tianai(plan, tianai_state(destination, args.tianai), destination)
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
            'restart', f'{unit}: 停止一次，切换后启动 / stopped once, started after the switch'
        )
    plan.note('safety', SAFETY)
    plan.note(
        'safety',
        f'保留 {deploy.keep_backups(getattr(args, "keep_backups", None))} 个已验证的扩展备份 / '
        f'keeps {deploy.keep_backups(getattr(args, "keep_backups", None))} verified extension backups',
    )
    return host, destination, installed


def _existing(path):
    """The nearest existing directory at or above path (a plan runs before
    the deployment's directories exist)."""
    path = Path(path)
    while not path.exists() and path != path.parent:
        path = path.parent
    return path


def describe_tianai(plan, state, destination=None):
    if state != 'none' and destination is not None:
        from . import environment

        place = environment.assess(_existing(destination.parent))
        if place['state'] != 'supported':
            where = place['baota']['root'] if place['state'] == 'protected_environment' else None
            plan.note(
                'caution',
                (
                    '天爱：此位置不支持（宝塔管理目录 '
                    + where
                    + '），将跳过天爱；CAPTCHA Plus 照常安装 / '
                    'Tianai is not supported in this location (inside ' + where + ', a directory '
                    'tree BaoTa resets permissions on) and is skipped; CAPTCHA Plus installs as usual'
                )
                if where
                else (
                    '天爱：无法确认此位置，将跳过天爱；CAPTCHA Plus 照常安装 / Tianai: this location '
                    'could not be verified, so Tianai is skipped; CAPTCHA Plus installs as usual'
                ),
            )
            return
    if state == 'preserve':
        plan.note('preserve', '天爱 Java 运行时 / the existing Tianai Java runtime')
    elif state == 'install':
        plan.note(
            'install',
            '天爱 Java 运行时（扩展私有，经校验的内置 Java 21） / Tianai Java runtime (private to the extension: the verified bundled Java 21)',
        )


def docker(args, plan):
    """Plan the extension part of a Docker Compose run; returns (compose file, service, installed)."""
    from . import compose_registration, docker_install, standalone

    path, _, name, _ = docker_install.compose_base(args)
    home = path.parent / ('.captcha-plus-' + name)
    destination = home / 'extension'
    installed = installed_version(destination)
    registered, _ = compose_registration.status(path, home)
    alone = path.parent.name if standalone.is_record(path) else None
    plan.note(
        'detected',
        f'独立容器 / Standalone container: {alone}'
        if alone
        else f'Docker Compose: {path} · service {name}',
    )
    if args.action == 'uninstall':
        common.require(installed, 'No installer-managed extension to remove.')
        plan.need(
            'extension',
            {'compose': str(path), 'service': name, 'version': None},
            'remove',
            f'从容器 {alone} 移除 CAPTCHA Plus 挂载，其余配置不变；扩展数据保留 / '
            f'remove the CAPTCHA Plus mounts from container {alone}, keeping everything else; its data is kept'
            if alone
            else f'从 {path} 删除 CAPTCHA Plus 挂载（文件未被改动时恢复为安装前的备份）；扩展数据保留 / '
            f'remove the CAPTCHA Plus mounts from {path} (restoring the pre-install backup when the file is unchanged); its data is kept',
        )
        plan.note('restart', f'{name}: 重建容器一次 / container recreated once')
        return path, name, installed
    common.require(args.action != 'upgrade' or installed, 'Install first.')
    version = target_version(args)
    common.require(
        not (predates_persistence(version) and registered != 'absent'),
        DOWNGRADE.format(target=version),
    )
    plan.note(
        'detected',
        '扩展 / Extension: '
        + (f'v{installed}' if installed else '未安装 / not installed')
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
            f'新容器正常运行后才删除旧容器 / container {alone} is recreated as it is, with the CAPTCHA Plus mounts: '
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
    describe_tianai(plan, tianai_state(destination, args.tianai), destination)
    plan.note('restart', f'{name}: 重建容器一次 / container recreated once')
    plan.note('safety', SAFETY)
    return path, name, installed
