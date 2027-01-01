"""Which listening sockets of this host belong to one deployment.

Several deployments may use one port on different addresses, and a service
that is stopped, or could not get its address, leaves the port to somebody
else. A port alone therefore says nothing about whose it is. Two things do:

  the process    a socket held by a process of this deployment's own unit,
                 container or directory is its own, and one held by any other
                 process is not;
  the address    where this user may not look at the processes, a socket on
                 exactly the address the deployment is configured for is
                 taken for its own, and said to be known by that only.

Read-only and without sudo: the kernel's socket list, process directories,
control groups and /etc/hosts. No name is looked up in DNS.
"""

import ipaddress
import os
import socket
import struct
from contextlib import suppress
from pathlib import Path
from typing import NamedTuple

PROC = Path('/proc')
CGROUPS = Path('/sys/fs/cgroup')
HOSTS = Path('/etc/hosts')
WILDCARD = ('0.0.0.0', '::')


class Socket(NamedTuple):
    address: str
    inode: int
    uid: int


def _address(raw):
    """An address of /proc/net/tcp or tcp6 (words in host order) as text."""
    data = bytes.fromhex(raw)
    data = b''.join(struct.pack('>I', struct.unpack('=I', data[i : i + 4])[0]) for i in range(0, len(data), 4))  # fmt: skip
    return plain(socket.inet_ntop(socket.AF_INET if len(data) == 4 else socket.AF_INET6, data))


def plain(address):
    """An address in its one spelling; IPv4 inside IPv6 as IPv4. Raises
    ValueError for anything else, a name for example."""
    found = ipaddress.ip_address(address)
    return str(getattr(found, 'ipv4_mapped', None) or found)


def sockets(port, proc=None):
    """[Socket] accepting connections on port, or None when the kernel's list
    cannot be read. A host without IPv6 has no list for it."""
    out = []
    for name in ('tcp', 'tcp6'):
        try:
            rows = ((proc or PROC) / 'net' / name).read_text().splitlines()[1:]
        except FileNotFoundError:
            if name == 'tcp6':
                continue
            return None
        except OSError:
            return None
        for row in rows:
            fields = row.split()
            # 0A: LISTEN
            if len(fields) > 9 and fields[3] == '0A':
                address, _, number = fields[1].partition(':')
                if int(number, 16) == port:
                    out.append(Socket(_address(address), int(fields[9]), int(fields[7])))
    return sorted(set(out))


def accepted(host):
    """The addresses a service configured with HOST=host may listen on, one of
    them in the end: '' is every interface; a name is what this host's own
    file says. Empty when that is not known here."""
    if host == '':
        return ('::', '0.0.0.0')
    try:
        return (plain(host),)
    except ValueError:
        pass
    names = [host.lower()]
    found = []
    with suppress(OSError):
        for line in HOSTS.read_text().splitlines():
            fields = line.partition('#')[0].lower().split()
            if names[0] in fields[1:]:
                with suppress(ValueError):
                    found.append(plain(fields[0]))
    if names == ['localhost']:
        found += ['127.0.0.1', '::1']
    return tuple(dict.fromkeys(found))


# Processes ------------------------------------------------------------------


def members(group):
    """The processes of a control group and those below it."""
    out = set()
    for root in (CGROUPS, CGROUPS / 'systemd', CGROUPS / 'unified'):
        folder = root / group.lstrip('/')
        if group.strip('/') and folder.is_dir():
            for found in [folder / 'cgroup.procs', *folder.glob('**/cgroup.procs')]:
                with suppress(OSError):
                    out.update(int(pid) for pid in found.read_text().split())
    return out


def group_of(pid):
    """The control groups of a process, as one text ('' when it is gone)."""
    try:
        return (PROC / str(pid) / 'cgroup').read_text()
    except OSError:
        return ''


