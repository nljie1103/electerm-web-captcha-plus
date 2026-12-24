"""Signs release tags with throwaway keys, for tests only.

Used by test_release_signature.py and by the docker-host integration scenario
(python3 test/release_signing.py REPOSITORY TAG COMMIT SEED prints the key).
Makes the tag object `git tag -s` would make with gpg.format=ssh; the
release key itself never leaves the owner's machine and is never used here.
"""

import base64
import hashlib
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'scripts'))
from manager import signature  # noqa: E402


def _encode(point):
    inverse = pow(point[2], signature._P - 2, signature._P)
    x, y = point[0] * inverse % signature._P, point[1] * inverse % signature._P
    return (y | (x & 1) << 255).to_bytes(32, 'little')


def _secret(seed):
    digest = hashlib.sha512(hashlib.sha256(seed).digest()).digest()
    scalar = int.from_bytes(digest[:32], 'little') & ((1 << 254) - 8) | (1 << 254)
    return scalar, digest[32:]


def public_key(seed):
    """The OpenSSH base64 key of a test signer."""
    raw = _encode(signature._multiply(_secret(seed)[0], signature._BASE))
    return base64.b64encode(signature._string(b'ssh-ed25519') + signature._string(raw)).decode()


def sign(payload, seed, namespace=b'git'):
    """The armored SSH signature Git appends to a tag."""
    scalar, prefix = _secret(seed)
    raw = _encode(signature._multiply(scalar, signature._BASE))
    digest = hashlib.sha512(payload).digest()
    message = b'SSHSIG' + b''.join(
        signature._string(part) for part in (namespace, b'', b'sha512', digest)
    )
    nonce = int.from_bytes(hashlib.sha512(prefix + message).digest(), 'little') % signature._L
    point = _encode(signature._multiply(nonce, signature._BASE))
    challenge = int.from_bytes(hashlib.sha512(point + raw + message).digest(), 'little')
    value = point + ((nonce + challenge * scalar) % signature._L).to_bytes(32, 'little')
    blob = b'SSHSIG' + (1).to_bytes(4, 'big')
    for part in (
        base64.b64decode(public_key(seed)),
        namespace,
        b'',
        b'sha512',
        signature._string(b'ssh-ed25519') + signature._string(value),
    ):
        blob += signature._string(part)
    text = base64.b64encode(blob)
    lines = b'\n'.join(text[i : i + 70] for i in range(0, len(text), 70))
    return b'-----BEGIN SSH SIGNATURE-----\n' + lines + b'\n-----END SSH SIGNATURE-----\n'


def payload(tag, commit, name=None):
    name = name or tag
    return (
        f'object {commit}\ntype commit\ntag {tag}\n'
        'tagger Test <test@example.com> 1700000000 +0000\n\n'
        f'Electerm Web CAPTCHA Plus {name}\n'
    ).encode()


def write_tag(repo, tag, content):
    """Store a tag object as it is and point refs/tags/<tag> at it."""

    def git(*args, **options):
        return subprocess.run(
            ['git', '-C', str(repo), *args], check=True, capture_output=True, **options
        ).stdout

    oid = git('hash-object', '-t', 'tag', '-w', '--stdin', input=content).decode().strip()
    git('update-ref', 'refs/tags/' + tag, oid)


def signed_tag(repo, tag, commit, seed):
    content = payload(tag, commit)
    write_tag(repo, tag, content + sign(content, seed))


if __name__ == '__main__':
    signed_tag(sys.argv[1], sys.argv[2], sys.argv[3], sys.argv[4].encode())
    print(public_key(sys.argv[4].encode()))
