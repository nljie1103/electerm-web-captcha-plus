"""Verify that a release tag was signed with this project's release key.

Every install and update runs this before it executes or installs anything
from a downloaded release. The trusted keys are RELEASE_KEYS below, as they
are in the copy that verifies: the installed release for an online update or
the electerm-captcha command, bootstrap.sh for a first installation. They
are never taken from the release being verified.

A signed tag names the version and the commit, and the commit names every
file, so a valid signature covers the whole release: changed files, a moved
tag, another version's tag under a new name and a missing or foreign
signature are all refused.

Tags carry Git's SSH signatures (gpg.format=ssh, Ed25519). They are checked
here with the standard library alone, because `git verify-tag` needs Git 2.34
and OpenSSH 8.2, which supported servers do not always have. Only public
data is handled. The Ed25519 equations are those of RFC 8032, section 5.1.7;
test/test_release_signature.py checks this code against the RFC's vectors,
OpenSSH and the published tags.

This file also runs on its own (bootstrap.sh checks its digest first):
    python3 -I signature.py REPOSITORY TAG [KEY]
prints the verified commit.
"""

import base64
import binascii
import hashlib
import re
import subprocess
import sys

# (OpenSSH Ed25519 key, first version it may sign, last version or None).
#
# To change the key: add the new one here with its first version in a release
# still signed with the old one, and set the old one's last version to that
# release. Every copy that installs it then trusts the new key; a copy that
# skips it refuses later releases until it installs that release first.
RELEASE_KEYS = (
    ('AAAAC3NzaC1lZDI1NTE5AAAAIKaMTru/13DQskVAnExoZ6Uw7By3E/iB/4H89y1O6Jk4', 'v0.10.0', None),
)

VERSION = re.compile(r'v(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})\.(0|[1-9][0-9]{0,5})')
# The exact form of this project's annotated release tags.
TAG_OBJECT = re.compile(
    rb'object ([0-9a-f]{40})\n'
    rb'type commit\n'
    rb'tag (v[0-9.]+)\n'
    rb'tagger [^\n]+\n'
    rb'\n'
    rb'Electerm Web CAPTCHA Plus (v[0-9.]+)\n'
)
ARMOR = re.compile(
    rb'-----BEGIN SSH SIGNATURE-----\n([A-Za-z0-9+/=\n]+)-----END SSH SIGNATURE-----\n?'
)


class SignatureError(Exception):
    """The release is not authentic, or that cannot be shown."""


def _version(tag):
    match = VERSION.fullmatch(tag or '')
    if not match:
        raise SignatureError('Not a release version: ' + repr(tag))
    return tuple(int(part) for part in match.groups())


def fingerprint(key):
    """SHA256:... as ssh-keygen -l and GitHub show it."""
    digest = hashlib.sha256(base64.b64decode(key)).digest()
    return 'SHA256:' + base64.b64encode(digest).decode().rstrip('=')


