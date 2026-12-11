#!/usr/bin/env python3
"""Fail when a production npm dependency uses a license outside the allowlist.

Reads package-lock.json only; nothing is downloaded or executed. Development
dependencies are not distributed and are not checked. Keep the allowlist and
THIRD_PARTY_NOTICES.md in step.
"""

import json
import sys
from pathlib import Path

ALLOWED = {'MIT', 'MIT-0', 'ISC', 'Apache-2.0', '0BSD', 'BSD-2-Clause', 'BSD-3-Clause'}
ROOT = Path(__file__).resolve().parent.parent


def problems(lock):
    found = []
    for path, meta in sorted(lock.get('packages', {}).items()):
        if not path or meta.get('dev') or meta.get('link'):
            continue
        license = meta.get('license')
        if license not in ALLOWED:
            found.append(
                f'{path.removeprefix("node_modules/")}: {license or "no license recorded"}'
            )
    return found


def main():
    lock = json.loads((ROOT / 'package-lock.json').read_text(encoding='utf-8'))
    found = problems(lock)
    for line in found:
        print('license not allowed:', line, file=sys.stderr)
    if found:
        return 1
    count = sum(1 for path, meta in lock['packages'].items() if path and not meta.get('dev'))
    print(f'license check: {count} production packages allowed')
    return 0


if __name__ == '__main__':
    sys.exit(main())
