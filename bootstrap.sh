#!/usr/bin/env bash
# Download an exact release into a private temporary directory, verify its
# signature and start its installer. Nothing from the download runs before
# the release tag is shown to be signed with the key below. This script is
# the trust anchor of a first installation: check it, or compare the key's
# fingerprint with the one the owner publishes (docs/install.md, "Release
# signatures"). Later updates trust the key inside the installed release.
set -euo pipefail
main() {
  local version=v0.16.3
  local repo=https://github.com/nljie1103/electerm-web-captcha-plus.git
  # SHA256:6jRcxpZygFvxY/Raeorho+A5wPsfxfF27AIWMqtmJ0o
  local key=AAAAC3NzaC1lZDI1NTE5AAAAIKaMTru/13DQskVAnExoZ6Uw7By3E/iB/4H89y1O6Jk4
  # SHA-256 of scripts/manager/signature.py, which checks the signature.
  local verifier=868f9d8ba46022f9349fb208863091227bd2ea702e94e07f929b39f5941c01e0
  local tool commit try
  for tool in git python3 tar; do
    command -v "$tool" >/dev/null || { echo "Missing dependency: $tool" >&2; exit 1; }
  done
  work="$(mktemp -d)"
  trap 'rm -rf -- "$work"' EXIT
  git init --quiet "$work/repo"
  # An attempt ends when almost nothing arrives for half a minute; what is
  # downloaded is checked below, however often it was tried.
  for try in 1 2 3; do
    ! GIT_TERMINAL_PROMPT=0 GIT_HTTP_LOW_SPEED_LIMIT=1000 GIT_HTTP_LOW_SPEED_TIME=30 \
      git -C "$work/repo" fetch --quiet --depth 1 "$repo" "refs/tags/$version:refs/tags/$version" || break
    if [ "$try" = 3 ]; then
      echo "无法从 GitHub 下载 $version，未执行任何操作；请检查本服务器到 github.com 的网络、DNS 与代理后重试。 / Could not download $version from GitHub; nothing was run. Check the network, DNS and proxy of this server, then try again." >&2
      exit 1
    fi
    sleep $((try * 3))
  done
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
