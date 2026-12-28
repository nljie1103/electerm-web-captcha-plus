"""The loaded Nginx files, looked at before a plan names them.

Only root may be able to change them. The installer runs as an ordinary
administrator, and BT/aaPanel closes its site directories to everyone but
root (mode 600, again every hour), as this extension closes its private
includes. A file there is looked at with the administrator's sudo, with the
same demands as any other; a plan never names one that was not looked at.
The root helper repeats every check as root before it changes anything.
"""

import stat
import subprocess
from pathlib import Path

import proxy_config
from manager import common

LAYOUTS = {
    proxy_config.SYSTEM_CONFIG / 'nginx.conf': 'system',
    proxy_config.PANEL_CONFIG / 'nginx.conf': 'panel',
}


def closed(path):
    """Whether this user may not look at path, or at what it links to."""
    try:
        Path(path).stat()
    except PermissionError:
        return True
    except OSError:
        pass  # Missing: the ordinary checks say so.
    return False


def as_root(*command):
    """The output lines of a command that only looks, run with the administrator's sudo."""
    try:
        return common.run('sudo', *command, capture=True).splitlines()
    except subprocess.CalledProcessError:
        raise common.InstallError(
            'An Nginx configuration file changed while it was looked at; run this again',
            'nginx-tree-untrusted',
        ) from None


def status(paths):
    """{path: (uid, gid, mode)} of paths themselves, not of what they link to."""
    paths = list(dict.fromkeys(str(p) for p in paths))
    lines = [line.split() for line in as_root('stat', '-c', '%u %g %f', '--', *paths)]
    common.require(len(lines) == len(paths), 'Unexpected answer about the Nginx files')
    return {p: (int(u), int(g), int(mode, 16)) for p, (u, g, mode) in zip(paths, lines)}


def resolved(paths):
    """{path: real path}, links followed."""
    paths = list(dict.fromkeys(str(p) for p in paths))
    lines = as_root('readlink', '-e', '--', *paths)
    common.require(
        len(lines) == len(paths) and all(line.startswith('/') for line in lines),
        'Unexpected answer about the Nginx files',
    )
    return dict(zip(paths, map(Path, lines)))


def refuse(path, place):
    """proxy_config.root_owned's own refusal for place, on the way to path."""
    raise proxy_config.ConfigError(
        'Nginx configuration must be root-owned and not writable by other users',
        'nginx-tree-untrusted',
        {
            'kind': 'tree-untrusted',
            'directive': str(place),
            'scope': None,
            'inherited': False,
            'file': str(path),
            'line': None,
            'remedy': 'Nginx reads this file as root, so only root may change it: '
            f'sudo chown root {place} && sudo chmod go-w {place}',
        },
    )


def root_owned_only(names):
    """{name: real path} of files only root can change; anything else is refused.

    Each file, whatever it links to and every directory above both must
    belong to root and not be writable by others.
    """
    names = [str(n) for n in names]
    found, hidden = {}, []
    for name in names:
        file = Path(name)
        if closed(file):
            hidden.append(name)
            continue
        proxy_config.root_owned(file.parent.resolve())
        proxy_config.root_owned(file.resolve())
        common.require(file.lstat().st_uid == 0, 'Untrusted configuration link')
        found[name] = file.resolve()
    if hidden:
        real = resolved([*hidden, *(Path(n).parent for n in hidden)])
        chains = {
            n: [p for end in (real[n], real[str(Path(n).parent)]) for p in (end, *end.parents)]
            for n in hidden
        }
        seen = status([*hidden, *(p for chain in chains.values() for p in chain)])
        for name, chain in chains.items():
            for place in chain:
                uid, _, mode = seen[str(place)]
                if uid != proxy_config.TRUSTED_UID or mode & 0o022:
                    refuse(name, place)
            common.require(
                seen[name][0] == proxy_config.TRUSTED_UID
                and stat.S_ISREG(seen[str(real[name])][2]),
                'Untrusted configuration link',
            )
            found[name] = real[name]
    return found


def layout(files, name):
    """proxy_config.config_layout, also where only root may look."""
    main = next(iter(files))
    if not closed(main) and not closed(name):
        return proxy_config.config_layout(files, name)
    common.require(name in files, 'Missing active Nginx configuration')
    real = root_owned_only([main, name])
    return LAYOUTS.get(real[main], 'custom'), real[name]
