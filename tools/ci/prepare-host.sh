#!/usr/bin/env bash
# Prepare an official Electerm Web checkout for extension tests.
#
#   tools/ci/prepare-host.sh <full-commit-sha> <directory> [--build]
#
# Used identically by local test runs and GitHub Actions. Installs the host's
# dependencies without lifecycle scripts and copies its React client sources
# (what the host's own `install` script does); --build also builds dist/ for
# browser tests.
set -euo pipefail

commit=${1:?usage: prepare-host.sh <full-commit-sha> <directory> [--build]}
dir=${2:?usage: prepare-host.sh <full-commit-sha> <directory> [--build]}
build=${3:-}
[[ $commit =~ ^[0-9a-f]{40}$ ]] || { echo 'commit must be a full 40-character SHA' >&2; exit 2; }

if [ ! -d "$dir/.git" ]; then
  git init -q "$dir"
  git -C "$dir" fetch -q --depth 1 https://github.com/electerm/electerm-web.git "$commit"
  git -C "$dir" checkout -q --detach FETCH_HEAD
fi
test "$(git -C "$dir" rev-parse HEAD)" = "$commit" || { echo "$dir is not at $commit" >&2; exit 1; }

cd "$dir"
if [ ! -d node_modules/@electerm/electerm-react ]; then
  # Upstream's package-lock.json is out of sync with package.json and pins some
  # packages to registry.npmmirror.com, so `npm ci` refuses. Install from the
  # public registry instead; native modules are not needed by the tests.
  npm install --ignore-scripts --no-audit --no-fund \
    --replace-registry-host=always --registry=https://registry.npmjs.org/
fi
node build/bin/install.js >/dev/null
if [ "$build" = --build ]; then
  npm run build
fi
echo "Electerm Web host ready: $dir ($commit)"
