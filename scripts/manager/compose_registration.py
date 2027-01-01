"""CAPTCHA Plus registered in the deployment's own Compose file.

The extension is mounted by the Compose file itself, so every way the
service is recreated (the panel's rebuild or image update button, `docker
compose up`, a host restart) brings CAPTCHA Plus back. The installer adds
four long-syntax bind mounts to the service's `volumes:` between two marker
comments and changes nothing else in the file (comments and formatting are
kept). A list written inline (`volumes: [ ... ]`) gets them inside its
brackets. A layout that cannot be extended this way is refused before
anything is asked or written (supported()). Every edit is checked with `docker compose config`: the resulting
service must equal the original one plus exactly these mounts, or nothing is
written. A backup of the file is kept, and uninstall restores it when the
file is unchanged since the installer wrote it.
"""

import hashlib
import json
import os
import re
import shutil
import tempfile
import time
from pathlib import Path
from typing import NamedTuple

from . import common, docker_host, lang, messages, standalone

DATA = '/home/electerm/data'
MOUNT = '/opt/electerm-captcha-plus'
CONTAINER_HOST = '/app/electerm-web'
HOST_STATE = '/opt/electerm-captcha-plus-host'
BEGIN = '# BEGIN Electerm Web CAPTCHA Plus: keeps CAPTCHA Plus loaded when the service is recreated; managed by its installer'
END = '# END Electerm Web CAPTCHA Plus'
STATE = 'registration.json'


def mounts(home, queue=True):
    """(source, target, read_only) of every mount the registration adds.

    queue: the console's private request folder for the root host agent
    (Docker hosts administered as root); without it the settings directory's
    online-update/ stays on the data volume (the user-level updater).
    """
    return [
        (home / 'extension', MOUNT, True),
        (home / 'extension' / 'docker-config.js', CONTAINER_HOST + '/config.js', True),
        (home / 'host', HOST_STATE, True),
    ] + ([(home / 'queue', docker_host.QUEUE_TARGET, False)] if queue else [])


def model(home, queue=True):
    """The mounts as `docker compose config --format json` prints them."""
    return [
        {
            'type': 'bind',
            'source': str(source),
            'target': target,
            **({'read_only': True} if read_only else {}),
            'bind': {'create_host_path': False},
        }
        for source, target, read_only in mounts(home, queue)
    ]


def block(home, indent, queue=True, newline='\n'):
    lines = [indent + BEGIN]
    for source, target, read_only in mounts(home, queue):
        lines += [
            indent + '- type: bind',
            indent + '  source: ' + json.dumps(str(source)),
            indent + '  target: ' + target,
        ]
        if read_only:
            lines.append(indent + '  read_only: true')
        lines += [indent + '  bind:', indent + '    create_host_path: false']
    lines.append(indent + END)
    return newline.join(lines) + newline


def inline_block(home, indent, queue=True, newline='\n', comma=True):
    """The same mounts as items of an inline list, the separator of the item
    before them included."""
    lines = [indent + BEGIN]
    items = mounts(home, queue)
    for i, (source, target, read_only) in enumerate(items):
        lines.append(
            indent
            + (', ' if comma and not i else '')
            + '{type: bind, source: '
            + json.dumps(str(source))
            + ', target: '
            + target
            + (', read_only: true' if read_only else '')
            + ', bind: {create_host_path: false}}'
            + (',' if i + 1 < len(items) else '')
        )
    lines.append(indent + END)
    return newline.join(lines) + newline


class Unsupported(common.InstallError):
    """The Compose file is written in a way the installer cannot extend safely."""


class Inline(NamedTuple):
    """Where an inline volumes list ends."""

    at: int  # the closing bracket
    comma: bool  # the last item still needs one after it
    indent: str
    newline: str


def _inline_end(text, start):
    """(position of the bracket that closes the list opened at start, whether an
    item precedes it without a comma), or None."""
    depth, last, i = 0, '', start
    while i < len(text):
        c = text[i]
        if c in '"\'':
            i += 1
            while i < len(text) and text[i] != c:
                i += 2 if c == '"' and text[i] == '\\' else 1
        elif c == '#' and text[i - 1] in ' \t\r\n':
            while i < len(text) and text[i] not in '\r\n':
                i += 1
            continue
        elif c in '[{':
            depth += 1
        elif c in ']}':
            depth -= 1
            if depth == 0:
                return (i, last not in '[,') if c == ']' else None
        if not c.isspace():
            last = c
        i += 1
    return None


def _indent(line):
    return len(line) - len(line.lstrip(' '))


def _content(line):
    s = line.strip()
    return bool(s) and not s.startswith('#')


