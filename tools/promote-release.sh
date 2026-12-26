#!/usr/bin/env bash
# Fast-forwards main to a verified release commit and puts the owner's signed
# tag in place, inside the Release workflow.
#
# usage: tools/promote-release.sh vX.Y.Z   (only .github/workflows/release.yml runs it)
#
# It creates nothing: the commit and the tag object are the owner's, exactly as
# signed. main only ever moves forward, by this one commit, and its ruleset
# refuses a commit whose required checks have not passed. A tag that is already
# public is never moved. Run again, it does only what is missing.
set -euo pipefail

TAG=${1:-}
[[ $TAG =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "usage: $0 vX.Y.Z" >&2; exit 2; }
REPO=${GITHUB_REPOSITORY:-nljie1103/electerm-web-captcha-plus}
cd "$(dirname "$0")/.."
export GH_PAGER=cat GIT_TERMINAL_PROMPT=0
die() { echo "promote: STOP: $*" >&2; exit 1; }
say() { echo "promote: $*"; }

[ "${GITHUB_ACTIONS:-}" = true ] && [ "${GITHUB_REF:-}" = "refs/tags/candidate/$TAG" ] ||
  die 'only the Release workflow of this candidate does this; re-run that workflow'
OBJECT=$(git rev-parse "refs/tags/$TAG")
[ "$OBJECT" = "${VERIFIED_TAG:-}" ] || die "$TAG is not the tag object that was verified"
SHA=$(git rev-parse "$OBJECT^{commit}")

remote() { timeout 60 git ls-remote origin "$1" | cut -f1; }
# The API's answer does not decide, the ref does: a failed call may have
# arrived. Never forced, so main can only move forward.
moved() { [ "$(remote "$1")" = "$2" ] || die "$1 was not updated; the reason is above"; }

main=$(remote refs/heads/main)
if [ "$main" != "$SHA" ]; then
  [ "$main" = "$(git rev-parse "$SHA~1")" ] || die 'the release commit is not the next commit of main'
  timeout 60 gh api -X PATCH "repos/$REPO/git/refs/heads/main" -f sha="$SHA" -F force=false --silent || true
  moved refs/heads/main "$SHA"
fi
say "main is at $SHA"
public=$(remote "refs/tags/$TAG")
if [ -z "$public" ]; then
  timeout 60 gh api -X POST "repos/$REPO/git/refs" -f ref="refs/tags/$TAG" -f sha="$OBJECT" --silent || true
  moved "refs/tags/$TAG" "$OBJECT"
elif [ "$public" != "$OBJECT" ]; then
  die "$TAG is already public as another tag"
fi
say "$TAG is the owner's tag $OBJECT"
