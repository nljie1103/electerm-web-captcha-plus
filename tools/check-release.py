#!/usr/bin/env python3
"""Release integrity checks.

python3 tools/check-release.py
    Version consistency across package files, bootstrap.sh and the docs,
    the stored rulesets against tools/ci/required-checks.txt, and (when
    tags are available) every released root helper file being recognized.
python3 tools/check-release.py --tag vX.Y.Z
    Also the annotated tag, the release commit subject, the owner identity
    of its author, committer and tagger, and the release notes.
python3 tools/check-release.py --tag vX.Y.Z --require-checks [--wait SECONDS]
    Also every required GitHub Actions check on the tagged commit
    (needs GH_TOKEN and GITHUB_REPOSITORY): the newest run of each must
    have succeeded. Fast-forwarding main starts new runs on the same
    commit; --wait polls until none is in progress. Missing, failed or
    still unfinished checks fail: the release workflow must fail closed.
    GitHub must also report the commit's signature as verified and link
    its author and committer to the owner's account.
python3 tools/check-release.py --tag vX.Y.Z --published
    After publication: the GitHub Release for the tag is stable (not a
    draft or prerelease) and its author is the owner's account.
"""

import argparse
import ast
import hashlib
import json
import os
import re
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DOCS = ('README.md', 'README_en.md', 'docs/install.md', 'docs/install.zh-CN.md')
# Every versioned reference users copy: installer URL, clone, pinned upgrade,
# badge and release link.
REFERENCES = (
    r'/(v\d+\.\d+\.\d+)/bootstrap\.sh',
    r'--branch (v\d+\.\d+\.\d+)',
    r'--version (v\d+\.\d+\.\d+)',
    r'badge/version-(v\d+\.\d+\.\d+)',
    r'releases/tag/(v\d+\.\d+\.\d+)',
)
REQUIRED_CHECKS = ROOT / 'tools/ci/required-checks.txt'
RULESETS = ROOT / '.github/rulesets'
GITHUB_ACTIONS_APP = 15368
# The sole release owner. Author, committer and tagger of every new release,
# and the account that publishes the GitHub Release (AGENTS.md).
OWNER_NAME = 'Jiu Liu'
OWNER_EMAIL = '59471244+nljie1103@users.noreply.github.com'
OWNER_LOGIN = 'nljie1103'
# `修复 <中文摘要> vX.Y.Z` or `更新 <中文摘要> vX.Y.Z`: one line, version last.
SUBJECT_VERBS = ('修复', '更新')


def git(*args):
    return subprocess.run(
        ['git', '-C', str(ROOT), *args], check=True, text=True, stdout=subprocess.PIPE
    ).stdout.strip()


def version_problems():
    errors = []
    version = json.loads((ROOT / 'package.json').read_text())['version']
    if not re.fullmatch(r'\d+\.\d+\.\d+', version):
        return version, ['package.json version is not MAJOR.MINOR.PATCH']
    lock = json.loads((ROOT / 'package-lock.json').read_text())
    if (
        lock.get('version') != version
        or lock.get('packages', {}).get('', {}).get('version') != version
    ):
        errors.append('package-lock.json root version differs from package.json')
    match = re.search(r'local version=(\S+)', (ROOT / 'bootstrap.sh').read_text())
    if not match or match.group(1) != 'v' + version:
        errors.append('bootstrap.sh does not pin v' + version)
    for doc in DOCS:
        text = (ROOT / doc).read_text()
        found = [v for pattern in REFERENCES for v in re.findall(pattern, text)]
        if not found:
            errors.append(doc + ': no versioned install reference')
        errors += [
            f'{doc}: references {v}, expected v{version}'
            for v in sorted(set(found))
            if v != 'v' + version
        ]
    return version, errors


def tag_problems(tag, version):
    errors = []
    if tag != 'v' + version:
        return [f'tag {tag} does not match package version v{version}']
    try:
        if git('cat-file', '-t', 'refs/tags/' + tag) != 'tag':
            errors.append(tag + ' is not an annotated tag')
        message = git('tag', '-l', '--format=%(contents:subject)', tag)
        if message != 'Electerm Web CAPTCHA Plus ' + tag:
            errors.append(f'tag message is {message!r}, expected "Electerm Web CAPTCHA Plus {tag}"')
        errors += subject_problems(tag, git('log', '-1', '--format=%B', tag + '^{commit}'))
        owner = f'{OWNER_NAME} <{OWNER_EMAIL}>'
        for role, fmt in (('author', '%an <%ae>'), ('committer', '%cn <%ce>')):
            who = git('log', '-1', '--format=' + fmt, tag + '^{commit}')
            if who != owner:
                errors.append(f'release commit {role} is {who!r}, expected {owner!r}')
        tagger = git('tag', '-l', '--format=%(taggername) %(taggeremail)', tag)
        if tagger != f'{OWNER_NAME} <{OWNER_EMAIL}>':
            errors.append(f'tagger is {tagger!r}, expected {owner!r}')
    except subprocess.CalledProcessError:
        errors.append(tag + ' does not exist locally')
    notes = ROOT / '.github/releases' / (tag + '.md')
    if not notes.is_file():
        return errors + [f'missing release notes {notes.relative_to(ROOT)}']
    lines = notes.read_text().splitlines()
    if not lines or not re.fullmatch(r'# ' + re.escape(tag) + r' · \S.*', lines[0]):
        errors.append(f'release notes must start with "# {tag} · 中文摘要"')
    body = '\n'.join(lines[1:])
    for heading in ('## 新增与修复', '## 验收与限制'):
        if heading not in body:
            errors.append(f'release notes lack "{heading}"')
    if re.search(r'\bTODO\b|\{\{', body):
        errors.append('release notes contain placeholders')
    return errors


