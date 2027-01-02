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
import fcntl
import os
import signal
import stat
import struct
import subprocess
import sys
import tempfile
import termios
import time

from . import lang
from .redaction import redact

# Seconds into a stage after which it is said that the work goes on; then
# once a minute.
STILL = (10, 30, 60)
TAIL_LINES = 15
_state = {}


def start(folder, action, verbose=False, append_to=None, asks=False):
    """append_to: the log of the menu that started this run and appends to it
    as well; otherwise this run gets a log of its own in folder. asks: this
    run may ask its administrator something (see show)."""
    _state.clear()
    _state.update(began=time.monotonic(), idle=0, quiet=not verbose, path=None, tail=[], asks=asks)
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
    """A question and sudo's prompt are written to the terminal itself. A line
    that goes there by way of a menu, tee or a slow connection between programs
    can arrive after them and stand where the answer is typed. So in a run
    that may ask, the lines take the same way as the question."""
    if not (_state.get('asks') and direct(text + '\n')):
        print(text, flush=True)
    write(text + '\n')


def direct(text):
    """Write to the controlling terminal; False when there is none, or when
    standard output is a terminal already."""
    if sys.stdout.isatty():
        return False
    try:
        with open('/dev/tty', 'w', encoding='utf8') as terminal:
            terminal.write(text)
        return True
    except OSError:
        return False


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
    _state.update(stage=name, name=text, since=time.monotonic(), said=0)


def end(ok=True, writer=None):
    """The stage under way is over: which one, and how long it took. writer: the terminal
    itself, where a question follows at once. Standard output may be read and
    passed on by the menu, whose line would then come after the question."""
    if _state.pop('stage', None) is None:
        return
    took = time.monotonic() - _state['since']
    words = ('完成，用时 ', ': done in ') if ok else ('未完成，用时 ', ': not completed, after ')
    zh, en = (lang.pick(_state.get('name') or '', language) for language in ('zh', 'en'))
    text = '    ' + lasting(zh + words[0], en + words[1], took)
    if writer:
        writer.write(text + '\n')
        write(text + '\n')
    else:
        show(text)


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


def drained(limit=2.0):
    """Waits until what this run has printed was read, when standard output goes
    through a pipe (a menu, tee): a question that is written to the terminal
    itself would otherwise overtake it. Bounded, and no more than this can be
    known from here: what the reader does with it is the reader's."""
    with contextlib.suppress(OSError, ValueError):
        sys.stdout.flush()
        sys.stderr.flush()
        number = sys.stdout.fileno()
        if not stat.S_ISFIFO(os.fstat(number).st_mode):
            return
        end_at = time.monotonic() + limit
        while time.monotonic() < end_at:
            if not struct.unpack('i', fcntl.ioctl(number, termios.FIONREAD, b'\0' * 4))[0]:
                time.sleep(0.05)
                return
            time.sleep(0.02)


@contextlib.contextmanager
def waiting(writer=None):
    """The administrator is asked something: not a stage, not counted, and
    whatever asks may write to the terminal (writer, when it is open)."""
    if not active():
        drained()
        yield
        return
    end(writer=writer)
    drained()
    at, quiet_before = time.monotonic(), _state['quiet']
    _state['quiet'] = False
    try:
        yield
    finally:
        _state['idle'] += time.monotonic() - at
        _state['quiet'] = quiet_before


class Enduring:
    """Standard output that may lose its terminal or reader."""

    def __init__(self, stream):
        self.stream = stream

    def __getattr__(self, name):
        return getattr(self.stream, name)

    def write(self, text):
        with contextlib.suppress(OSError):
            return self.stream.write(text)
        return len(text)

    def flush(self):
        with contextlib.suppress(OSError):
            self.stream.flush()


def _terminated(_signal, _frame):
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    raise KeyboardInterrupt


@contextlib.contextmanager
def lasting_run():
    """What an installer run changes while it lasts for the whole process is as
    before after it (install.py main)."""
    handlers = {number: signal.getsignal(number) for number in (signal.SIGHUP, signal.SIGTERM)}
    streams = sys.stdout, sys.stderr
    try:
        yield
    finally:
        for number, handler in handlers.items():
            signal.signal(number, handler)
        if isinstance(sys.stdout, Enduring):
            sys.stdout, sys.stderr = streams


def endure():
    """Called where a change begins that must not stop halfway: a closed
    terminal or a lost connection no longer ends the run, also not by its next
    line of output, and being told to end rolls the change back first. The
    result is in the operation log."""
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    signal.signal(signal.SIGTERM, _terminated)
    sys.stdout, sys.stderr = Enduring(sys.stdout), Enduring(sys.stderr)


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
