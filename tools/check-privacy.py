#!/usr/bin/env python3
"""Privacy and secret scan before anything is published.

The extension is a universal solution: no user's own infrastructure (host
names, domains, addresses, deployment paths, credentials) may appear in its
files, history, commit or tag messages, release notes or release archives.
Two layers share these rules. The public layer (--public: address, host,
path, secret) needs no secret and runs for every contributor, fork pull
requests included. The maintainer layer adds `private` with a key that only
trusted workflows of this repository and the release workflow receive; a
release fails closed without it.

  private   identifiers the owner registered privately. The repository keeps
            only keyed digests (HMAC-SHA256, 256-bit random key) of them in
            tools/privacy/private-digests.txt; the key lives outside the
            repository (CI secret PRIVACY_SCAN_KEY, or PRIVACY_SCAN_KEY_FILE)
            and serves no other purpose. Without the key a digest cannot be
            checked against guesses offline, however predictable the value;
            whoever holds the key can, so it is never logged or shared.
  address   IPv4 addresses must be loopback, unspecified or in the reserved
            documentation ranges (192.0.2.0/24, 198.51.100.0/24,
            203.0.113.0/24), or one of the exact network literals listed in
            tools/privacy/allowlist.json (published CDN ranges and the
            private-range definitions, never a host's address). Checked in
            the tree and in new text; history keeps older arbitrary test
            values, which name nobody's host.
  host      host names in URLs, e-mail addresses, quoted strings and prose
            must be reserved examples (example.com/.org/.net, *.example,
            *.test, *.invalid, *.localhost) or listed in
            tools/privacy/allowlist.json (vendors, registries, references).
  path      a panel's per-project deployment directory must be a
            placeholder (<project>, example-project, $project).
  secret    credentials in recognizable formats (private keys, tokens,
            JWTs, webhook URLs).

Findings name the file, line and rule, never the matched text, so the scan's
own output (CI logs) cannot disclose what it looks for.

  check-privacy.py                         tracked files of the working tree
  check-privacy.py --rev v1.2.3            the tree of a commit or tag
  check-privacy.py --history [REV ...]     every blob, commit and tag message
                                           reachable from REV (default HEAD)
  check-privacy.py --text FILE ...         other text (release notes)
  --require-private                        fail when no key is available
  --public                                 generic rules only, never a key
                                           (the contributor layer)
  --add-private                            print the digest of each identifier
                                           read from standard input (owner use)
  --key-check                              print the key check line for the
                                           digest file (owner use)
"""

import argparse
import hashlib
import hmac
import ipaddress
import json
import os
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG = ROOT / 'tools' / 'privacy'

DOC_NETS = [
    ipaddress.ip_network(n)
    for n in ('127.0.0.0/8', '0.0.0.0/32', '192.0.2.0/24', '198.51.100.0/24', '203.0.113.0/24')
]
OCTET = r'(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)'
IPV4 = re.compile(rf'(?<![\w.%-])({OCTET}(?:\.{OCTET}){{3}})(?:/\d{{1,2}})?(?![\w.%])')
# Real top-level domains common enough to matter; a quoted or prose token
# ending in one of these is treated as a host name (.sh and .run are left out:
# script names and method calls). Any host in a URL or e-mail address counts.
TLDS = (
    'com|org|net|io|dev|app|cn|me|co|uk|de|jp|kr|hk|tw|sg|us|eu|ru|fr|nl|au|ca|in|br|info|biz|'
    'xyz|top|cloud|site|online|tech|ai|cc|tv|ws|link|pro|vip|club|store|live|space|fun|contact|'
    'host|work|ink|wang|ltd|shop|im|so|tk|ml|ga|cf|gq|one|icu|cyou|life|world|today|email'
)
LABEL = r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?'
URL_HOST = re.compile(r'\b[a-z][a-z0-9+.-]*://(?:[^/\s@\'"`<>]*@)?([a-z0-9.-]+\.[a-z]{2,})', re.I)
EMAIL_HOST = re.compile(r'\b[a-z0-9._%+-]+@([a-z0-9.-]+\.[a-z]{2,})\b', re.I)
QUOTED_HOST = re.compile(rf'([\'"`])((?:{LABEL}\.)+(?:{TLDS}))(?::\d+)?/?\1', re.I)
PROSE_HOST = re.compile(rf'(?<![\w@/.$-])((?:{LABEL}\.)+(?:{TLDS}))(?![\w-]|\.[a-z0-9])', re.I)
PROSE = ('.md', '.txt', '.markdown', '.rst')
SECRETS = re.compile(
    r'-----BEGIN [A-Z ]*PRIVATE KEY-----|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}'
    r'|\bAKIA[0-9A-Z]{16}\b|\bxox[abprs]-[A-Za-z0-9-]{10,}|\bsk-[A-Za-z0-9]{32,}|\bAIza[0-9A-Za-z_-]{35}\b'
    r'|\beyJ[A-Za-z0-9_-]{10,}\.eyJ[A-Za-z0-9_-]{10,}\.[A-Za-z0-9_-]{10,}'
    r'|https://hooks\.slack\.com/services/[A-Za-z0-9/]{20,}|\b\d{8,10}:AA[A-Za-z0-9_-]{33}\b'
)
# A panel's per-project deployment directory names a real installation unless
# it is a placeholder (<project>, example-project, $project, ...).
DEPLOY_PATH = re.compile(
    r'/www/server/panel/data/compose/([^/\s\'"`)]+)|/opt/1panel/apps/[^/\s]+/([^/\s\'"`)]+)'
)
DEPLOY_PLACEHOLDERS = re.compile(r'[<${*(\\].*|example(-[a-z]+)?|\.\.\.|\*')
TOKEN = re.compile(r'[a-z0-9](?:[a-z0-9._-]*[a-z0-9])?')
RESERVED_SUFFIXES = ('.example', '.test', '.invalid', '.localhost', '.local')
RESERVED = ('example.com', 'example.org', 'example.net')