def subject_problems(tag, message):
    """The release commit message: one Chinese subject line ending in the version."""
    lines = message.strip('\n').split('\n')
    subject, errors = lines[0], []
    verbs = '|'.join(SUBJECT_VERBS)
    if not re.fullmatch(rf'(?:{verbs}) (?=.*[一-鿿])\S.*\S {re.escape(tag)}', subject):
        errors.append(
            f'release commit subject {subject!r} must be "修复 <中文摘要> {tag}"'
            f' or "更新 <中文摘要> {tag}"'
        )
    if re.search(r'^co-authored-by:', message, re.IGNORECASE | re.MULTILINE):
        errors.append('release commit must not carry Co-authored-by trailers')
    return errors


def required_check_names():
    return [
        line.strip()
        for line in REQUIRED_CHECKS.read_text().splitlines()
        if line.strip() and not line.startswith('#')
    ]


def released_helper_problems(require_tags):
    """Every root helper file a tagged release installed must be recognized.

    scripts/proxy_repair/root_helper.py RELEASED_HELPERS decides whether an installed helper
    keeps working, is upgraded with consent, or needs a person; a released
    file missing there would strand every host that installed it.
    """
    tree = ast.parse((ROOT / 'scripts/proxy_repair/root_helper.py').read_text())
    released = next(
        ast.literal_eval(node.value)
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(getattr(t, 'id', None) == 'RELEASED_HELPERS' for t in node.targets)
    )
    tags = [t for t in git('tag', '-l', 'v*').split() if re.fullmatch(r'v\d+\.\d+\.\d+', t)]
    if not tags:
        return (
            ['release tags unavailable; fetch tags to verify released helpers']
            if require_tags
            else []
        )
    errors = []
    for name, source in (
        ('helper', 'scripts/proxy-root.py'),
        ('proxy_config.py', 'scripts/proxy_config.py'),
    ):
        bundled = hashlib.sha256((ROOT / source).read_bytes()).hexdigest()
        for tag in tags:
            try:
                data = subprocess.run(
                    ['git', '-C', str(ROOT), 'show', f'{tag}:{source}'],
                    check=True,
                    stdout=subprocess.PIPE,
                    stderr=subprocess.DEVNULL,
                ).stdout
            except subprocess.CalledProcessError:
                continue
            digest = hashlib.sha256(data).hexdigest()
            if digest != bundled and digest not in released.get(name, {}):
                errors.append(f'{tag} {source} is not listed in RELEASED_HELPERS')
    return errors


def ruleset_problems():
    """The stored ruleset definitions must match what releases require."""
    errors = []
    try:
        main = json.loads((RULESETS / 'main.json').read_text())
        tags = json.loads((RULESETS / 'tags.json').read_text())
    except (OSError, ValueError) as error:
        return [f'rulesets: {error}']
    for name, ruleset in (('main.json', main), ('tags.json', tags)):
        if ruleset.get('enforcement') != 'active' or ruleset.get('bypass_actors'):
            errors.append(f'rulesets/{name}: must be active with no bypass actors')
    rules = {rule['type']: rule for rule in main.get('rules', [])}
    if main.get('conditions', {}).get('ref_name', {}).get('include') != ['refs/heads/main']:
        errors.append('rulesets/main.json: must target refs/heads/main only')
    for kind in (
        'deletion',
        'non_fast_forward',
        'required_linear_history',
        'required_status_checks',
    ):
        if kind not in rules:
            errors.append(f'rulesets/main.json: missing {kind}')
    contexts = (
        rules.get('required_status_checks', {})
        .get('parameters', {})
        .get('required_status_checks', [])
    )
    names = required_check_names()
    if sorted(c.get('context') for c in contexts) != sorted(names) or len(set(names)) != len(names):
        errors.append(
            'rulesets/main.json: required checks differ from tools/ci/required-checks.txt'
        )
    if any(c.get('integration_id') != GITHUB_ACTIONS_APP for c in contexts):
        errors.append('rulesets/main.json: every required check must come from GitHub Actions')
    if tags.get('target') != 'tag' or tags.get('conditions', {}).get('ref_name', {}).get(
        'include'
    ) != ['refs/tags/v*']:
        errors.append('rulesets/tags.json: must target refs/tags/v*')
    if not {'deletion', 'update'} <= {rule['type'] for rule in tags.get('rules', [])}:
        errors.append('rulesets/tags.json: tags must be protected against update and deletion')
    return errors