def _key(line, indent):
    """The mapping key a block-style line opens at exactly this indent, else None."""
    if _indent(line) != indent:
        return None
    m = re.match(r'\s*(?:"([^"]+)"|\'([^\']+)\'|([A-Za-z0-9_.-]+))\s*:(.*)$', line.rstrip('\r\n'))
    if not m:
        return None
    rest = m.group(4).strip()
    if rest and not rest.startswith('#'):
        return (m.group(1) or m.group(2) or m.group(3), rest)
    return (m.group(1) or m.group(2) or m.group(3), '')


def _end(lines, start, indent):
    """Index after the last content line of the block opened at lines[start]."""
    last = start
    for i in range(start + 1, len(lines)):
        if not _content(lines[i]):
            continue
        if _indent(lines[i]) <= indent:
            break
        last = i
    return last + 1


def locate(text, service):
    """Where the service's volumes live: (lines, insert_at, indent, has_volumes_key,
    newline, indent of the key), or Inline."""
    if '\t' in text:
        raise Unsupported('Compose file indented with tabs')
    newline = '\r\n' if '\r\n' in text else '\n'
    lines = text.splitlines(keepends=True)
    if any(line.strip() == '---' for line in lines):
        raise Unsupported('Multi-document Compose file')
    tops = [i for i, line in enumerate(lines) if (_key(line, 0) or ('',))[0] == 'services']
    if len(tops) != 1 or _key(lines[tops[0]], 0)[1]:
        raise Unsupported('Expected one block-style services: mapping')
    top = tops[0]
    end_services = _end(lines, top, 0)
    children = [i for i in range(top + 1, end_services) if _content(lines[i])]
    if not children:
        raise Unsupported('Empty services mapping')
    svc_indent = _indent(lines[children[0]])
    found = [
        i
        for i in children
        if _key(lines[i], svc_indent) and _key(lines[i], svc_indent)[0] == service
    ]
    if len(found) != 1 or _key(lines[found[0]], svc_indent)[1]:
        raise Unsupported('Service ' + service + ' is not a block-style mapping')
    start = found[0]
    end = _end(lines, start, svc_indent)
    body = [i for i in range(start + 1, end) if _content(lines[i])]
    if not body:
        raise Unsupported('Empty service')
    key_indent = _indent(lines[body[0]])
    if any(lines[i].lstrip().startswith('<<') for i in body if _indent(lines[i]) == key_indent):
        raise Unsupported('Service uses YAML merge keys')
    vols = [
        i for i in body if _key(lines[i], key_indent) and _key(lines[i], key_indent)[0] == 'volumes'
    ]
    if len(vols) > 1:
        raise Unsupported('Duplicate volumes key')
    if not vols:
        return lines, end, ' ' * (key_indent + 2), False, newline, ' ' * key_indent
    v = vols[0]
    rest = _key(lines[v], key_indent)[1]
    if rest:
        begin = sum(map(len, lines[:v])) + lines[v].index(rest, lines[v].index(':'))
        found = _inline_end(text, begin) if rest.startswith('[') else None
        after = text[found[0] + 1 :].splitlines()[:1] if found else []
        if not found or (after and _content(after[0])):
            raise Unsupported('volumes: is not written as a list')
        return Inline(found[0], found[1], ' ' * (key_indent + 2), newline)
    items_end = v + 1
    dash = None
    for i in range(v + 1, end):
        if not _content(lines[i]):
            continue
        ind = _indent(lines[i])
        if ind < key_indent or (ind == key_indent and not lines[i].lstrip().startswith('- ')):
            break
        if dash is None:
            if not lines[i].lstrip().startswith('-'):
                raise Unsupported('volumes: is not a block-style sequence')
            dash = ind
        items_end = i + 1
    return (
        lines,
        items_end,
        ' ' * (dash if dash is not None else key_indent + 2),
        True,
        newline,
        None,
    )


def present(text):
    return BEGIN in text or END in text


def add(text, home, service, queue=True):
    """The Compose text with the registration added (textually; not yet verified)."""
    common.require(not present(text), 'Registration already present')
    place = locate(text, service)
    if isinstance(place, Inline):
        at, comma, indent, newline = place
        insert = newline + inline_block(home, indent, queue, newline, comma) + indent
        return text[:at] + insert + text[at:]
    lines, at, indent, has_key, newline, key_indent = place
    if at > 0 and not lines[at - 1].endswith(('\n', '\r')):
        lines[at - 1] += newline
    insert = block(home, indent, queue, newline)
    if not has_key:
        insert = key_indent + 'volumes:' + newline + insert
    return ''.join(lines[:at]) + insert + ''.join(lines[at:])


