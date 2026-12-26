#!/usr/bin/env python3
"""Release integrity checks.

python3 tools/check-release.py
    Version consistency across package files, bootstrap.sh and the docs,
    every release notes file and the template for new ones (Simplified Chinese
    only), the release key and signature verifier bootstrap.sh pins,
    the stored rulesets against tools/ci/required-checks.txt, and (when
    tags are available) every released root helper file being recognized.
python3 tools/check-release.py --tag vX.Y.Z
    Also the annotated tag; the release commit message (`vX.Y.Z 中文变更摘要`,
    a short Simplified Chinese body pointing to the release notes); that it
    is the only commit of the version (exactly one commit after the previous
    version tag); the owner identity of its author, committer and tagger;
    and the release notes (Simplified Chinese title, headings and prose).
python3 tools/check-release.py --tag vX.Y.Z --require-checks [--candidate] [--wait SECONDS]
    Also every required GitHub Actions check on the tagged commit
    (needs GH_TOKEN and GITHUB_REPOSITORY): the newest run of each must
    have succeeded. Fast-forwarding main starts new runs on the same
    commit; --wait polls until none is missing or in progress. Checks that
    failed, or are missing or unfinished at the end, fail: the release
    workflow must fail closed.
    GitHub must also report the commit's signature as verified and link
    its author and committer to the owner's account, and main must point
    at exactly the tagged commit; with --candidate it may still be at that
    commit's parent.
python3 tools/check-release.py --tag vX.Y.Z --published
    After publication: the GitHub Release for the tag is stable (not a
    draft or prerelease), its author is the owner's account, and its title
    and description are the release notes (Simplified Chinese).
python3 tools/check-release.py --branches
    The repository's branches (GH_TOKEN, GITHUB_REPOSITORY): main, plus
    dev/vX.Y.Z and release/vX.Y.Z only for versions newer than the latest
    published release. Anything else is a temporary branch left behind.
python3 tools/check-release.py --releases
    Every published GitHub Release: title and description are Simplified
    Chinese only, also after somebody edited one by hand.

Simplified Chinese is checked without guessing a language: the text must
contain Chinese, and outside code (fenced blocks, `inline code`, URLs) no
run of three or more Latin words with two lowercase words in it may appear
(English prose). Release notes are Simplified Chinese only, every heading
included; an English version or section is refused. Product names, identifiers,
commands, paths and variables stay as they are; put commands in backticks.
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
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / 'scripts'))
from manager import signature  # noqa: E402

DOCS = ('README.md', 'README_en.md', 'docs/install.md', 'docs/install.zh-CN.md')
# Every versioned reference users copy: installer URL, clone, pinned upgrade,
# badge and release link.
REFERENCES = (
    r'/(v\d+\.\d+\.\d+)/bootstrap\.sh',
    r'--branch (v\d+\.\d+\.\d+)',
    r'--version (v\d+\.\d+\.\d+)',
    r'tag -v (v\d+\.\d+\.\d+)',
    r'badge/version-(v\d+\.\d+\.\d+)',
    r'releases/tag/(v\d+\.\d+\.\d+)',
)
REQUIRED_CHECKS = ROOT / 'tools/ci/required-checks.txt'
RULESETS = ROOT / '.github/rulesets'
NOTES = ROOT / '.github/releases'
GITHUB_ACTIONS_APP = 15368
# The sole release owner. Author, committer and tagger of every new release,
# and the account that publishes the GitHub Release (AGENTS.md).
OWNER_NAME = 'Jiu Liu'
OWNER_EMAIL = '59471244+nljie1103@users.noreply.github.com'
OWNER_LOGIN = 'nljie1103'
# How check_problems names a check that has not finished.
RUNNING = re.compile(r'\((?:queued|in_progress|waiting|pending|requested)/')
# The release commit (AGENTS.md, CONTRIBUTING.md): subject `vX.Y.Z 中文变更摘要`,
# version first with nothing before it; a short Chinese body whose pointer
# line names the release notes.
NOTES_POINTER = '完整说明见 .github/releases/{tag}.md。'
BODY_LINES_MAX = 8
# Headings every release notes file has, as whole lines.
NOTES_HEADINGS = ('## 新增与修复', '## 迁移', '## 验收与限制')
# Historical exceptions, kept as published (no history is rewritten): the
# commit messages of these releases do not follow the convention.
HISTORICAL_SUBJECTS = {
    'v0.10.0': '更新 验证码可用性与备用验证、天爱运行时、管理命令与 Nginx 作用域分析 v0.10.0',
}
# Published in v0.8.0: an error message quoted from Nginx's unit and a term.
HISTORICAL_PROSE = {'v0.8.0': ('service has no main process', 'root Nginx master')}
CJK = re.compile(r'[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]')
# Names that stay in English in Chinese text; longest first.
NAMES = sorted(
    (
        'Electerm Web CAPTCHA Plus',
        'Electerm Web',
        'CAPTCHA Plus',
        'GitHub Actions',
        'GitHub Release',
        'Docker Compose',
        'Stage A',
        'Stage B',
        'BT Panel',
        "Let's Encrypt",
        'Google reCAPTCHA',
        'Cloudflare Turnstile',
        'Node.js',
    ),
    key=len,
    reverse=True,
)
WORD = re.compile(r"[A-Za-z][A-Za-z'’]*")


def english_prose(text):
    """Snippets of English prose in Chinese text, outside code, URLs and names."""
    text = re.sub(r'```.*?```', ' ', text, flags=re.DOTALL)
    text = re.sub(r'`[^`\n]*`', ' ', text)
    text = re.sub(r'\]\([^)]*\)', ']', text)
    text = re.sub(r'<?https?://\S+', ' ', text)
    for name in NAMES:
        text = text.replace(name, ' ')
    found = []
    # A run: Latin words separated only by spaces and light punctuation.
    run = re.compile(r"[A-Za-z][A-Za-z'’]*(?:[ \t]*[,;:()/&-]?[ \t]+[A-Za-z][A-Za-z'’]*)+")
    for match in run.finditer(text):
        words = WORD.findall(match.group(0))
        lower = [w for w in words if len(w) > 1 and w == w.lower()]
        if len(words) >= 3 and len(lower) >= 2:
            found.append(match.group(0))
    return found


def chinese_problems(what, text):
    """Problems with a text that must be Simplified Chinese."""
    errors = []
    if not CJK.search(text):
        errors.append(f'{what} has no Simplified Chinese text')
    for snippet in english_prose(text)[:5]:
        errors.append(f'{what} contains English prose: {snippet!r}')
    return errors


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
    errors += signature_problems()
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
    # Not only when the tag is made: in every CI run.
    errors += all_notes_problems()
    notes = NOTES / f'v{version}.md'
    if notes.is_file():
        errors += notes_problems('v' + version, notes.read_text())
    return version, errors


def signature_problems():
    """bootstrap.sh pins the verifier and the newest release key, and the
    installation guides publish that key's fingerprint."""
    errors = []
    script = (ROOT / 'bootstrap.sh').read_text()
    key = signature.RELEASE_KEYS[-1][0]
    digest = hashlib.sha256((ROOT / 'scripts/manager/signature.py').read_bytes()).hexdigest()
    for name, value in (('key', key), ('verifier', digest)):
        if f'\n  local {name}={value}\n' not in script:
            errors.append(f'bootstrap.sh does not pin the current release {name}: {value}')
    for path in ('bootstrap.sh', 'docs/install.md', 'docs/install.zh-CN.md', 'SECURITY.md'):
        if signature.fingerprint(key) not in (ROOT / path).read_text():
            errors.append(f'{path} does not name the release key {signature.fingerprint(key)}')
    return errors


