"""Every deployment on this host, once and in one order: for the chooser of the
menu, for `status` and its numbers, and for every command that needs one.

What the installer recorded (command.py) and what is found on the host now
(quick_install.py) are one list. An entry is an actual instance: one service
of a Compose file, one container started with `docker run`, or one source
host with its systemd unit. A file reached under two names is one entry; two
services of one file are two, whatever domain, name or port they share. The
order depends on nothing but the instances themselves, so an upgrade or a new
record does not renumber the others.

A number is only a way to point at the list as it is shown. It is resolved at
once; from then on the entry itself is used (its path with its service or
unit), so nothing can slip to another deployment when the list changes.
"""

import contextlib
import json
import os
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Optional

from . import command, common, host_compat, standalone
from .target import READ_ERRORS, Target


@dataclass(frozen=True)
class Entry:
    kind: str
    path: Path
    unit: Optional[str] = None
    service: Optional[str] = None
    recorded: bool = False

    @property
    def order(self):
        return self.kind != 'docker', str(self.path), self.service or '', self.unit or ''

    @property
    def name(self):
        """The service or unit that tells entries with the same path apart."""
        return self.service if self.kind == 'docker' else self.unit

    def target(self):
        return Target(self.kind, self.path, self.unit, self.service)


def exists(path):
    try:
        return path.exists()
    except OSError:
        # Not for this user to see: that is not "gone".
        return True


def compose_services(path):
    """The Electerm Web services of a Compose file, or [None] when unknown."""
    try:
        text = common.run(*standalone.command(path), 'config', '--format', 'json', capture=True)
        return [
            name
            for name, service in json.loads(text).get('services', {}).items()
            if host_compat.OFFICIAL_IMAGE.fullmatch(service.get('image') or '')
        ] or [None]
    except READ_ERRORS:
        return [None]


def _found():
    """[(kind, path, [service or unit, or None when unknown])] on the host now."""
    import quick_install as detect

    out = []
    with contextlib.suppress(*READ_ERRORS):
        out += [('docker', p, compose_services(p)) for p in detect.compose_candidates()]
    with contextlib.suppress(*READ_ERRORS):
        hosts = detect.source_candidates()
        units = detect.systemd_units() if hosts else {}
        for host in hosts:
            names = [n for n, record in units.items() if detect.unit_matches_host(record, host)]
            out.append(('source', host, sorted(names) or [None]))
    return out


def _merged(entries, kind, path, names):
    """entries with what was found at one path: names that are known already
    change nothing, and a record without one belongs to the only one found."""
    known = [e for e in entries if (e.kind, e.path) == (kind, path)]
    if names == [None]:
        return entries if known else [*entries, Entry(kind, path)]
    field = 'service' if kind == 'docker' else 'unit'
    unnamed = next((e for e in known if e.name is None), None)
    if unnamed and len(names) == 1:
        entries = [e for e in entries if e != unnamed]
        if any(e.name == names[0] for e in known):
            return entries
        return [*entries, replace(unnamed, **{field: names[0]})]
    return entries + [
        Entry(kind, path, **{field: name}) for name in names if all(e.name != name for e in known)
    ]


def listed():
    """(entries, gone): every deployment, and the records whose files no longer
    exist. Those are told, never chosen, and take no number."""
    records = [
        Entry(r['kind'], Path(r['path']), r['unit'], r['service'], True) for r in command.load()
    ]
    entries = [e for e in records if exists(e.path)]
    gone = sorted((e for e in records if not exists(e.path)), key=lambda e: e.order)
    for kind, path, names in _found():
        entries = _merged(entries, kind, Path(command.canonical(path)), names)
    return sorted(entries, key=lambda e: e.order), gone


def blank(text):
    """Whether this names nothing. An empty path would mean the directory the
    command happens to run in, and with it a deployment nobody chose; "." says
    that directory on purpose."""
    return not text.strip()


def matching(entries, wanted):
    """The entries a number of the list or a path means: none, one, or several
    (a Compose file with several services)."""
    if blank(wanted):
        return []
    if wanted.isdecimal():
        return entries[int(wanted) - 1 : int(wanted)] if int(wanted) > 0 else []
    path = Path(os.path.realpath(Path(wanted).expanduser()))
    return [e for e in entries if e.path == path]


def installed(entry):
    """Whether CAPTCHA Plus is there to be managed. The files a standard
    uninstall leaves behind are not that; an installation that is recorded is,
    also when it is damaged or cannot be read."""
    try:
        return entry.recorded or bool(entry.target().registered())
    except (*READ_ERRORS, subprocess.SubprocessError):
        return True


def at(kind, path):
    """The entries of a path typed by the administrator."""
    path = Path(command.canonical(path))
    entries, _ = listed()
    found = [e for e in entries if (e.kind, e.path) == (kind, path)]
    if found:
        return found
    names = compose_services(path) if kind == 'docker' else [None]
    return _merged([], kind, path, names)