def of_unit(unit, command):
    """The processes of a systemd unit, an empty set when it has none, or None
    when systemd does not say. command(*args) returns its output."""
    shown = dict(
        line.split('=', 1)
        for line in command(
            'systemctl', 'show', unit, '-p', 'MainPID', '-p', 'ControlGroup'
        ).splitlines()
        if '=' in line
    )
    if 'MainPID' not in shown:
        return None
    found = members(shown.get('ControlGroup', ''))
    main = shown['MainPID']
    if main.isdecimal() and int(main) > 0:
        found.add(int(main))
    return found


def of_container(info):
    """The processes of a running container, or None where this host cannot
    see them: a remote Docker has the same numbers for other processes."""
    pid = (info.get('State') or {}).get('Pid')
    groups = group_of(pid) if pid else ''
    if not info.get('Id') or info['Id'] not in groups:
        return None
    out = {pid}
    for line in groups.splitlines():
        path = line.split(':', 2)[-1]
        if info['Id'] in path:
            out |= members(path)
    return out


def held(pids):
    """(inodes of the sockets these processes hold, whether every one of them
    could be looked at)."""
    inodes, complete = set(), bool(pids)
    for pid in pids:
        try:
            for name in os.listdir(PROC / str(pid) / 'fd'):
                with suppress(FileNotFoundError):
                    link = os.readlink(PROC / str(pid) / 'fd' / name)
                    if link.startswith('socket:['):
                        inodes.add(int(link[8:-1]))
        except FileNotFoundError:
            # Ended since.
            continue
        except OSError:
            complete = False
    return inodes, complete


def holders(inodes):
    """{inode: [process]} for the processes this user may look at."""
    out = {}
    for entry in PROC.iterdir():
        if entry.name.isdecimal():
            for inode in held([int(entry.name)])[0] & inodes:
                out.setdefault(inode, []).append(int(entry.name))
    return out


def started_in(pid, path):
    try:
        return os.path.realpath(PROC / str(pid) / 'cwd') == os.path.realpath(path)
    except OSError:
        return False


# Whose they are ---------------------------------------------------------------


def judged(found, pids=None, path=None):
    """[(Socket, True: its own, False: somebody else's, None: not known)].

    pids: the processes of its unit or container; none at all hold nothing.
    path: for a service started by hand, the directory it is started in."""
    if pids is not None:
        inodes, complete = held(pids)
        users = set()
        for pid in pids:
            with suppress(OSError):
                users.add((PROC / str(pid)).stat().st_uid)
        return [
            (s, True if s.inode in inodes else False if complete or not pids or (users and s.uid not in users) else None)
            for s in found
        ]  # fmt: skip
    if path is None:
        return [(s, None) for s in found]
    seen = holders({s.inode for s in found})
    return [
        (s, any(started_in(p, path) for p in seen[s.inode]) if s.inode in seen else None)
        for s in found
    ]


def on_this_host(address):
    """Whether address is one of this host's own: what it would send there
    itself comes from that same address. Nothing is sent."""
    found = ipaddress.ip_address(address)
    if found.is_loopback:
        return True
    family = socket.AF_INET6 if found.version == 6 else socket.AF_INET
    try:
        with socket.socket(family, socket.SOCK_DGRAM) as probe:
            probe.connect((address, 9))
            return plain(probe.getsockname()[0]) == plain(address)
    except OSError:
        return False


def clash(wanted, taken):
    """Whether a socket on one of the addresses `taken` keeps a service from
    listening on, or answers in place of one meant for, the addresses `wanted`."""
    return any(serves(t, w, True) or serves(w, t, True) for w in wanted for t in taken)


def serves(bound, address, dual=False):
    """Whether a socket on `bound` answers connections to `address`. dual: '::'
    takes IPv4 as well, as Node.js opens it; Docker opens one for each."""
    if bound == address:
        return True
    version = ipaddress.ip_address(address).version
    if bound == '0.0.0.0':
        return version == 4 and on_this_host(address)
    return bound == '::' and (version == 6 or dual) and on_this_host(address)