def load_allowlist():
    data = json.loads((CONFIG / 'allowlist.json').read_text())
    return {h.lower() for h in data['hosts']}, data.get('skip', []), set(data.get('networks', []))


KEY_CHECK = b'electerm-captcha-plus privacy scan key check'


def load_digests():
    """Return (digests, key check) from tools/privacy/private-digests.txt.

    The key check line proves that the key in use made the digests: with any
    other key every identifier would silently pass.
    """
    path = CONFIG / 'private-digests.txt'
    digests, check = set(), None
    if path.exists():
        for line in path.read_text().splitlines():
            line = line.strip().lower()
            if line.startswith('key-check '):
                check = line.split()[1]
            elif line and not line.startswith('#'):
                digests.add(line)
    return digests, check


def load_key():
    value = os.environ.get('PRIVACY_SCAN_KEY', '').strip()
    if not value and os.environ.get('PRIVACY_SCAN_KEY_FILE'):
        value = Path(os.environ['PRIVACY_SCAN_KEY_FILE']).read_text().strip()
    if not value:
        return None
    if not re.fullmatch(r'[0-9a-f]{64}', value):
        sys.exit('PRIVACY_SCAN_KEY must be 64 hex characters')
    return bytes.fromhex(value)


def candidates(text):
    """Normalized forms an identifier could appear as: each token, without
    separators, every parent domain of a dotted token, and each pair of
    neighbouring tokens joined (a name written with a space). Regex-escaped
    dots count as dots."""
    seen = set()
    tokens = TOKEN.findall(text.lower().replace('\\.', '.'))
    for i, token in enumerate(tokens):
        seen.add(token)
        seen.add(re.sub(r'[-_]', '', token))
        labels = token.split('.')
        for j in range(1, len(labels) - 1):
            seen.add('.'.join(labels[j:]))
        if i + 1 < len(tokens):
            seen.add(re.sub(r'[-_]', '', token + tokens[i + 1]))
    return seen


class Scanner:
    def __init__(self, key, digests):
        self.key = key
        self.digests = digests
        self.hosts, self.skip, self.networks = load_allowlist()
        self.cache = {}
        self.findings = []

    def private(self, token):
        if token not in self.cache:
            mac = hmac.new(self.key, token.encode(), hashlib.sha256).hexdigest()
            self.cache[token] = mac in self.digests
        return self.cache[token]

    def allowed_host(self, host):
        host = host.lower().rstrip('.')
        if host in RESERVED or host.endswith(RESERVED_SUFFIXES):
            return True
        if any(host == r or host.endswith('.' + r) for r in RESERVED):
            return True
        return host in self.hosts

    def skipped(self, path):
        return any(re.fullmatch(p, path) for p in self.skip)

    def scan(self, where, path, text, prose=False, addresses=True, hosts=True):
        """Check one text; where names it in findings (never the content)."""
        prose = prose or path.lower().endswith(PROSE)
        for number, line in enumerate(text.splitlines(), 1):
            rules = []
            if self.key and self.digests and any(self.private(t) for t in candidates(line)):
                rules.append('private identifier')
            for m in IPV4.finditer(line) if addresses else ():
                if m.group(0) in self.networks:
                    continue
                address = ipaddress.ip_address(m.group(1))
                if not any(address in net for net in DOC_NETS):
                    rules.append('address outside loopback and documentation ranges')
            if hosts and not self.skipped(path):
                found = [m.group(1) for m in URL_HOST.finditer(line)]
                found += [m.group(1) for m in EMAIL_HOST.finditer(line)]
                found += [m.group(2) for m in QUOTED_HOST.finditer(line)]
                if prose:
                    found += [m.group(1) for m in PROSE_HOST.finditer(line)]
                if any(not self.allowed_host(h) for h in found):
                    rules.append('host name not reserved or allowlisted')
            for m in DEPLOY_PATH.finditer(line):
                name = m.group(1) or m.group(2)
                if not DEPLOY_PLACEHOLDERS.fullmatch(name):
                    rules.append('deployment path names a real installation')
            if SECRETS.search(line):
                rules.append('credential')
            for rule in dict.fromkeys(rules):
                self.findings.append(f'{where}:{number}: {rule}')