def tag_problems(tag, version):
    errors = []
    if tag != 'v' + version:
        return [f'tag {tag} does not match package version v{version}']
    # What every installed copy will require of this tag. A release that fails
    # here could not be installed by anyone.
    try:
        signature.verify_release(ROOT, tag)
    except signature.SignatureError as exc:
        errors.append('installers would refuse this release: ' + str(exc))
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
    try:
        errors += history_problems(tag)
    except subprocess.CalledProcessError:
        errors.append('cannot read the history of ' + tag)
    notes = ROOT / '.github/releases' / (tag + '.md')
    if not notes.is_file():
        return errors + [f'missing release notes {notes.relative_to(ROOT)}']
    return errors + notes_problems(tag, notes.read_text())


def notes_problems(tag, text):
    """The release notes: `# vX.Y.Z · 中文摘要`, the headings, Chinese throughout."""
    errors = []
    lines = text.splitlines()
    if not lines or not re.fullmatch(r'# ' + re.escape(tag) + r' · \S.*', lines[0]):
        errors.append(f'release notes must start with "# {tag} · 中文摘要"')
    else:
        errors += chinese_problems('release title', lines[0][len('# ' + tag + ' · ') :])
    body = '\n'.join(lines[1:])
    headings = [line for line in body.splitlines() if line.startswith('#')]
    for heading in NOTES_HEADINGS:
        if heading not in headings:
            errors.append(f'release notes lack the heading line "{heading}"')
    errors += notes_language_problems('release notes', body)
    if re.search(r'\bTODO\b|\{\{', body):
        errors.append('release notes contain placeholders')
    return errors


def notes_language_problems(what, body):
    """Release notes are Simplified Chinese only: every heading and the text.
    There is no English version, section, translation or summary in them."""
    errors = []
    for line in body.splitlines():
        if line.startswith('#'):
            errors += chinese_problems(f'{what} heading {line!r}', line)
    return errors + chinese_problems(what, body)


