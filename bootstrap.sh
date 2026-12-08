#!/usr/bin/env bash
# Download an exact release into a private temporary directory.
set -euo pipefail
main() {
  local version=v0.5.7
  local repo=https://github.com/nljie1103/electerm-web-captcha-plus.git
  local tool
  for tool in git python3 tar; do
    command -v "$tool" >/dev/null || { echo "Missing dependency: $tool" >&2; exit 1; }
  done
  work="$(mktemp -d)"
  trap 'rm -rf -- "$work"' EXIT
  git clone --quiet --depth 1 --branch "$version" "$repo" "$work/repo"
  # Keep the caller's working directory for host/Compose discovery.
  bash "$work/repo/install.sh" "$@"
}
main "$@"
