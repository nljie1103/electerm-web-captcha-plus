"""Stage, activate, restore and prune extension releases."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import common, environment, lang, report

REPO = 'https://github.com/nljie1103/electerm-web-captcha-plus.git'
MARKER = '.captcha-plus-managed'
# Written into an installation after it passed the HTTP health check; a
# retired copy that carries it is a known-good backup.
HEALTHY = '.captcha-plus-healthy'
# Written into a candidate that failed and was moved aside; never pruned.
FAILED = '.captcha-plus-failed-candidate'
DEFAULT_KEEP_BACKUPS = 2
TIANAI = '天爱验证码运行时 / Tianai CAPTCHA runtime'
TIANAI_FAILED = (
    'Java 运行时安装或自检失败；CAPTCHA Plus 不受影响，天爱暂不可用，原因见控制台 / '
    'the Java runtime setup or self-test failed; CAPTCHA Plus is not affected, Tianai is not '
    'available and the console shows the reason'
)


def tianai_skipped(place):
    """Why Tianai is not set up where this deployment lives."""
    if place['state'] == 'protected_environment':
        return lang.t(
            place['canonical']
            + ' 位于宝塔面板管理的目录 '
            + place['baota']['root']
            + ' 下，此处不支持天爱，已跳过；CAPTCHA Plus 与远程验证码照常安装',
            place['canonical']
            + ' is inside '
            + place['baota']['root']
            + ', a directory tree BaoTa resets permissions on. Tianai is not supported there and '
            'was skipped; CAPTCHA Plus and the remote providers are installed as usual. To use '
            'Tianai, deploy Electerm Web outside that tree.',
        )
    reason = str(place.get('reason'))
    return lang.t(
        '无法确认安装位置（' + reason + '），已跳过天爱；CAPTCHA Plus 照常安装',
        'the installation directory could not be verified ('
        + reason
        + '); Tianai was skipped and CAPTCHA Plus is installed as usual.',
    )


def ref_for(version):
    if version:
        from . import release

        common.require(
            re.fullmatch(r'v[0-9]+\.[0-9]+\.[0-9]+', version),
            'Use an exact release tag, e.g. v0.5.6.',
        )
        common.run(
            'git',
            '-C',
            common.ROOT,
            'fetch',
            '--no-tags',
            REPO,
            f'refs/tags/{version}:refs/tags/{version}',
        )
        # The verified commit, not the tag name: what is staged is what was
        # signed (manager/signature.py).
        return release.verified_commit(common.ROOT, version)
    return 'HEAD'


def stage_release(destination, ref, docker_image=None, tianai=False, previous=None):
    destination.parent.mkdir(parents=True, exist_ok=True)
    stage = Path(tempfile.mkdtemp(prefix='.captcha-plus-stage-', dir=destination.parent))
    try:
        with tempfile.TemporaryFile() as archive:
            # Code is written owner-only (0644/0755), whoever extracts it:
            # the management command refuses copies others can modify.
            subprocess.run(
                ['git', '-C', str(common.ROOT), '-c', 'tar.umask=022', 'archive', ref],
                stdout=archive,
                check=True,
            )
            archive.seek(0)
            subprocess.run(['tar', '-xf', '-', '-C', str(stage)], stdin=archive, check=True)
        stage.chmod(0o755)
        for marker in (HEALTHY, FAILED):
            (stage / marker).unlink(missing_ok=True)
        old_runtime = previous / '.runtime' if previous else None
        if old_runtime and old_runtime.is_dir():
            shutil.copytree(old_runtime, stage / '.runtime', symlinks=True)
        # Older releases did not record the optional setup choice. A private
        # JRE proves it was enabled.
        wanted = tianai or bool(
            old_runtime
            and ((old_runtime / 'tianai-enabled').is_file() or (old_runtime / 'jre').exists())
        )
        # Tianai never decides whether CAPTCHA Plus installs (only whether it
        # can be used): it is skipped where it is not supported and a failed
        # setup or self-test is reported, not fatal.
        place = environment.assess(destination.parent)
        tianai_step = None
        if wanted and place['state'] != 'supported':
            # Asked for and not possible; or already absent here, as before.
            report.record('failed' if tianai else 'skipped', TIANAI, tianai_skipped(place))
        elif wanted:
            check = 'node scripts/check-runtime.js'
            # A real start, challenge, idle stop and restart (Appendix E §10).
            tianai_step = (
                '(' + check + " && echo 'Tianai: existing Java ready; skip setup' || npm run setup)"
                ' && node scripts/check-tianai.js'
            )

        def in_stage(command, fatal=True):
            if docker_image:
                args = [
                    'docker',
                    'run',
                    '--rm',
                    '--user',
                    f'{os.getuid()}:{os.getgid()}',
                    '--mount',
                    f'type=bind,src={stage},dst=/work',
                    '-w',
                    '/work',
                    '-e',
                    'HOME=/tmp',
                    '-e',
                    'npm_config_cache=/tmp/npm-cache',
                    # The language of the scripts' own lines, when one was chosen.
                    '-e',
                    'CAPTCHA_PLUS_LANG',
                    '--entrypoint',
                    'sh',
                    docker_image,
                    '-c',
                    command,
                ]
            else:
                args = ['sh', '-c', command]
            if fatal:
                common.run(*args, cwd=stage)
                return True
            return (
                subprocess.run([str(a) for a in common.root_command(args)], cwd=stage).returncode
                == 0
            )

        in_stage('npm ci --include=dev')
        if tianai_step:
            if in_stage(tianai_step, fatal=False):
                report.record(
                    'kept' if old_runtime and not tianai else 'done',
                    TIANAI,
                    '已安装并通过自检 / installed, self-test passed',
                )
            else:
                report.record('failed', TIANAI, TIANAI_FAILED)
        # Build tools and test frameworks are not needed at runtime; the
        # fallback character CAPTCHA works on this platform.
        in_stage('npm prune --omit=dev && node scripts/check-fallback.js')
        runtime = stage / '.runtime'
        if docker_image and runtime.is_dir():
            # Readable by the container user (the runtime is created by the
            # installer's user). Explicit modes, at install only: directories
            # 0755, executables 0755, other files 0644; nothing changes modes
            # at runtime. A runtime that lost its modes (for example under a
            # BaoTa reset) was already replaced by the setup step above.
            for item in [runtime, *runtime.rglob('*')]:
                if item.is_symlink():
                    continue
                mode = item.stat().st_mode
                item.chmod(0o755 if item.is_dir() or mode & 0o100 else 0o644)
        if wanted:
            (stage / '.runtime').mkdir(exist_ok=True)
            (stage / '.runtime/tianai-enabled').touch()
        common.require(
            all(
                (stage / name).is_file()
                for name in ('form.js', 'settings/native.js', 'settings/isolated-test.js')
            )
            and any((stage / 'client').glob('form-*.js')),
            'Extension build missing.',
        )
        (stage / MARKER).write_text('Electerm Web CAPTCHA Plus installer\n')
        return stage
    except BaseException:
        shutil.rmtree(stage)
        raise


def managed(path):
    return path.is_dir() and not path.is_symlink() and (path / MARKER).is_file()


def reserve_backup(path):
    # Keep previous code and runtime for recovery; never remove host data.
    backup = Path(tempfile.mkdtemp(prefix=path.name + '-backup-', dir=path.parent))
    backup.rmdir()
    return backup


def activate(stage, destination):
    backup = None
    if destination.exists():
        common.require(
            managed(destination),
            'Refusing to overwrite an unmanaged installation: ' + str(destination),
        )
        backup = reserve_backup(destination)
        destination.rename(backup)
    try:
        stage.rename(destination)
    except BaseException:
        if backup:
            backup.rename(destination)
        raise
    return backup


def restore(destination, backup):
    if destination.exists():
        failed = reserve_backup(destination)
        destination.rename(failed)
        (failed / HEALTHY).unlink(missing_ok=True)
        (failed / FAILED).write_text('Failed installation candidate; kept for diagnosis.\n')
        print(lang.t('失败的候选版本保留在：', 'Failed candidate retained at: ') + str(failed))
    if backup:
        backup.rename(destination)


def keep_backups(value=None):
    raw = str(
        value
        if value is not None
        else os.environ.get('CAPTCHA_PLUS_KEEP_BACKUPS', DEFAULT_KEEP_BACKUPS)
    )
    common.require(
        raw.isdecimal() and 1 <= int(raw) <= 20, 'Backup retention must be between 1 and 20.'
    )
    return int(raw)


def mark_healthy(destination):
    (destination / HEALTHY).write_text('Passed the HTTP health check after installation.\n')


def prune_extension_backups(destination, keep):
    """After a verified installation, keep the newest `keep` retired copies.

    Only installer-managed siblings named <destination>-backup-* are
    considered. Failed candidates are never removed. The newest copy is
    always kept, so at least one recoverable backup remains.
    """
    keep = max(1, keep)
    candidates = []
    for entry in destination.parent.iterdir():
        if (
            not entry.name.startswith(destination.name + '-backup-')
            or entry.is_symlink()
            or not entry.is_dir()
        ):
            continue
        if not managed(entry) or (entry / FAILED).exists():
            continue
        # rename() updates ctime, so it orders copies by retirement time.
        candidates.append((entry.lstat().st_ctime_ns, entry))
    removed = []
    for _, entry in sorted(candidates, reverse=True)[keep:]:
        shutil.rmtree(entry)
        removed.append(entry.name)
    if removed:
        print(
            lang.t(
                f'已删除 {len(removed)} 个较早的扩展备份，保留最新 {keep} 个',
                f'Removed {len(removed)} older extension backup(s); kept the newest {keep}',
            )
        )
    return removed


def version(path):
    return json.loads((path / 'package.json').read_text())['version']
