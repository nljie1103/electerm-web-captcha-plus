#!/usr/bin/env bash
# Deletes a published version's temporary branches and verifies that only
# main and branches of newer versions remain (AGENTS.md, "Branches").
#
# usage: tools/clean-release-branches.sh vX.Y.Z
#
# Runs from the owner's authenticated GitHub CLI after the release for the
# tag has been published and verified. A branch is deleted only when its
# tree equals the tag's tree, so all of its content is in the release; a
# branch that still differs is kept and reported, and the script fails.
# It never touches main or tags.
set -euo pipefail

TAG=${1:-}
[[ $TAG =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "usage: $0 vX.Y.Z" >&2; exit 2; }
REPO=${GITHUB_REPOSITORY:-nljie1103/electerm-web-captcha-plus}
cd "$(dirname "$0")/.."
export GH_PAGER=cat
die() { echo "clean: STOP: $*" >&2; exit 1; }
say() { echo "clean: $*"; }

[ "$(gh api "repos/$REPO/releases/tags/$TAG" --jq .draft)" = false ] || die "$TAG is not published"
git fetch -q --prune origin "+refs/tags/$TAG:refs/tags/$TAG" '+refs/heads/*:refs/remotes/origin/*'
tree=$(git rev-parse "$TAG^{tree}")
kept=0
while read -r ref; do
  b=${ref#refs/remotes/origin/}
  case $b in
    "dev/$TAG" | "release/$TAG" | "dev/$TAG"-r* | "release/$TAG"-r*) ;;
    *) continue ;;
  esac
  if [ "$(git rev-parse "$ref^{tree}")" = "$tree" ]; then
    git push -q origin --delete "$b"
    git branch -q -D "$b" 2>/dev/null || true
    say "deleted $b (same tree as $TAG)"
  else
    say "kept $b: its tree differs from $TAG; merge or review it before deleting"
    kept=1
  fi
done < <(git for-each-ref --format='%(refname)' refs/remotes/origin/)
git fetch -q --prune origin
[ "$kept" = 0 ] || die 'temporary branches with other content remain'
GH_TOKEN=${GH_TOKEN:-$(gh auth token)} GITHUB_REPOSITORY=$REPO \
  python3 tools/check-release.py --branches || die 'branches left behind'
say "only main and branches of newer versions remain"
