"""Where a deployment lives, and whether the local Tianai provider may run there.

BaoTa (BT Panel) resets the owner and mode of some directory trees on its
own schedule: class/jobs.py files_set_mode() runs `chown -R` and `chmod -R
600` on each of them (and `chmod -R go-w` on the panel tree). A Java runtime
inside such a tree loses its execute bit at the next run, so Tianai is not
supported there, whatever the modes are right now. CAPTCHA Plus itself and
the remote CAPTCHA providers are; nothing here blocks an installation.

assess() returns one of three states for a deployment directory:

  supported              outside every protected tree (BaoTa absent, or the
                         directory resolves outside its roots)
  protected_environment  the real path, after resolving symbolic links, is
                         inside a tree BaoTa resets
  unknown                the path cannot be resolved; never treated as safe

Paths are compared by components after resolving links, never as strings.
Only the real location counts: `chmod -R` does not follow a link it meets,
so a deployment reached through a link inside a protected tree but stored
outside it is not reset, and one stored inside is, whatever the link says.
The roots come from runtime/protected-paths.json; where BaoTa's own jobs.py
is readable, its recursive entries are added (it is only read).
"""

import contextlib
import json
import os
import re
import stat
from pathlib import Path

ROOTS_FILE = Path(__file__).resolve().parents[2] / 'runtime' / 'protected-paths.json'
STATES = ('supported', 'protected_environment', 'unknown')
JOBS_LIMIT = 2 * 1024 * 1024
# ["/www/server/panel/data", "", "root", 600, True]: path, file pattern,
# owner, mode, recursive. Only whole-tree entries (empty pattern) count.
JOBS_ENTRY = re.compile(
    r'\[\s*["\'](/[^"\'\s]*)["\']\s*,\s*["\']([^"\']*)["\']\s*,\s*["\'][^"\']*["\']\s*,'
    r'\s*\d+\s*,\s*True\s*\]'
)


def builtin(path=ROOTS_FILE):
    data = json.loads(Path(path).read_text())['baota']
    return data['marker'], list(data['roots'])


def jobs_roots(text):
    """The recursive, whole-tree entries of jobs.py's permission list."""
    found = []
    for match in JOBS_ENTRY.finditer(text):
        root, pattern = match.group(1), match.group(2)
        if not pattern and root not in found:
            found.append(root.rstrip('/') or '/')
    return found


def installed(marker):
    """Whether the panel's own file is there. Its directory is closed to
    ordinary users (mode 600): being refused means that the panel is there."""
    try:
        return stat.S_ISREG(os.stat(marker).st_mode)
    except PermissionError:
        return True
    except OSError:
        return False


def baota(marker=None, roots=None, read_limit=JOBS_LIMIT):
    """(present, source, roots): whether BaoTa is installed, where the roots
    came from ('jobs.py' or 'builtin') and the protected roots."""
    default_marker, default_roots = builtin()
    marker = Path(marker or default_marker)
    roots = list(roots if roots is not None else default_roots)
    if not installed(marker):
        return False, 'builtin', roots
    source = 'builtin'
    with contextlib.suppress(OSError, UnicodeDecodeError):
        with marker.open('rb') as f:
            text = f.read(read_limit).decode('utf8', 'replace')
        extra = jobs_roots(text)
        if extra:
            source = 'jobs.py'
            roots += [r for r in extra if r not in roots]
    return True, source, roots


def within(path, root):
    """True when path is root or below it (by components, not characters)."""
    path, root = Path(path).parts, Path(root).parts
    return len(path) >= len(root) and path[: len(root)] == root


def _forms(root):
    """A root as written and, if it exists, as resolved (a root can itself be
    reached through a link, for example /www -> /data/www)."""
    forms = [Path(os.path.abspath(root))]
    with contextlib.suppress(OSError, RuntimeError):
        real = Path(root).resolve(strict=True)
        if real not in forms:
            forms.append(real)
    return forms


def assess(directory, marker=None, roots=None):
    """The environment record of a deployment directory (JSON-safe)."""
    written = os.path.abspath(str(directory))
    try:
        real = Path(directory).resolve(strict=True)
    except (OSError, RuntimeError):
        return {'state': 'unknown', 'reason': 'path-unresolved', 'path': written}
    present, source, roots = baota(marker, roots)
    hit = None
    if present:
        for root in roots:
            if any(within(real, form) for form in _forms(root)):
                hit = root
                break
    return {
        'state': 'protected_environment' if hit else 'supported',
        'path': written,
        'canonical': str(real),
        'symlinked': str(real) != written,
        'baota': {'present': present, 'source': source, 'root': hit},
    }