def git(*args, binary=False):
    out = subprocess.run(['git', '-C', str(ROOT), *args], capture_output=True, check=True).stdout
    return out if binary else out.decode('utf8', 'replace')


def text_of(data):
    if b'\0' in data[:8192]:
        return None
    return data.decode('utf8', 'replace')


def scan_tree(scanner, rev=None):
    if rev:
        entries = [
            line.split('\t', 1)
            for line in git('ls-tree', '-r', '-z', '--full-tree', rev).split('\0')
            if line
        ]
        for meta, path in entries:
            mode, kind, sha = meta.split()
            if kind != 'blob' or mode == '160000':
                continue
            text = text_of(git('cat-file', 'blob', sha, binary=True))
            if text is not None:
                scanner.scan(path, path, text)
        return
    for path in git('ls-files', '-z').split('\0'):
        if not path:
            continue
        file = ROOT / path
        if not file.is_file() or file.is_symlink():
            continue
        text = text_of(file.read_bytes())
        if text is not None:
            scanner.scan(path, path, text)


def scan_history(scanner, revs):
    seen = set()
    for line in git('rev-list', '--objects', *revs).splitlines():
        sha, _, path = line.partition(' ')
        if not path or sha in seen:
            continue
        seen.add(sha)
        if git('cat-file', '-t', sha).strip() != 'blob':
            continue
        text = text_of(git('cat-file', 'blob', sha, binary=True))
        if text is not None:
            scanner.scan(f'blob {sha[:12]} ({path})', path, text, addresses=False)
    for commit in git('rev-list', *revs).split():
        message = git('log', '-1', '--format=%B', commit)
        scanner.scan(f'commit {commit[:12]} message', '', message, prose=True, addresses=False)
        # Author and committer identities stay as they are (attribution); they
        # are checked for private identifiers and credentials only.
        people = git('log', '-1', '--format=%an <%ae>%n%cn <%ce>', commit)
        scanner.scan(f'commit {commit[:12]} identity', '', people, addresses=False, hosts=False)
    for ref in git('for-each-ref', '--format=%(refname)', 'refs/tags').split():
        if git('cat-file', '-t', ref).strip() == 'tag':
            message = git('for-each-ref', '--format=%(contents)', ref)
            scanner.scan(f'{ref} message', '', message, prose=True, addresses=False)
            people = git('for-each-ref', '--format=%(taggername) %(taggeremail)', ref)
            scanner.scan(f'{ref} tagger', '', people, addresses=False, hosts=False)


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument('--rev')
    parser.add_argument('--history', nargs='*')
    parser.add_argument('--text', nargs='*', default=[])
    parser.add_argument('--require-private', action='store_true')
    parser.add_argument('--public', action='store_true')
    parser.add_argument('--add-private', action='store_true')
    parser.add_argument('--key-check', action='store_true')
    args = parser.parse_args()
    if args.public and (args.require_private or args.add_private or args.key_check):
        sys.exit('--public uses no key; it cannot be combined with key options')
    # The public layer never reads a key, even if one is in the environment.
    key = None if args.public else load_key()
    if (args.add_private or args.key_check) and not key:
        sys.exit('A key is required')
    if args.key_check:
        print('key-check', hmac.new(key, KEY_CHECK, hashlib.sha256).hexdigest())
        return 0
    if args.add_private:
        for line in sys.stdin.read().splitlines():
            value = line.strip().lower()
            if value:
                print(hmac.new(key, value.encode(), hashlib.sha256).hexdigest())
        return 0
    digests, check = load_digests()
    if key and check != hmac.new(key, KEY_CHECK, hashlib.sha256).hexdigest():
        print(
            'Privacy scan: the key does not match tools/privacy/private-digests.txt',
            file=sys.stderr,
        )
        return 2
    if args.require_private and not digests:
        print('Privacy scan: no private identifier digests to check', file=sys.stderr)
        return 2
    if not key and not args.public:
        if args.require_private:
            print(
                'Privacy scan: no key (PRIVACY_SCAN_KEY); private identifiers cannot be checked',
                file=sys.stderr,
            )
            return 2
        print(
            'Privacy scan: no key; checking addresses, host names and credentials only',
            file=sys.stderr,
        )
    scanner = Scanner(key, digests)
    if args.history is not None:
        scan_history(scanner, args.history or ['HEAD'])
    elif args.rev:
        scan_tree(scanner, args.rev)
    elif not args.text:
        scan_tree(scanner)
    for name in args.text:
        scanner.scan(
            name, name, Path(name).read_text(encoding='utf8', errors='replace'), prose=True
        )
    for finding in scanner.findings:
        print(finding)
    print(f'Privacy scan: {len(scanner.findings)} finding(s)', file=sys.stderr)
    return 1 if scanner.findings else 0


if __name__ == '__main__':
    sys.exit(main())