def supported(path, service, home, queue=True):
    """Raises Unsupported, with what the administrator can do, unless the
    registration can be added to this Compose file. Writes nothing."""
    try:
        locate(_read(path), service)
    except Unsupported as exc:
        raise Unsupported(
            messages.text(exc)
            + lang.t('。文件未被修改。请在 ', '. The file was not changed. In ')
            + str(path)
            + lang.t(
                f' 中把服务 {service} 的 volumes 写成每行一项的列表，或自行加入以下内容，然后重新运行：\n',
                f', write the volumes of service {service} as a list with one item per line, or add these '
                'lines to it yourself, then run this again:\n',
            )
            + block(home, '      ', queue)
        ) from None


def _span(lines):
    begins = [i for i, line in enumerate(lines) if line.strip() == BEGIN]
    ends = [i for i, line in enumerate(lines) if line.strip() == END]
    if len(begins) == 1 and len(ends) == 1 and begins[0] < ends[0]:
        return begins[0], ends[0]
    return None


def remove(text):
    """The Compose text without the registration (and without a volumes: key left empty by it)."""
    lines = text.splitlines(keepends=True)
    span = _span(lines)
    common.require(
        span, 'The CAPTCHA Plus mounts in the Compose file were edited; remove them manually'
    )
    b, e = span
    if re.match(r'\s*(?:, )?\{type: bind,', lines[b + 1]):
        # Inside an inline list: the line break before it and the indent
        # after it came with it.
        indent = lines[b][: _indent(lines[b])]
        before, after = ''.join(lines[:b]), ''.join(lines[e + 1 :])
        common.require(
            after.startswith(indent),
            'The CAPTCHA Plus mounts in the Compose file were edited; remove them manually',
        )
        return re.sub(r'\r?\n$', '', before) + after[len(indent) :]
    out = lines[:b] + lines[e + 1 :]
    # A volumes: key that now holds nothing was added by the installer.
    if b > 0 and re.match(r'\s*volumes:\s*$', out[b - 1]):
        rest = [line for line in out[b:] if _content(line)]
        if not rest or _indent(rest[0]) <= _indent(out[b - 1]):
            del out[b - 1]
    return ''.join(out)


def status(path, home):
    """('absent'|'registered'|'edited', queue) of the Compose file's registration."""
    if standalone.is_record(path):
        registered, queue = standalone.status(path)
        return ('registered', queue) if registered else ('absent', None)
    text = _read(path)
    if not present(text):
        return 'absent', None
    lines = text.splitlines()
    span = _span(lines)
    if span:
        got = [line.strip() for line in lines[span[0] : span[1] + 1]]
        for queue in (True, False):
            for ours in (
                block(home, '', queue),
                inline_block(home, '', queue),
                inline_block(home, '', queue, comma=False),
            ):
                if got == [line.strip() for line in ours.splitlines()]:
                    return 'registered', queue
    return 'edited', None


def owner(path):
    """The service whose registration the Compose file holds, or None."""
    lines = _read(path).splitlines()
    span = _span(lines)
    found = re.search(r'/\.captcha-plus-([A-Za-z0-9_-]+)/extension"', '\n'.join(lines[span[0] : span[1]])) if span else None  # fmt: skip
    return found.group(1) if found else None


def _config(path, project):
    cmd = standalone.command(path, project)
    return json.loads(common.run(*cmd, 'config', '--format', 'json', capture=True))


def mount_key(v):
    """(source, target, read_only) of a bind mount as `docker compose config` prints it.

    Compose releases print the same mount differently (some omit
    `create_host_path: false`, some print `bind: {}`), so only these facts are
    compared, and a mount that would create its host path is never ours.
    """
    if not isinstance(v, dict) or v.get('type') != 'bind':
        return None
    if (v.get('bind') or {}).get('create_host_path'):
        return None
    return (v.get('source'), v.get('target'), bool(v.get('read_only')))


def model_keys(home, queue=True):
    return [(str(source), target, read_only) for source, target, read_only in mounts(home, queue)]


def _strip(config, service, home):
    """The configuration without this installer's mounts (for comparison)."""
    config = json.loads(json.dumps(config))
    config.pop('name', None)
    svc = config['services'][service]
    ours = set(model_keys(home))
    svc['volumes'] = [v for v in svc.get('volumes', []) if mount_key(v) not in ours]
    if not svc['volumes']:
        svc.pop('volumes')
    return config


