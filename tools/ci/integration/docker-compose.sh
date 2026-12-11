#!/usr/bin/env bash
# Real Docker Compose deployment of the official image: install, upgrades
# with retention, uninstall. The uniquely named project is removed at exit.
set -euo pipefail
repo=${1:?usage: docker-compose.sh <repository>}
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
. "$here/lib.sh"
work=$(mktemp -d)
project="captcha-plus-it-$$"
compose="$work/docker-compose.yml"
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
cleanup() {
  docker compose -p "$project" down --volumes --remove-orphans >/dev/null 2>&1 || true
  rm -rf "$work" 2>/dev/null || sudo rm -rf "$work" 2>/dev/null || true
}
trap cleanup EXIT

step "Official image ${ELECTERM_WEB_TAG:=6.3.6} under Compose"
{ echo "name: $project"; cat "$repo/examples/docker-compose.yml"; } > "$compose"
umask 077
printf 'SERVER_PASS=%s\nELECTERM_WEB_PORT=%s\nELECTERM_WEB_TAG=%s\n' \
  "$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')" "$port" "$ELECTERM_WEB_TAG" > "$work/.env"
umask 022
docker compose -f "$compose" up -d --quiet-pull >/dev/null
wait_status 200 "http://127.0.0.1:$port/" 180

step 'Install into the running container'
bash "$repo/install.sh" docker install --compose-file "$compose" >"$work/install.log" 2>&1 || { cat "$work/install.log"; fail 'install failed'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120

step 'Upgrades keep two known-good backups'
for round in 1 2 3; do
  bash "$repo/install.sh" docker upgrade --compose-file "$compose" >"$work/upgrade-$round.log" 2>&1 || { cat "$work/upgrade-$round.log"; fail "upgrade $round failed"; }
done
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
# Installer state lives beside the Compose file, named after the service.
backups=$(find "$work/.captcha-plus-electerm-web" -maxdepth 1 -name 'extension-backup-*' | wc -l)
[ "$backups" = 2 ] || fail "expected 2 retained backups, found $backups"
pass 'three upgrades, two backups kept'

step 'Uninstall restores the official service'
bash "$repo/install.sh" docker uninstall --compose-file "$compose" >"$work/uninstall.log" 2>&1 || { cat "$work/uninstall.log"; fail 'uninstall failed'; }
wait_status 200 "http://127.0.0.1:$port/" 180
expect_status 404 "http://127.0.0.1:$port/captcha-settings/"
pass 'extension removed; official service running'
