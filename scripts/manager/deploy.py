"""Stage, activate, restore and prune extension releases."""

import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

from . import common

REPO = 'https://github.com/nljie1103/electerm-web-captcha-plus.git'
MARKER = '.captcha-plus-managed'
# Written into an installation after it passed the HTTP health check; a
# retired copy that carries it is a known-good backup.
HEALTHY = '.captcha-plus-healthy'
# Written into a candidate that failed and was moved aside; never pruned.
FAILED = '.captcha-plus-failed-candidate'
DEFAULT_KEEP_BACKUPS = 2


def ref_for(version):
    if version:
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
        return version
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
        # JRE proves it was enabled; a usable system Java needs no installation.
        wanted = tianai or bool(
            old_runtime
            and ((old_runtime / 'tianai-enabled').is_file() or (old_runtime / 'jre').exists())
        )
        check = 'node scripts/check-runtime.js'
        setup = check + " && echo 'Tianai: existing Java ready; skip setup' || npm run setup"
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
                '--entrypoint',
                'sh',
                docker_image,
                '-c',
                'npm ci --include=dev'
                + (' && (' + setup + ')' if wanted else '')
                + ' && npm prune --omit=dev'
                # The fallback character CAPTCHA works on this platform.
                + ' && node scripts/check-fallback.js',
            ]
            common.run(*args)
            runtime = stage / '.runtime'
            if runtime.is_dir():
                for item in [runtime, *runtime.rglob('*')]:
                    if not item.is_symlink():
                        item.chmod(item.stat().st_mode | (0o055 if item.is_dir() else 0o044))
        else:
            common.run('npm', 'ci', '--include=dev', cwd=stage)
            if wanted:
                if subprocess.run(['node', 'scripts/check-runtime.js'], cwd=stage).returncode == 0:
                    print('Tianai: existing Java ready; skip setup')
                else:
                    common.run('npm', 'run', 'setup', cwd=stage)
            # Build tools and test frameworks are not needed at runtime.
            common.run('npm', 'prune', '--omit=dev', cwd=stage)
            # The fallback character CAPTCHA works on this platform.
            common.run('node', 'scripts/check-fallback.js', cwd=stage)
        if wanted:
            (stage / '.runtime').mkdir(exist_ok=True)
            (stage / '.runtime/tianai-enabled').touch()
        common.require(
            all(
                (stage / name).is_file()
                for name in ('form.js', 'settings/native.js', 'settings/isolated-test.js')
            ),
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
        print('Failed candidate retained at:', failed)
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
        print('Removed', len(removed), 'older extension backup(s); kept the newest', keep)
    return removed


def version(path):
    return json.loads((path / 'package.json').read_text())['version']
