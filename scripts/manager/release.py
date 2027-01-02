"""Exact releases from the official repository, for runs from an installed copy.

The installer stages a release with `git archive` from the checkout it runs
from. An installed copy (what the electerm-captcha command runs) is a plain
directory, so installs, upgrades and repairs started from it run the
installer of an exact release tag fetched into a private temporary
repository, the same way bootstrap.sh does. Nothing from a release is used
before its signature is verified (manager/signature.py).
"""

import re
import shutil
import subprocess
import tempfile
from contextlib import contextmanager
from pathlib import Path

from . import common, deploy, git_fetch, lang, progress, signature

TAG = re.compile(r'v([0-9]+)\.([0-9]+)\.([0-9]+)')


def checkout_available():
    """True when this code runs from a git checkout (bootstrap.sh or a clone)."""
    return (common.ROOT / '.git').exists()


def verified_checkout():
    """The release tag this checkout is, when its signature verifies and HEAD is
    exactly the signed commit; None for an installed copy or a working copy."""
    if not checkout_available():
        return None
    try:
        tag = 'v' + deploy.version(common.ROOT)
        commit = signature.verify_release(common.ROOT, tag)
        head = subprocess.run(
            ['git', '-C', str(common.ROOT), 'rev-parse', 'HEAD'],
            capture_output=True,
            text=True,
            check=True,
            timeout=60,
        ).stdout.strip()
        return tag if head == commit else None
    except (signature.SignatureError, OSError, ValueError, KeyError, subprocess.SubprocessError):
        return None


def tags(timeout=60):
    """Every vX.Y.Z tag of the official repository, newest first (needs the network)."""
    try:
        result = subprocess.run(
            ['git', 'ls-remote', '--tags', '--refs', deploy.REPO],
            capture_output=True,
            text=True,
            timeout=timeout,
            check=True,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise common.InstallError(
            'Could not list releases from GitHub (network required): ' + type(exc).__name__,
            'release-unreachable',
        ) from None
    versions = []
    for line in result.stdout.splitlines():
        ref = line.split('\t')[-1]
        match = TAG.fullmatch(ref.split('refs/tags/')[-1])
        if match:
            versions.append(tuple(int(x) for x in match.groups()))
    common.require(versions, 'No release tags found in ' + deploy.REPO)
    return ['v' + '.'.join(str(x) for x in v) for v in sorted(set(versions), reverse=True)]


def latest_tag(timeout=60):
    """The highest vX.Y.Z tag of the official repository (no network: InstallError)."""
    return tags(timeout)[0]


def newer(a, b):
    """True when release tag a is newer than b."""
    return tuple(int(x) for x in TAG.fullmatch(a).groups()) > tuple(
        int(x) for x in TAG.fullmatch(b).groups()
    )


def verified_commit(repo, tag, keys=signature.RELEASE_KEYS):
    """The commit of a downloaded release tag, once its signature is verified."""
    try:
        return signature.verify_release(repo, tag, keys)
    except signature.SignatureError as exc:
        raise common.InstallError(
            lang.t(
                '发布签名校验失败，未执行也未安装任何内容：',
                'The release signature could not be verified; nothing was run or installed: ',
            )
            + str(exc),
            'release-signature',
        ) from None


# Why, and what to do; each with a text of its own in messages.py.
NOT_DOWNLOADED = {
    'timeout': 'Could not download {} from GitHub: it took too long; check the network of this server and try again',
    'network': 'Could not download {} from GitHub: the connection failed three times; check the network, DNS and proxy of this server and try again',
    'refused': 'Could not download {} from GitHub: this release does not exist or the server was refused; check the version, the clock of this server and its proxy',
}


def _again(seconds):
    progress.show(
        '    '
        + lang.t(
            f'下载中断，{seconds} 秒后重试',
            f'The download was interrupted; trying again in {seconds} s',
        )
    )


def fetch(repo, tag, **options):
    """The release into a repository, or an InstallError that says what to do."""
    try:
        git_fetch.fetch_tag(repo, deploy.REPO, tag, retry=_again, **options)
    except git_fetch.FetchError as exc:
        raise common.InstallError(
            NOT_DOWNLOADED[exc.kind].format(tag), 'release-unreachable'
        ) from None


@contextmanager
def checkout(tag, timeout=300):
    """A private, detached checkout of exactly `tag`, verified; removed afterwards."""
    common.require(TAG.fullmatch(tag or ''), 'Use an exact release tag, e.g. v0.10.0.')
    work = Path(tempfile.mkdtemp(prefix='electerm-captcha-release-'))
    repo = work / 'repo'
    try:
        try:
            subprocess.run(['git', 'init', '--quiet', str(repo)], check=True, timeout=timeout)
            fetch(repo, tag, limit=timeout)
            commit = verified_commit(repo, tag)
            subprocess.run(
                [
                    'git',
                    '-C',
                    str(repo),
                    '-c',
                    'advice.detachedHead=false',
                    'checkout',
                    '--quiet',
                    '--detach',
                    commit,
                ],
                check=True,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as exc:
            raise common.InstallError(
                'Could not download '
                + tag
                + ' from GitHub (network required): '
                + type(exc).__name__,
                'release-unreachable',
            ) from None
        yield repo
    finally:
        shutil.rmtree(work, ignore_errors=True)
