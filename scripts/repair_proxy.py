"""Private .env editing shared by repair and revoke (values only, never other lines)."""

import json
import os
import re
import subprocess
import tempfile
from pathlib import Path

import install as manager


def edit_env(original, values, parse):
    before = parse(original)
    text = original
    for key in values:
        text = re.sub(
            r'(?m)^[ \t]*(?:export[ \t]+)?' + re.escape(key) + r'[ \t]*=[^\r\n]*(?:\r?\n|$)',
            '',
            text,
        )
    text = (
        text.rstrip('\r\n')
        + '\n\n# Electerm Web CAPTCHA Plus: authenticated local proxy\n'
        + ''.join(f'{k}={v}\n' for k, v in values.items())
    )
    manager.require(
        parse(text) == {**before, **values},
        'Complex .env syntax: refusing to change unrelated values',
    )
    return text


def remove_env(original, keys, parse):
    """Drop `keys` (and the note edit_env adds) without touching other values."""
    before = parse(original)
    text = original.replace('\n# Electerm Web CAPTCHA Plus: authenticated local proxy\n', '\n', 1)
    for key in keys:
        text = re.sub(
            r'(?m)^[ \t]*(?:export[ \t]+)?' + re.escape(key) + r'[ \t]*=[^\r\n]*(?:\r?\n|$)',
            '',
            text,
        )
    text = text.rstrip('\r\n') + '\n'
    manager.require(
        parse(text) == {k: v for k, v in before.items() if k not in keys},
        'Complex .env syntax: refusing to change unrelated values',
    )
    return text


def parse_env(text):
    return json.loads(
        subprocess.run(
            [
                'node',
                '-e',
                "const fs=require('node:fs');console.log(JSON.stringify(require('node:util').parseEnv(fs.readFileSync(0,'utf8'))))",
            ],
            input=text,
            text=True,
            stdout=subprocess.PIPE,
            check=True,
        ).stdout
    )


def atomic_env(path, text):
    fd, name = tempfile.mkstemp(prefix='.captcha-plus-env-', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding='utf8') as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)
