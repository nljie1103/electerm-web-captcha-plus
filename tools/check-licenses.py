#!/usr/bin/env python3
"""Fail when an npm package that reaches a host uses a license outside the allowlist.

Reads package-lock.json only; nothing is downloaded or executed. Checked are
the production dependencies, which stay installed on hosts, and the packages
bundled into the login form and console at installation (BUNDLED and what
they depend on), which are development dependencies only because the
bundles are built from them. Build and test tools are not checked. Keep the
allowlist and THIRD_PARTY_NOTICES.md in step.
"""

import json
import sys
from pathlib import Path

ALLOWED = {'MIT', 'MIT-0', 'ISC', 'Apache-2.0', '0BSD', 'BSD-2-Clause', 'BSD-3-Clause'}
# Imported by form.jsx and the console entries that esbuild bundles.
BUNDLED = ('altcha', 'antd', 'react', 'react-dom')
ROOT = Path(__file__).resolve().parent.parent


def resolve(packages, parent, name):
    """The lock path Node would load `name` from when required by `parent`."""
    base = parent
    while True:
        candidate = f'{base}/node_modules/{name}' if base else f'node_modules/{name}'
        if candidate in packages:
            return candidate
        if not base:
            return None
        base = base.rsplit('/node_modules/', 1)[0] if '/node_modules/' in base else ''


def bundled(packages):
    """Lock paths of BUNDLED and everything they depend on."""
    seen = set()
    todo = [resolve(packages, '', name) for name in BUNDLED]
    while todo:
        path = todo.pop()
        if not path or path in seen:
            continue
        seen.add(path)
        meta = packages[path]
        for name in {**meta.get('dependencies', {}), **meta.get('peerDependencies', {})}:
            todo.append(resolve(packages, path, name))
    return seen


def checked(lock):
    packages = lock.get('packages', {})
    shipped = bundled(packages)
    return [
        (path, meta)
        for path, meta in sorted(packages.items())
        if path and not meta.get('link') and (not meta.get('dev') or path in shipped)
    ]


def problems(lock):
    return [
        f'{path.removeprefix("node_modules/")}: {meta.get("license") or "no license recorded"}'
        for path, meta in checked(lock)
        if meta.get('license') not in ALLOWED
    ]


def main():
    lock = json.loads((ROOT / 'package-lock.json').read_text(encoding='utf-8'))
    found = problems(lock)
    for line in found:
        print('license not allowed:', line, file=sys.stderr)
    if found:
        return 1
    print(f'license check: {len(checked(lock))} installed or bundled packages allowed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