# Ed25519 (RFC 8032): points in extended coordinates over GF(2^255 - 19).
_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = -121665 * pow(121666, _P - 2, _P) % _P
_ROOT = pow(2, (_P - 1) // 4, _P)


def _add(p, q):
    a = (p[1] - p[0]) * (q[1] - q[0]) % _P
    b = (p[1] + p[0]) * (q[1] + q[0]) % _P
    c = 2 * p[3] * q[3] * _D % _P
    d = 2 * p[2] * q[2] % _P
    e, f, g, h = b - a, d - c, d + c, b + a
    return e * f % _P, g * h % _P, f * g % _P, e * h % _P


def _multiply(scalar, point):
    result = (0, 1, 1, 0)
    while scalar:
        if scalar & 1:
            result = _add(result, point)
        point = _add(point, point)
        scalar >>= 1
    return result


def _same(p, q):
    return (p[0] * q[2] - q[0] * p[2]) % _P == 0 and (p[1] * q[2] - q[1] * p[2]) % _P == 0


def _point(data):
    """The curve point a 32-byte string encodes, or None."""
    y = int.from_bytes(data, 'little')
    sign, y = y >> 255, y & ((1 << 255) - 1)
    if y >= _P:
        return None
    square = (y * y - 1) * pow(_D * y * y + 1, _P - 2, _P) % _P
    x = pow(square, (_P + 3) // 8, _P)
    if (x * x - square) % _P:
        x = x * _ROOT % _P
    if (x * x - square) % _P or (x == 0 and sign):
        return None
    if x & 1 != sign:
        x = _P - x
    return x, y, 1, x * y % _P


_BASE = _point((4 * pow(5, _P - 2, _P) % _P).to_bytes(32, 'little'))


def ed25519_valid(public, message, signature):
    if len(public) != 32 or len(signature) != 64:
        return False
    a, r = _point(public), _point(signature[:32])
    s = int.from_bytes(signature[32:], 'little')
    if a is None or r is None or s >= _L:
        return False
    k = int.from_bytes(hashlib.sha512(signature[:32] + public + message).digest(), 'little') % _L
    return _same(_multiply(s, _BASE), _add(r, _multiply(k, a)))


# SSH wire format and signature file (OpenSSH PROTOCOL.sshsig).
def _string(data):
    return len(data).to_bytes(4, 'big') + data


def _strings(data, count):
    """Exactly `count` length-prefixed strings that make up all of data."""
    fields = []
    for _ in range(count):
        end = 4 + int.from_bytes(data[:4], 'big')
        if len(data) < 4 or len(data) < end:
            raise SignatureError('Malformed signature')
        fields.append(data[4:end])
        data = data[end:]
    if data:
        raise SignatureError('Malformed signature')
    return fields


def _decode(text):
    try:
        return base64.b64decode(text, validate=True)
    except (binascii.Error, ValueError):
        raise SignatureError('Malformed signature') from None


def signed_by(payload, armor):
    """The key (OpenSSH base64) that made this valid SSH signature."""
    blob = _decode(armor.replace(b'\n', b''))
    if blob[:10] != b'SSHSIG' + (1).to_bytes(4, 'big'):
        raise SignatureError('Malformed signature')
    key, namespace, reserved, algorithm, signature = _strings(blob[10:], 5)
    if namespace != b'git' or reserved or algorithm not in (b'sha256', b'sha512'):
        raise SignatureError('Not a Git signature')
    kind, public = _strings(key, 2)
    signature_kind, value = _strings(signature, 2)
    if kind != b'ssh-ed25519' or signature_kind != b'ssh-ed25519':
        raise SignatureError('Unsupported signature type')
    digest = hashlib.new(algorithm.decode(), payload).digest()
    message = b'SSHSIG' + b''.join(_string(part) for part in (namespace, b'', algorithm, digest))
    if not ed25519_valid(public, message, value):
        raise SignatureError('The signature does not match the release')
    return base64.b64encode(key).decode()


def verify_tag_object(content, tag, keys=RELEASE_KEYS):
    """The commit a tag object names, once it is `tag` signed with a key
    trusted for that version. Raises SignatureError otherwise."""
    version = _version(tag)
    start = content.find(b'-----BEGIN SSH SIGNATURE-----\n')
    if start < 0:
        raise SignatureError(tag + ' is not signed')
    payload = content[:start]
    header, armor = TAG_OBJECT.fullmatch(payload), ARMOR.fullmatch(content[start:])
    if not header or not armor:
        raise SignatureError(tag + ' is not a release tag of this project')
    if header.group(2) != tag.encode() or header.group(3) != tag.encode():
        raise SignatureError('The downloaded tag is for another version than ' + tag)
    signer = signed_by(payload, armor.group(1))
    for key, first, last in keys:
        if key == signer and _version(first) <= version and (not last or version <= _version(last)):
            return header.group(1).decode()
    raise SignatureError(tag + ' is signed with an unknown key: ' + fingerprint(signer))


def verify_release(repo, tag, keys=RELEASE_KEYS, env=None):
    """The verified commit of `tag` in the local repository `repo`."""
    _version(tag)

    def git(*args):
        return subprocess.run(
            ['git', '-C', str(repo), *args],
            check=True,
            capture_output=True,
            env=env,
            stdin=subprocess.DEVNULL,
            timeout=60,
        ).stdout

    ref = 'refs/tags/' + tag
    try:
        if git('cat-file', '-t', ref).strip() != b'tag':
            raise SignatureError(tag + ' is not signed')
        commit = verify_tag_object(git('cat-file', 'tag', ref), tag, keys)
        if git('rev-parse', '--verify', commit + '^{commit}').strip().decode() != commit:
            raise SignatureError('The signed commit is missing from the download')
    except (OSError, subprocess.SubprocessError) as exc:
        raise SignatureError('Could not read the tag: ' + type(exc).__name__) from None
    return commit


def main(argv):
    if len(argv) not in (2, 3):
        print('usage: signature.py REPOSITORY TAG [KEY]', file=sys.stderr)
        return 2
    keys = ((argv[2], 'v0.0.0', None),) if len(argv) == 3 else RELEASE_KEYS
    try:
        print(verify_release(argv[0], argv[1], keys))
    except SignatureError as exc:
        print('Release signature: ' + str(exc), file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
