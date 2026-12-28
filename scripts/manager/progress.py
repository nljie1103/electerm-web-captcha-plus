"""What an administrator sees while an installer run works, and where the rest goes.

One line names each stage and one says how long it took; a longer wait says
that it goes on. What the programs behind it print (npm, the build, sudo,
visudo, Docker, systemd, Nginx) goes, redacted, to the operation log. When
one of them fails, its last lines are shown with the result.

Active only in a run an administrator started (install.py main). The host
services are not such a run: their journal is their log. With --verbose the
stages stay and every program writes to the terminal, as it does anywhere
progress is not active.
"""

import contextlib
import datetime
import os
import subprocess
import tempfile
import time

from . import lang
from .redaction import redact

# Seconds into a stage after which it is said that the work goes on; then
# once a minute.
STILL = (10, 30, 60)
TAIL_LINES = 15
_state = {}


def start(folder, action, verbose=False, append_to=None):
    """append_to: the log of the menu that started this run and appends to it
    as well; otherwise this run gets a log of its own in folder."""
    _state.clear()
    _state.update(began=time.monotonic(), idle=0, quiet=not verbose, path=None, tail=[])
    try:
        path = append_to
        if not path:
            made = [d for d in (folder, *folder.parents) if not d.exists()]
            folder.mkdir(parents=True, exist_ok=True, mode=0o700)
            _state['made'] = made
            stamp = datetime.datetime.now().strftime('%Y%m%d-%H%M%S')
            path = folder / f'{stamp}-{os.getpid()}-{action}.log'
        flags = os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW | (0 if append_to else os.O_CREAT)
        _state['log'] = os.fdopen(os.open(path, flags, 0o600), 'a', encoding='utf8')
        _state['path'] = str(path)
    except OSError:
        # Without a log the run is as quiet; a failure still shows its lines.
        _state['log'] = None


def stop():
    log = _state.get('log')
    _state.clear()
    if log:
        log.close()


def discard():
    """A cancelled run that changed nothing leaves no log either, nor the
    directories made for it."""
    made, log = _state.pop('made', None), _state.pop('log', None)
    if log:
        log.close()
    if made is None or not _state.get('path'):
        return
    with contextlib.suppress(OSError):
        os.unlink(_state.pop('path'))
        for folder in made:
            folder.rmdir()


def active():
    return bool(_state)


def quiet():
    return bool(_state.get('quiet'))


def path():
    return _state.get('path')


def write(text):
    """Into the operation log only."""
    log = _state.get('log')
    if log:
        log.write(redact(text))
        log.flush()


def show(text):
    print(text, flush=True)
    write(text + '\n')


def seconds(value, language=None):
    value = int(value)
    if value < 60:
        return lang.t(f'{value} 秒', f'{value} s', language)
    return lang.t(
        f'{value // 60} 分 {value % 60} 秒', f'{value // 60} min {value % 60} s', language
    )


def lasting(zh, en, value):
    """Words and a duration, each half in its own language."""
    return lang.t(zh + seconds(value, 'zh'), en + seconds(value, 'en'))


def stage(name, text):
    if not active() or _state.get('stage') == name:
        return
    end()
    show('==> ' + lang.pick(text))
    _state.update(stage=name, since=time.monotonic(), said=0)


def end(ok=True):
    """The stage under way is over: how long it took."""
    if _state.pop('stage', None) is None:
        return
    took = time.monotonic() - _state['since']
    words = ('完成，用时 ', 'done in ') if ok else ('未完成，用时 ', 'not completed, after ')
    show('    ' + lasting(*words, took))


def tick():
    """Called while waiting: says from time to time that the work goes on."""
    if not _state.get('stage'):
        return
    passed = time.monotonic() - _state['since']
    said = _state['said']
    due = STILL[said] if said < len(STILL) else STILL[-1] + 60 * (said - len(STILL) + 1)
    if passed >= due:
        _state['said'] = said + 1
        show('    ' + lasting('仍在进行，已用时 ', 'still working, ', passed))


@contextlib.contextmanager
def waiting():
    """The administrator is asked something: not a stage, not counted, and
    whatever asks may write to the terminal."""
    if not active():
        yield
        return
    end()
    at, quiet_before = time.monotonic(), _state['quiet']
    _state['quiet'] = False
    try:
        yield
    finally:
        _state['idle'] += time.monotonic() - at
        _state['quiet'] = quiet_before


def total():
    return seconds(time.monotonic() - _state['began'] - _state['idle']) if active() else None


def forget():
    """A program failed as it may: its lines explain nothing."""
    _state.pop('tail', None)


def last_output():
    """The last lines of the program that failed last."""
    return list(_state.get('tail') or ())


def run(args, cwd=None, capture=False, env=None):
    """subprocess.run for a quiet run: a CompletedProcess whose stdout is the
    captured text or None. Never raises for an exit status."""
    args = [str(a) for a in args]
    # sudo may ask for a password on the terminal: nothing is written over it.
    may_ask = args[0].endswith('sudo') and '-n' not in args[:4]
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        process = subprocess.Popen(
            args, cwd=cwd, env=env, stdout=out, stderr=err if capture else subprocess.STDOUT
        )
        try:
            while True:
                try:
                    process.wait(timeout=1)
                    break
                except subprocess.TimeoutExpired:
                    if not may_ask:
                        tick()
        except BaseException:
            # As subprocess.run: Ctrl+C reached the program too.
            with contextlib.suppress(subprocess.TimeoutExpired):
                process.wait(timeout=0.25)
            with contextlib.suppress(PermissionError):
                process.kill()
            process.wait()
            raise
        finally:
            # Captured output is data for the installer and may name secrets
            # (a container's environment): only its errors are kept.
            shown = err if capture else out
            shown.seek(0)
            text = shown.read().decode('utf8', 'replace')
            write(
                '$ '
                + ' '.join(args)
                + '\n'
                + text
                + ('' if text.endswith('\n') else '\n' * bool(text))
            )
        if process.returncode:
            _state['tail'] = [redact(line) for line in text.splitlines() if line.strip()][
                -TAIL_LINES:
            ]
        out.seek(0)
        stdout = out.read().decode('utf8', 'surrogateescape') if capture else None
        return subprocess.CompletedProcess(args, process.returncode, stdout)