def without_historical_prose(tag, text):
    for term in HISTORICAL_PROSE.get(tag, ()):
        text = text.replace(term, ' ')
    return text


def all_notes_problems():
    """Every notes file in the repository, and the template new ones start from."""
    errors = notes_problems('vX.Y.Z', (NOTES / 'TEMPLATE.md').read_text())
    for path in sorted(NOTES.glob('v*.md')):
        body = '\n'.join(path.read_text().splitlines()[1:])
        errors += notes_language_problems(
            f'{path.name}:', without_historical_prose(path.stem, body)
        )
    return errors


def published_language_problems(releases):
    """Every published Release, whoever changed it last and however."""
    errors = []
    for release in releases:
        tag = release.get('tag_name') or ''
        errors += chinese_problems(f'{tag}: title', (release.get('name') or '').replace(tag, ' '))
        body = (release.get('body') or '').replace('\r\n', '\n')
        errors += notes_language_problems(
            f'{tag}: description', without_historical_prose(tag, body)
        )
    return errors


def notes_title_body(text):
    """(title, body) of a GitHub Release made from a notes file."""
    lines = text.splitlines()
    return lines[0][2:].strip() if lines else '', '\n'.join(lines[1:]).strip()


def version_key(tag):
    return tuple(int(n) for n in tag[1:].split('.'))


def previous_tag(tag):
    tags = [t for t in git('tag', '-l', 'v*').split() if re.fullmatch(r'v\d+\.\d+\.\d+', t)]
    older = sorted((t for t in tags if version_key(t) < version_key(tag)), key=version_key)
    return older[-1] if older else None


def history_problems(tag):
    """Exactly one commit for the version: the tagged commit's parent is the
    previous version's commit, and no other commit on main names the version."""
    errors = []
    sha = git('rev-parse', tag + '^{commit}')
    previous = previous_tag(tag)
    if previous:
        base = git('rev-parse', previous + '^{commit}')
        parents = git('rev-list', '--parents', '-n', '1', sha).split()[1:]
        if parents != [base]:
            count = git('rev-list', '--count', f'{base}..{sha}')
            errors.append(
                f'{tag} must be exactly one commit on top of {previous};'
                f' found {count} commits since {previous}'
            )
    branch = 'refs/remotes/origin/main'
    if subprocess.run(
        ['git', '-C', str(ROOT), 'rev-parse', '-q', '--verify', branch],
        stdout=subprocess.DEVNULL,
    ).returncode:
        branch = sha
    pattern = re.compile(rf'(?:^|\s){re.escape(tag)}(?:\s|$)')
    others = [
        line.split(' ', 1)[0][:12]
        for line in git('log', '--format=%H %s', branch).splitlines()
        if line.split(' ', 1)[0] != sha
        and pattern.search(line.split(' ', 1)[1] if ' ' in line else '')
    ]
    if others:
        errors.append(f'other commits on main name {tag}: ' + ', '.join(others))
    return errors


def subject_problems(tag, message):
    """The release commit message: `vX.Y.Z 中文变更摘要` and a short Chinese body.

    The historical exception (HISTORICAL_SUBJECTS) is accepted only
    with their exact published subject.
    """
    lines = message.strip('\n').split('\n')
    subject, errors = lines[0], []
    if re.search(r'^co-authored-by:', message, re.IGNORECASE | re.MULTILINE):
        errors.append('release commit must not carry Co-authored-by trailers')
    if HISTORICAL_SUBJECTS.get(tag) == subject:
        return errors
    match = re.fullmatch(re.escape(tag) + r' (\S(?:.*\S)?)', subject)
    if not match:
        return errors + [
            f'release commit subject {subject!r} must be "{tag} 中文变更摘要":'
            ' the version first, nothing before it, then a space and the summary'
        ]
    summary = match.group(1)
    # Chinese summaries may start with 更新 or 修复 (`v0.13.0 更新仓库结构`);
    # English release words and a second version number may not.
    if re.match(r'(?:fix|update|release|feat|chore)\b', summary, re.I):
        errors.append(
            f'release commit subject {subject!r}: no English prefix word before the summary'
        )
    if re.search(r'\bv?\d+\.\d+\.\d+\b', summary):
        errors.append(
            f'release commit subject {subject!r}: the version goes first only, never again at the end'
        )
    errors += chinese_problems('release commit subject', summary)
    words = WORD.findall(re.sub(r'`[^`]*`', ' ', summary))
    if len([w for w in words if len(w) > 1 and w == w.lower()]) >= 2:
        errors.append(
            f'release commit subject {subject!r} is not Chinese: it has English words'
            ' (names and identifiers may stay; put commands in backticks)'
        )
    if len(lines) < 3 or lines[1] != '':
        return errors + [
            f'release commit body is missing: a blank line, then "{NOTES_POINTER.format(tag=tag)}"'
        ]
    body = [line for line in lines[2:] if line.strip()]
    if NOTES_POINTER.format(tag=tag) not in body:
        errors.append(f'release commit body must contain "{NOTES_POINTER.format(tag=tag)}"')
    if len(body) > BODY_LINES_MAX:
        errors.append(
            f'release commit body has {len(body)} lines; keep it short (at most'
            f' {BODY_LINES_MAX}) and put the details in the release notes'
        )
    errors += chinese_problems('release commit body', '\n'.join(body))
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


