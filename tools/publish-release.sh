#!/usr/bin/env bash
# Publishes the stable GitHub Release for an annotated tag as the owner.
#
# usage: tools/publish-release.sh vX.Y.Z
#
# Runs from the owner's authenticated GitHub CLI (AGENTS.md, release gate).
# Publishes only when all of these hold, and stops at the first that does not:
#   - the CLI is logged in as the owner's account;
#   - the tag is annotated and points at the commit main points at;
#   - the newest "Release" workflow run for that tag and commit succeeded
#     (it verified the tag, owner identity, GitHub-verified signature,
#     versions, notes, every required check and the maintainer privacy scan);
#   - the same release checks pass again here;
#   - no release exists yet for the tag.
# Then it creates the release, verifies its author, state, Chinese title and
# description and the pinned installer, and deletes the version's temporary
# branches with tools/clean-release-branches.sh. It never moves a tag, edits
# an existing release or retries a publication that may already have happened.
set -euo pipefail

TAG=${1:-}
[[ $TAG =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "usage: $0 vX.Y.Z" >&2; exit 2; }
OWNER=nljie1103
REPO=${GITHUB_REPOSITORY:-nljie1103/electerm-web-captcha-plus}
cd "$(dirname "$0")/.."
export GH_PAGER=cat
die() { echo "publish: STOP: $*" >&2; exit 1; }
say() { echo "publish: $*"; }

[ "$(gh api user --jq .login)" = "$OWNER" ] || die "the GitHub CLI is not logged in as $OWNER"
git fetch -q --no-tags origin "+refs/tags/$TAG:refs/tags/$TAG" main
[ "$(git cat-file -t "refs/tags/$TAG")" = tag ] || die "$TAG is not an annotated tag"
SHA=$(git rev-parse "$TAG^{commit}")
[ "$SHA" = "$(git rev-parse origin/main)" ] || die "$TAG is not the commit main points at"

run=$(gh api "repos/$REPO/actions/workflows/release.yml/runs?event=push&head_sha=$SHA&per_page=20" \
  --jq "[.workflow_runs[] | select(.head_branch == \"$TAG\")] | sort_by(.id) | last
        | if . == null then \"none\" else \"\(.id) \(.status) \(.conclusion)\" end")
[ "$run" != none ] || die "no Release workflow run for $TAG at $SHA"
read -r run_id run_status run_conclusion <<<"$run"
[ "$run_status/$run_conclusion" = completed/success ] ||
  die "Release workflow run $run_id is $run_status/$run_conclusion"
say "release gate run $run_id succeeded on $SHA"

# The same checks again, from here, with the owner's token kept in the environment.
GH_TOKEN=$(gh auth token) GITHUB_REPOSITORY=$REPO \
  python3 tools/check-release.py --tag "$TAG" --require-checks ||
  die 'release checks fail'

if gh api "repos/$REPO/releases/tags/$TAG" --silent 2>/dev/null; then
  die "a release for $TAG already exists; verify it instead of publishing again"
fi

notes=".github/releases/$TAG.md"
title=$(git show "$TAG:$notes" | head -n 1 | sed 's/^# //')
body=$(mktemp)
trap 'rm -f "$body"' EXIT
git show "$TAG:$notes" | tail -n +2 | sed '/./,$!d' >"$body"
gh release create "$TAG" -R "$REPO" --verify-tag --latest --title "$title" --notes-file "$body"
say "published $TAG"

GH_TOKEN=$(gh auth token) GITHUB_REPOSITORY=$REPO \
  python3 tools/check-release.py --tag "$TAG" --published || die 'published release fails verification'
installer=$(curl -fsSL "https://raw.githubusercontent.com/$REPO/$TAG/bootstrap.sh")
grep -qx "  local version=$TAG" <<<"$installer" || die 'pinned installer does not name the version'
gh release view "$TAG" -R "$REPO" --json author,tagName,isDraft,isPrerelease,url \
  --jq '"author=\(.author.login) tag=\(.tagName) draft=\(.isDraft) prerelease=\(.isPrerelease) \(.url)"'
say "verified $TAG"
tools/clean-release-branches.sh "$TAG" || die 'temporary branches were not cleaned up'
