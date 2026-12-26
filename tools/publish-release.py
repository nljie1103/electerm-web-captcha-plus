#!/usr/bin/env python3
"""Publish the GitHub Release of a verified tag, inside the Release workflow.

usage: tools/publish-release.py vX.Y.Z   (only .github/workflows/release.yml runs it)

The workflow's first job verified the tag, the owner's signatures and
identity, the versions, the notes, every required check and the privacy
scan. This job runs only after it succeeded, on the same tag object, and
needs nothing outside GitHub: no other machine, session or credential.

The Release belongs to the owner's account, never to github-actions[bot]:
tools/start-release.sh created it as a draft with the owner's GitHub CLI
before it pushed the candidate. Here the draft gets the title and description of
the tagged notes and is published. Without such a draft nothing is published.

Run again (re-run the workflow, never move the tag) it finishes what is
missing: a Release that is already public is only verified.
"""

import importlib.util
import json
import os
import re
import sys
import time
import urllib.error
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location('check_release', ROOT / 'tools/check-release.py')
check_release = importlib.util.module_from_spec(spec)
spec.loader.exec_module(check_release)

OWNER = check_release.OWNER_LOGIN
ATTEMPTS = 3  # the first one and two retries
DELAY_SECONDS = 10


class Stop(Exception):
    """Nothing more is done; the message says why."""


def fetch(url, method='GET', body=None, token=None):
    """The response body. Every request here may be repeated: reads, and one
    update that always writes the same values."""
    headers = {'Accept': 'application/vnd.github+json'}
    if token:
        headers['Authorization'] = 'Bearer ' + token
    data = json.dumps(body).encode() if body is not None else None
    for attempt in range(1, ATTEMPTS + 1):
        request = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                return response.read()
        except urllib.error.HTTPError as exc:
            if exc.code < 500 and exc.code != 429:
                raise Stop(f'{method} {url}: HTTP {exc.code}') from exc
            problem = f'HTTP {exc.code}'
        except (urllib.error.URLError, OSError) as exc:
            problem = str(exc)
        if attempt == ATTEMPTS:
            raise Stop(f'{method} {url}: {problem} ({ATTEMPTS} attempts)')
        time.sleep(DELAY_SECONDS)


def api(path, method='GET', body=None):
    url = 'https://api.github.com/repos/' + os.environ['GITHUB_REPOSITORY'] + '/' + path
    return json.loads(fetch(url, method, body, os.environ['GH_TOKEN']))


def releases_for(tag):
    """Every release of the tag, drafts included (they need contents: write)."""
    found, page = [], 1
    while True:
        batch = api(f'releases?per_page=100&page={page}')
        found += [r for r in batch if r.get('tag_name') == tag]
        if len(batch) < 100:
            return found
        page += 1


def the_release(tag):
    """The owner's draft or, on a repeated run, the owner's public Release."""
    found = releases_for(tag)
    if not found:
        raise Stop(
            f'no draft Release for {tag}. The owner creates it: tools/start-release.sh {tag}; '
            'then re-run this workflow'
        )
    if len(found) > 1:
        raise Stop(f'{len(found)} releases exist for {tag}; the owner must keep exactly one')
    release = found[0]
    author = (release.get('author') or {}).get('login')
    if author != OWNER:
        raise Stop(f'the release for {tag} belongs to {author!r}, not to {OWNER!r}')
    if release.get('assets'):
        raise Stop('the draft has uploaded files; releases of this project have none')
    return release


def publish(tag, notes):
    """Publish the draft with exactly the tagged notes; returns the public Release."""
    release = the_release(tag)
    if release['draft']:
        title, body = check_release.notes_title_body(notes)
        content = {'tag_name': tag, 'name': title, 'body': body, 'prerelease': False}
        done = api(
            f'releases/{release["id"]}',
            'PATCH',
            {**content, 'draft': False, 'make_latest': 'true'},
        )
        author = (done.get('author') or {}).get('login')
        if author != OWNER:
            # Never left public under another identity.
            api(f'releases/{release["id"]}', 'PATCH', {**content, 'draft': True})
            raise Stop(f'GitHub names {author!r} as the publisher, not {OWNER!r}; withdrawn')
        print(f'publish: published {tag}')
    else:
        print(f'publish: {tag} is already public; verifying it')
    return verified(tag, notes)


def verified(tag, notes):
    for attempt in range(1, ATTEMPTS + 1):
        release = api('releases/tags/' + tag)
        problems = check_release.release_problems(tag, release, notes)
        if api('releases/latest').get('tag_name') != tag:
            problems.append(f'{tag} is not the latest release')
        if not problems:
            return release
        if attempt < ATTEMPTS:
            time.sleep(DELAY_SECONDS)
    raise Stop('the published release fails verification: ' + '; '.join(problems))


def check_installer(tag):
    """The pinned installer users copy is the tagged one."""
    url = f'https://raw.githubusercontent.com/{os.environ["GITHUB_REPOSITORY"]}/{tag}/bootstrap.sh'
    served = fetch(url).decode()
    if served.strip() != check_release.git('show', tag + ':bootstrap.sh'):
        raise Stop('the pinned installer differs from the tagged one')
    if f'\n  local version={tag}\n' not in served:
        raise Stop('the pinned installer does not name the version')


def main(argv):
    if len(argv) != 2 or not re.fullmatch(r'v\d+\.\d+\.\d+', argv[1]):
        print('usage: publish-release.py vX.Y.Z', file=sys.stderr)
        return 2
    tag = argv[1]
    try:
        if (os.environ.get('GITHUB_ACTIONS'), os.environ.get('GITHUB_REF')) != (
            'true',
            'refs/tags/candidate/' + tag,
        ):
            raise Stop(
                'only the Release workflow of this candidate publishes it; re-run that workflow'
            )
        # The very tag object the first job verified.
        if check_release.git('rev-parse', 'refs/tags/' + tag) != os.environ.get('VERIFIED_TAG'):
            raise Stop(f'{tag} is not the tag object that was verified')
        release = publish(tag, check_release.git('show', f'{tag}:.github/releases/{tag}.md'))
        check_installer(tag)
    except Stop as exc:
        print('publish: STOP:', exc, file=sys.stderr)
        return 1
    print(f'publish: verified {tag}: author={release["author"]["login"]} {release["html_url"]}')
    return 0


if __name__ == '__main__':
    sys.exit(main(sys.argv))