def check(path, text, service, home, project, queue):
    """Prove the candidate text changes nothing but this installer's mounts.

    queue: None for no registration, else which registration is expected.
    """
    candidate = path.with_name('.' + path.name + '.captcha-plus-check')
    common.require(
        not candidate.exists() and not candidate.is_symlink(), 'Stale check file: ' + str(candidate)
    )
    try:
        fd = os.open(candidate, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        with os.fdopen(fd, 'w', encoding='utf8', newline='') as f:
            f.write(text)
        new = _config(candidate, project)
    finally:
        candidate.unlink(missing_ok=True)
    old = _config(path, project)
    a, b = _strip(new, service, home), _strip(old, service, home)
    common.require(
        a == b,
        'The Compose edit would change more than the CAPTCHA Plus mounts ('
        + ', '.join(_differences(a, b))
        + '); register manually',
    )
    keys = [mount_key(v) for v in new['services'][service].get('volumes', [])]
    expected = [] if queue is None else model_keys(home, queue)
    common.require(
        [k for k in model_keys(home) if k in keys] == expected,
        'The Compose edit did not produce the expected CAPTCHA Plus mounts',
    )


def _read(path):
    """The file's text with its line endings kept."""
    return path.read_bytes().decode('utf8')


def _differences(a, b, path=''):
    """Where two configurations differ, by key path only (values may be secrets)."""
    if isinstance(a, dict) and isinstance(b, dict):
        out = []
        for key in sorted(set(a) | set(b), key=str):
            if a.get(key) != b.get(key):
                out += _differences(a.get(key), b.get(key), path + '.' + str(key))
        return out[:5]
    return [path.lstrip('.') or '(root)']


def _sha(text):
    return hashlib.sha256(text.encode()).hexdigest()


def writable(path):
    """The installer replaces the file atomically and keeps its owner, so it must
    run as root or as the file's owner."""
    if standalone.is_record(path):
        common.require(os.geteuid() == 0, 'Manage a standalone container as root')
        return
    common.require(
        os.geteuid() in (0, path.stat().st_uid) and os.access(path.parent, os.W_OK),
        'Cannot rewrite ' + str(path) + ' with its owner kept; run the installer as root',
    )


def write(path, text):
    """Replace the Compose file atomically, keeping its owner and mode."""
    s = path.stat()
    fd, name = tempfile.mkstemp(prefix='.' + path.name + '.', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8', newline='') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.chmod(name, s.st_mode & 0o7777)
        if os.geteuid() == 0:
            os.chown(name, s.st_uid, s.st_gid)
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def _load_state(home):
    try:
        data = json.loads((home / STATE).read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(home, data):
    fd, name = tempfile.mkstemp(prefix='.registration-', dir=home)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as f:
            json.dump(data, f)
        os.replace(name, home / STATE)
    finally:
        Path(name).unlink(missing_ok=True)


def register(path, service, home, project, queue=True):
    """Add (or update) the registration in the Compose file, verified, with a
    backup of the file as it was before the first registration. Returns
    whether the file changed."""
    if standalone.is_record(path):
        return standalone.register(path, True, queue)
    current, has_queue = status(path, home)
    if current == 'registered' and has_queue == queue:
        return False
    common.require(
        current != 'edited',
        'The CAPTCHA Plus mounts in ' + str(path) + ' were edited; remove them manually',
    )
    writable(path)
    text = _read(path)
    new = add(remove(text) if current == 'registered' else text, home, service, queue)
    check(path, new, service, home, project, queue)
    state = _load_state(home)
    if current == 'absent' or not state.get('backup'):
        backups = home / 'backups'
        backups.mkdir(mode=0o700, exist_ok=True)
        backup = backups / (
            path.name + '.' + time.strftime('%Y%m%d-%H%M%S') + '.before-registration'
        )
        n = 1
        while backup.exists() or backup.is_symlink():
            backup = backup.with_name(
                backup.name.split('.before-registration')[0] + f'.before-registration.{n}'
            )
            n += 1
        shutil.copy2(path, backup)
        os.chmod(backup, 0o600)
        state = {'service': service, 'backup': str(backup), 'original': _sha(text)}
    write(path, new)
    state['written'] = _sha(new)
    _save_state(home, state)
    return True


def unregister(path, service, home, project):
    """Remove the registration: restore the backup when the file is exactly as the
    installer wrote it, otherwise cut out the marked block. Returns whether the file changed."""
    if standalone.is_record(path):
        return standalone.register(path, False)
    text = _read(path)
    if not present(text):
        return False
    writable(path)
    state = _load_state(home)
    backup = Path(state.get('backup') or '/nonexistent')
    if (
        state.get('written') == _sha(text)
        and backup.is_file()
        and _sha(_read(backup)) == state.get('original')
    ):
        new = _read(backup)
    else:
        new = remove(text)
    check(path, new, service, home, project, None)
    write(path, new)
    (home / STATE).unlink(missing_ok=True)
    return True
