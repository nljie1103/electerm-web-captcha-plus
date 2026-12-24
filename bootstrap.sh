#!/usr/bin/env bash
# Download an exact release into a private temporary directory, verify its
# signature and start its installer. Nothing from the download runs before
# the release tag is shown to be signed with the key below. This script is
# the trust anchor of a first installation: check it, or compare the key's
# fingerprint with the one the owner publishes (docs/install.md, "Release
# signatures"). Later updates trust the key inside the installed release.
set -euo pipefail
main() {
  local version=v0.14.1
  local repo=https://github.com/nljie1103/electerm-web-captcha-plus.git
  # SHA256:6jRcxpZygFvxY/Raeorho+A5wPsfxfF27AIWMqtmJ0o
  local key=AAAAC3NzaC1lZDI1NTE5AAAAIKaMTru/13DQskVAnExoZ6Uw7By3E/iB/4H89y1O6Jk4
  # SHA-256 of scripts/manager/signature.py, which checks the signature.
  local verifier=868f9d8ba46022f9349fb208863091227bd2ea702e94e07f929b39f5941c01e0
  local tool commit
  for tool in git python3 tar; do
    command -v "$tool" >/dev/null || { echo "Missing dependency: $tool" >&2; exit 1; }
  done
  work="$(mktemp -d)"
  trap 'rm -rf -- "$work"' EXIT
  git init --quiet "$work/repo"
  git -C "$work/repo" fetch --quiet --depth 1 "$repo" "refs/tags/$version:refs/tags/$version"
  git -C "$work/repo" cat-file blob "refs/tags/$version:scripts/manager/signature.py" >"$work/signature.py"
  python3 -I -c 'import hashlib, sys; sys.exit(hashlib.sha256(open(sys.argv[1], "rb").read()).hexdigest() != sys.argv[2])' \
    "$work/signature.py" "$verifier" || { echo "The downloaded $version is not the release this script installs; nothing was run." >&2; exit 1; }
  commit="$(python3 -I "$work/signature.py" "$work/repo" "$version" "$key")" ||
    { echo "The signature of $version could not be verified; nothing was run." >&2; exit 1; }
  git -C "$work/repo" -c advice.detachedHead=false checkout --quiet --detach "$commit"
  # Keep the caller's working directory for host/Compose discovery.
  bash "$work/repo/install.sh" "$@"
}
main "$@"
