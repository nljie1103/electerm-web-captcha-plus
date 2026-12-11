#!/usr/bin/env python3
"""Run a command on a pseudo-terminal and answer its (y/N) prompts in order.

  answer.py y,y -- command [args...]

Grants are interactive by design. Each answer is sent only after its prompt
is printed, so no other process on the terminal can consume it. The session
is echoed to stdout. Exits with the command's status, or 124 after
ANSWER_TIMEOUT seconds (default 900) without output.
"""
import os
import pty
import select
import signal
import sys

PROMPT = b'(y/N)'


def main():
    if len(sys.argv) < 4 or sys.argv[2] != '--':
        sys.exit(__doc__)
    answers = [a for a in sys.argv[1].split(',') if a]
    command = sys.argv[3:]
    timeout = int(os.environ.get('ANSWER_TIMEOUT', '900'))
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp(command[0], command)
    pending = b''
    while True:
        ready, _, _ = select.select([fd], [], [], timeout)
        if not ready:
            os.kill(pid, signal.SIGKILL)
            print('\nanswer.py: no output for', timeout, 'seconds', file=sys.stderr)
            sys.exit(124)
        try:
            data = os.read(fd, 4096)
        except OSError:
            break
        if not data:
            break
        sys.stdout.buffer.write(data)
        sys.stdout.flush()
        pending += data
        while PROMPT in pending:
            pending = pending[pending.index(PROMPT) + len(PROMPT):]
            # An unexpected extra prompt gets the default (empty) answer.
            os.write(fd, (answers.pop(0) if answers else '').encode() + b'\n')
        pending = pending[-len(PROMPT):]
    _, status = os.waitpid(pid, 0)
    if answers:
        print('\nanswer.py: unused answers:', ','.join(answers), file=sys.stderr)
        sys.exit(3)
    sys.exit(os.waitstatus_to_exitcode(status))


if __name__ == '__main__':
    main()
