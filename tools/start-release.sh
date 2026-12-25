#!/usr/bin/env bash
# Starts a release as the owner, then ends: GitHub Actions does the rest.
#
# usage: tools/start-release.sh vX.Y.Z
#
# Runs from the owner's authenticated GitHub CLI with the release commit
# checked out, after every required check passed on it (AGENTS.md, "Release
# gate"). In this order, and stopping at the first condition that does not
# hold:
#   1. the signed, annotated tag is created locally and passes the release
#      checks every installation and the workflow will repeat;
#   2. main is fast-forwarded (the ruleset refuses a commit without its checks);
#   3. the Release is created as a draft, so that it belongs to the owner's
#      account and not to github-actions[bot];
#   4. the tag is pushed, which triggers .github/workflows/release.yml.
# That workflow verifies the release again and publishes the draft on its own;
# nothing here waits for it, and this machine is not needed any more. Run
# again after an interruption, it looks at what already happened first.
set -euo pipefail

TAG=${1:-}
[[ $TAG =~ ^v[0-9]+\.[0-9]+\.[0-9]+$ ]] || { echo "usage: $0 vX.Y.Z" >&2; exit 2; }
OWNER=nljie1103
REPO=${GITHUB_REPOSITORY:-nljie1103/electerm-web-captcha-plus}
RETRY_DELAY=${RETRY_DELAY:-10}
cd "$(dirname "$0")/.."
export GH_PAGER=cat GIT_TERMINAL_PROMPT=0
die() { echo "release: STOP: $*" >&2; exit 1; }
say() { echo "release: $*"; }
# Never waits without an end.
bounded() { timeout --kill-after=5 60 "$@"; }
# Reads only: the first attempt and two retries.
read_only() {
  local n
  for n in 1 2 3; do
    bounded "$@" && return 0
    [ "$n" = 3 ] || sleep "$RETRY_DELAY"
  done
  return 1
}
remote() { read_only git ls-remote origin "$1" | cut -f1; }
# push <object> <ref>: a failed push may have arrived, so the remote decides.
push() {
  bounded git push -q origin "$1:$2" || true
  [ "$(remote "$2")" = "$(git rev-parse "$1")" ] || die "$2 was not pushed; the reason is above"
}

[ "$(read_only gh api user --jq .login)" = "$OWNER" ] || die "the GitHub CLI is not logged in as $OWNER"
SHA=$(git rev-parse HEAD)
[ -z "$(git status --porcelain)" ] || die 'the working tree is not clean'
read_only git fetch -q origin main || die 'cannot fetch main'
MAIN=$(git rev-parse FETCH_HEAD)

published=$(remote "refs/tags/$TAG") || die 'cannot read the remote tags'
if [ -n "$published" ]; then
  read_only git fetch -q origin "refs/tags/$TAG:refs/tags/$TAG" || die "$TAG on GitHub is another tag"
  [ "$(git rev-parse "$TAG^{commit}")" = "$SHA" ] || die "$TAG is already on GitHub for another commit"
else
  [ "$MAIN" = "$SHA" ] || [ "$(git rev-parse "$SHA~1")" = "$MAIN" ] ||
    die 'the release commit is not exactly one commit on top of main'
  [ "$(read_only gh api "repos/$REPO/commits/$SHA" --jq .commit.verification.verified)" = true ] ||
    die 'GitHub does not report the signature of the release commit as verified'
  git rev-parse -q --verify "refs/tags/$TAG" >/dev/null ||
    bounded git tag -s "$TAG" -m "Electerm Web CAPTCHA Plus $TAG" "$SHA"
  [ "$(git rev-parse "$TAG^{commit}")" = "$SHA" ] || die "the local tag $TAG names another commit"
  if ! bounded python3 tools/check-release.py --tag "$TAG"; then
    git tag -d "$TAG" >/dev/null
    die 'the release checks fail; nothing was pushed'
  fi
  [ "$MAIN" = "$SHA" ] || push "$SHA" refs/heads/main
fi
say "main is at $SHA"

# The draft comes before the tag: the workflow must find it.
release() {
  read_only gh api --paginate "repos/$REPO/releases?per_page=100" \
    --jq ".[] | select(.tag_name == \"$TAG\") | \"\(.draft) \(.author.login)\""
}
state=$(release) || die 'cannot read the releases'
if [ -z "$state" ]; then
  notes=$(mktemp)
  trap 'rm -f "$notes"' EXIT
  git show "$TAG:.github/releases/$TAG.md" | tail -n +2 | sed '/./,$!d' >"$notes"
  title=$(git show "$TAG:.github/releases/$TAG.md" | sed -n '1s/^# //p')
  bounded gh release create "$TAG" -R "$REPO" --draft --target "$SHA" \
    --title "$title" --notes-file "$notes" >/dev/null || true
  state=$(release) || die 'cannot read the releases'
fi
case $state in
  "true $OWNER") say 'the draft Release belongs to the owner' ;;
  "false $OWNER") say "$TAG is already published"; exit 0 ;;
  *) die "unexpected Release for $TAG: ${state:-none}" ;;
esac

[ -n "$published" ] || push "refs/tags/$TAG" "refs/tags/$TAG"
say "$TAG is on GitHub; it triggers the Release workflow"
for n in 1 2 3; do
  url=$(bounded gh run list -R "$REPO" --workflow release.yml --event push --limit 5 \
    --json headBranch,url --jq "[.[] | select(.headBranch == \"$TAG\")][0].url // \"\"" || true)
  [ -z "$url" ] || break
  [ "$n" = 3 ] || sleep "$RETRY_DELAY"
done
say "workflow: ${url:-not listed yet: https://github.com/$REPO/actions/workflows/release.yml}"
say "release (once the workflow published it): https://github.com/$REPO/releases/tag/$TAG"
