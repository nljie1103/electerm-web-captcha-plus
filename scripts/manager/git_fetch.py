"""One release tag from GitHub, with an end to every wait.

git itself waits for ever for a server that says nothing. Here an attempt ends
when almost nothing arrives for half a minute, all of them together after the
given time, and only what may pass by itself is tried again: not a tag that does
not exist, nor a certificate that is refused. What arrives is checked by its
signature afterwards (signature.py); nothing here makes that weaker. Used by the
installer and by the update worker of the host.
"""

import contextlib
import os
import subprocess
import time

ATTEMPTS = 3
# Less than 1000 bytes a second for 30 seconds.
SLOW = {'GIT_HTTP_LOW_SPEED_LIMIT': '1000', 'GIT_HTTP_LOW_SPEED_TIME': '30'}
FINAL = (
    "couldn't find remote ref",
    'not found',
    'certificate',
    'authentication failed',
    'could not read username',
    'no space left',
    'permission denied',
    'read-only file system',
)


class FetchError(Exception):
    """kind: 'timeout', 'network' (it may work later) or 'refused' (it will not)."""

    def __init__(self, kind, detail=''):
        super().__init__(detail or kind)
        self.kind = kind


def fetch_tag(repo, url, tag, env=None, limit=300, retry=None, whole=False):
    """Fetches refs/tags/<tag> into repo or raises FetchError. retry(seconds)
    is told before each further attempt. whole: with its history, into a
    checkout that has one."""
    env = {
        **(os.environ if env is None else env),
        'GIT_TERMINAL_PROMPT': '0',
        'LC_ALL': 'C',
        **SLOW,
    }
    end = time.monotonic() + limit
    args = ['git', '-C', str(repo), 'fetch', '--quiet', '--no-tags']
    args += [*([] if whole else ['--depth', '1']), url, f'refs/tags/{tag}:refs/tags/{tag}']
    for number in range(1, ATTEMPTS + 1):
        try:
            subprocess.run(
                args,
                check=True,
                env=env,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.PIPE,
                timeout=max(1, end - time.monotonic()),
            )
            return
        except subprocess.TimeoutExpired:
            raise FetchError('timeout') from None
        except subprocess.CalledProcessError as exc:
            text = (exc.stderr or b'').decode('utf8', 'replace')
        last = ([line.strip() for line in text.splitlines() if line.strip()] or [''])[-1][:300]
        if any(word in text.lower() for word in FINAL):
            raise FetchError('refused', last)
        wait = 3 * 2 ** (number - 1)
        if number == ATTEMPTS or time.monotonic() + wait >= end:
            raise FetchError('network', last)
        # What a cut attempt left behind does not hinder the next one.
        for name in ('shallow.lock', f'refs/tags/{tag}.lock'):
            with contextlib.suppress(OSError):
                os.unlink(os.path.join(str(repo), '.git', name))
        if retry:
            retry(wait)
        time.sleep(wait)