def wait_for_checks(sha, seconds):
    """Poll until no required check on `sha` is still running, or time runs out."""
    deadline = time.monotonic() + seconds
    while True:
        pending = [
            e
            for e in check_problems(sha)
            if '(queued/' in e or '(in_progress/' in e or '(waiting/' in e or '(pending/' in e
        ]
        if not pending or time.monotonic() >= deadline:
            return
        print(
            f'release check: waiting for {len(pending)} required checks still running', flush=True
        )
        time.sleep(max(1, min(30, deadline - time.monotonic())))


def identity_problems(commit):
    """GitHub's view of the release commit: verified signature, owner account."""
    errors = []
    verification = commit['commit'].get('verification') or {}
    if verification.get('verified') is not True:
        errors.append(
            'release commit signature is not verified by GitHub'
            f' ({verification.get("reason", "unknown")})'
        )
    for role in ('author', 'committer'):
        login = (commit.get(role) or {}).get('login')
        if login != OWNER_LOGIN:
            errors.append(f'release commit {role} account is {login!r}, expected {OWNER_LOGIN!r}')
    return errors


def release_problems(tag, release):
    """The published GitHub Release: stable, for this tag, by the owner."""
    errors = []
    if release.get('tag_name') != tag:
        errors.append(f'release is for {release.get("tag_name")!r}, expected {tag!r}')
    if release.get('draft') or release.get('prerelease'):
        errors.append('release is a draft or prerelease')
    login = (release.get('author') or {}).get('login')
    if login != OWNER_LOGIN:
        errors.append(f'release author is {login!r}, expected {OWNER_LOGIN!r}')
    return errors


def github_api(path):
    token, repo = os.environ.get('GH_TOKEN'), os.environ.get('GITHUB_REPOSITORY')
    if not token or not repo:
        raise SystemExit('release check: GH_TOKEN and GITHUB_REPOSITORY are required')
    request = urllib.request.Request(
        f'https://api.github.com/repos/{repo}/{path}',
        headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json'},
    )
    with urllib.request.urlopen(request, timeout=30) as response:
        return json.load(response)


def check_problems(sha):
    token, repo = os.environ.get('GH_TOKEN'), os.environ.get('GITHUB_REPOSITORY')
    if not token or not repo:
        return ['GH_TOKEN and GITHUB_REPOSITORY are required to verify checks']

    def api(path):
        request = urllib.request.Request(
            f'https://api.github.com/repos/{repo}/{path}',
            headers={'Authorization': 'Bearer ' + token, 'Accept': 'application/vnd.github+json'},
        )
        with urllib.request.urlopen(request, timeout=30) as response:
            return json.load(response)

    errors = identity_problems(api(f'commits/{sha}'))
    runs, page = [], 1
    while True:
        batch = api(f'commits/{sha}/check-runs?per_page=100&page={page}')['check_runs']
        runs += batch
        if len(batch) < 100:
            break
        page += 1
    # The live main ruleset must still require every check (nobody weakened it).
    live = {
        (c['context'], c.get('integration_id'))
        for rule in api('rules/branches/main')
        if rule['type'] == 'required_status_checks'
        for c in rule['parameters']['required_status_checks']
    }
    missing = [n for n in required_check_names() if (n, GITHUB_ACTIONS_APP) not in live]
    if missing:
        errors.append('main ruleset no longer requires: ' + ', '.join(missing))
    for name in required_check_names():
        matching = sorted((r for r in runs if r['name'] == name), key=lambda r: r['id'])
        if not matching:
            errors.append(f'required check missing: {name}')
        elif matching[-1]['status'] != 'completed' or matching[-1]['conclusion'] != 'success':
            latest = matching[-1]
            errors.append(
                f'required check not successful: {name} ({latest["status"]}/{latest["conclusion"]})'
            )
    return errors


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument('--tag')
    parser.add_argument('--require-checks', action='store_true')
    parser.add_argument('--published', action='store_true')
    parser.add_argument(
        '--wait', type=int, default=0, help='Seconds to wait for required checks still running'
    )
    args = parser.parse_args()
    version, errors = version_problems()
    errors += ruleset_problems()
    errors += released_helper_problems(bool(args.tag))
    if args.tag:
        errors += tag_problems(args.tag, version)
    if args.require_checks:
        if not args.tag:
            parser.error('--require-checks needs --tag')
        sha = git('rev-parse', args.tag + '^{commit}')
        if args.wait > 0:
            wait_for_checks(sha, args.wait)
        errors += check_problems(sha)
    if args.published:
        if not args.tag:
            parser.error('--published needs --tag')
        errors += release_problems(args.tag, github_api('releases/tags/' + args.tag))
    for error in errors:
        print('release check:', error, file=sys.stderr)
    if errors:
        return 1
    print(f'release check: v{version} consistent' + (f'; {args.tag} ready' if args.tag else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
