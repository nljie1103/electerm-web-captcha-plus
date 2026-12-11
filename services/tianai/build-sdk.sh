#!/bin/sh
set -eu
logo="$(CDPATH='' cd -- "$(dirname -- "$0")" && pwd)/branding/logo.png"
dest=${1:?请指定空的 SDK 输出目录}
case "$dest" in /*) ;; *) echo '需要绝对路径' >&2; exit 1;; esac
mkdir -p "$dest"
[ -z "$(ls -A "$dest")" ] || { echo '输出目录必须为空' >&2; exit 1; }
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT HUP INT TERM
git clone --no-checkout https://github.com/dromara/tianai-captcha.git "$tmp/source"
git -C "$tmp/source" checkout --detach 8b3dcafda7e8333b5692ec720799c534d40226eb
cd "$tmp/source/tianai-captcha-web-sdk"
npm ci --no-audit --no-fund
npm run buildprod
cp -R dist/tac "$dest/tac"
cp LICENSE "$dest/LICENSE"
cp "$logo" "$dest/tac/images/logo.png"
