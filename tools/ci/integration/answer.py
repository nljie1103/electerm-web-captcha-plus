#!/usr/bin/env python3
"""Run a command on a pseudo-terminal and answer its (y/N) prompts in order.

  answer.py y -- command [args...]

Confirmations are interactive by design: (y/N), or the exact word a removal
asks for ("type UNINSTALL", "type PURGE"). Each answer is sent only after its
prompt is printed, so no other process on the terminal can consume it. The
number of answers is the number of confirmations the run must ask: a prompt
beyond them gets the empty answer (which cancels) and makes this exit 5,
unused answers exit 3, unless ANSWER_LENIENT=1 (for older releases whose
prompts are not under test). The count is printed as
"answer.py: confirmations asked: N". A sudo
password prompt (sudo.ws or sudo-rs) gets $CI_ADMIN_PASSWORD, as an
administrator would type it; sudo caches it for this terminal only. The
installer menu's own prompts (language, Select, Press Enter) get the comma-separated inputs of $ANSWER_MENU in order, and end of input
(which leaves the menu) once those are used up. The session is echoed to
stdout. Exits with the command's status, or 124 after ANSWER_TIMEOUT seconds
(default 900) without output.
"""

import os
import pty
import re
import select
import signal
import sys

PROMPT = re.compile(rb'\(y/N\)|type (?:UNINSTALL|PURGE); anything else cancels: ')
# '[sudo] password for deployer: ' (sudo.ws), '[sudo: authenticate] Password: ' (sudo-rs)
PASSWORD = re.compile(rb'\[sudo(?:\] password for [^:\n]*|: authenticate\] Password): ?\Z')
# The menu's prompts (scripts/tui.py), colors removed.
MENU = re.compile(
    '(?:语言 / Language \\[1\\]|Compose file or Electerm Web directory|Compose 文件或 Electerm Web 目录|Select|请选择|Number or version|编号或版本号|Press Enter to go back|按回车键返回)'
    '(?: \\[[^\\]\\n]*\\])?(?:: |：)\\Z'.encode()
)
ANSI = re.compile(rb'\x1b\[[0-9;]*m')


def main():
    if len(sys.argv) < 4 or sys.argv[2] != '--':
        sys.exit(__doc__)
    answers = [a for a in sys.argv[1].split(',') if a]
    menu = os.environ['ANSWER_MENU'].split(',') if os.environ.get('ANSWER_MENU') else []
    command = sys.argv[3:]
    timeout = int(os.environ.get('ANSWER_TIMEOUT', '900'))
    pid, fd = pty.fork()
    if pid == 0:
        os.execvp(command[0], command)
    pending = b''
    asked = extra = 0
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
        while found := PROMPT.search(pending):
            pending = pending[found.end() :]
            asked += 1
            # An unexpected extra prompt gets the default (empty) answer.
            extra += not answers
            os.write(fd, (answers.pop(0) if answers else '').encode() + b'\n')
        if PASSWORD.search(pending) and os.environ.get('CI_ADMIN_PASSWORD'):
            os.write(fd, os.environ['CI_ADMIN_PASSWORD'].encode() + b'\n')
            pending = b''
        if 'ANSWER_MENU' in os.environ and MENU.search(ANSI.sub(b'', pending)):
            # End of input (Ctrl-D) leaves the menu once the inputs are used up.
            os.write(fd, menu.pop(0).encode() + b'\n' if menu else b'\x04')
            pending = b''
        pending = pending[-200:]
    _, status = os.waitpid(pid, 0)
    print('\nanswer.py: confirmations asked:', asked)
    lenient = os.environ.get('ANSWER_LENIENT') == '1'
    if extra and not lenient:
        print('answer.py: unexpected extra confirmations:', extra, file=sys.stderr)
        sys.exit(5)
    if answers and not lenient:
        print('\nanswer.py: unused answers:', ','.join(answers), file=sys.stderr)
        sys.exit(3)
    sys.exit(os.waitstatus_to_exitcode(status))


if __name__ == '__main__':
    main()