def wait_for_checks(sha, seconds, main_at=None):
    """Poll until no required check on `sha` is missing or still running, one
    has failed, or time runs out. A request that fails is asked again: the
    verdict is the caller's own check afterwards, never this one."""
    deadline = time.monotonic() + seconds
    while True:
        try:
            checks = [e for e in check_problems(sha, main_at) if e.startswith('required check ')]
        except (urllib.error.URLError, OSError) as exc:
            print(f'release check: GitHub did not answer ({exc})', flush=True)
            checks, pending = [], ['unknown']
        else:
            pending = [
                e for e in checks if e.startswith('required check missing') or RUNNING.search(e)
            ]
        if not pending or len(pending) < len(checks) or time.monotonic() >= deadline:
            return
        print(f'release check: waiting for {len(pending)} required checks', flush=True)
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


def release_problems(tag, release, notes=None):
    """The published GitHub Release: stable, for this tag, by the owner, and
    its title and description are the release notes (Simplified Chinese)."""
    errors = []
    title, body = release.get('name') or '', (release.get('body') or '').strip()
    if notes is not None:
        expected_title, expected_body = notes_title_body(notes)
        if title != expected_title:
            errors.append(f'release title {title!r} differs from the release notes title')
        if body.replace('\r\n', '\n') != expected_body:
            errors.append('release description differs from the release notes')
    if not re.fullmatch(re.escape(tag) + r' · \S.*', title):
        errors.append(f'release title {title!r} must be "{tag} · 中文摘要"')
    else:
        errors += chinese_problems('release title', title[len(tag + ' · ') :])
    errors += notes_language_problems('release description', body.replace('\r\n', '\n'))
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


def check_problems(sha, main_at=None):
    """`main_at`: commits main may point at; only `sha` itself by default."""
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
    main = api('branches/main')['commit']['sha']
    if main not in (main_at or [sha]):
        errors.append(f'main points at {main[:12]}, not at the tested release commit {sha[:12]}')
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


def branch_problems(names, latest):
    """Branches left behind: anything but main and the temporary branches of
    versions newer than the latest published release."""
    errors = []
    for name in sorted(names):
        if name == 'main':
            continue
        match = re.fullmatch(r'(?:dev|release)/(v\d+\.\d+\.\d+)', name)
        if not match:
            errors.append(f'branch {name} is not main or a dev/ or release/ version branch')
        elif latest and version_key(match.group(1)) <= version_key(latest):
            errors.append(f'branch {name} was left behind: {latest} is already published')
    if 'main' not in names:
        errors.append('branch main is missing')
    return errors


def published_releases():
    out, page = [], 1
    while True:
        batch = github_api(f'releases?per_page=100&page={page}')
        out += [r for r in batch if not r.get('draft')]
        if len(batch) < 100:
            return out
        page += 1


def remote_branches():
    names, page = [], 1
    while True:
        batch = github_api(f'branches?per_page=100&page={page}')
        names += [b['name'] for b in batch]
        if len(batch) < 100:
            return names
        page += 1


def main():
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument('--tag')
    parser.add_argument('--require-checks', action='store_true')
    parser.add_argument('--candidate', action='store_true')
    parser.add_argument('--published', action='store_true')
    parser.add_argument('--branches', action='store_true')
    parser.add_argument('--releases', action='store_true')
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
        main_at = [sha, git('rev-parse', sha + '~1')] if args.candidate else None
        if args.wait > 0:
            wait_for_checks(sha, args.wait, main_at)
        errors += check_problems(sha, main_at)
    if args.published:
        if not args.tag:
            parser.error('--published needs --tag')
        notes = git('show', f'{args.tag}:.github/releases/{args.tag}.md')
        errors += release_problems(args.tag, github_api('releases/tags/' + args.tag), notes)
    if args.branches:
        latest = github_api('releases/latest').get('tag_name')
        errors += branch_problems(remote_branches(), latest)
    if args.releases:
        errors += published_language_problems(published_releases())
    for error in errors:
        print('release check:', error, file=sys.stderr)
    if errors:
        return 1
    print(f'release check: v{version} consistent' + (f'; {args.tag} ready' if args.tag else ''))
    return 0


if __name__ == '__main__':
    sys.exit(main())
