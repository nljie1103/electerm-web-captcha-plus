#!/usr/bin/env bash
# Real Docker Compose deployment of the official image, administered without
# root: install (registered in the Compose file itself), recreation from the
# Compose file alone keeps CAPTCHA Plus, upgrades with retention, uninstall
# gives back the Compose file as it was, and an upgrade from v0.13.0; each
# with one confirmation on a pseudo-terminal (one upgrade accepts its plan
# with --yes and no terminal).
# The uniquely named project is removed at exit.
set -euo pipefail
repo=${1:?usage: docker-compose.sh <repository>}
here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
. "$here/lib.sh"
export ANSWER_PY=$here/answer.py
work=$(mktemp -d)
# A private HOME: the management command and the installer's state go there,
# never into the account running the tests (Docker's client config stays).
export DOCKER_CONFIG=${DOCKER_CONFIG:-$HOME/.docker}
export HOME=$work/home
mkdir -p "$HOME"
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
cp "$compose" "$work/compose.before"

step 'Install into the running container'
status=0
log=$(setsid -w bash "$repo/install.sh" docker install --compose-file "$compose" 2>&1 </dev/null) || status=$?
[ "$status" = 1 ] && grep -q 'No terminal to confirm on; nothing was changed' <<<"$log" || { echo "$log"; fail 'install without a terminal did not stop'; }
[ ! -e "$work/.captcha-plus-electerm-web" ] || fail 'install without a terminal created files'
pass 'no terminal: nothing changed'
with_tty y bash "$repo/install.sh" docker install --compose-file "$compose" >"$work/install.log" 2>&1 || { cat "$work/install.log"; fail 'install failed'; }
expect_confirmations 1 "$(cat "$work/install.log")" 'docker install'
clean_transcript "$(cat "$work/install.log")" 'docker install'
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
grep -q '# BEGIN Electerm Web CAPTCHA Plus' "$compose" || fail 'not registered in the Compose file'
! grep -q 'online-update' "$compose" || fail 'request folder mounted without root'
cli=$HOME/.local/bin/electerm-captcha
[ -x "$cli" ] && grep -q 'Open the management menu at any time: electerm-captcha' "$work/install.log" || { cat "$work/install.log"; fail 'management command not installed'; }
before=$(sha256sum "$compose"; docker compose -f "$compose" ps -q)
out=$("$cli" --lang en status </dev/null 2>&1) || { echo "$out"; fail 'status failed'; }
grep -q "Docker Compose $compose" <<<"$out" || { echo "$out"; fail 'status output'; }
grep -q "Docker Compose $compose · electerm-web: v" <<<"$("$cli" --lang en version </dev/null)" || fail 'version'
[ "$before" = "$(sha256sum "$compose"; docker compose -f "$compose" ps -q)" ] || fail 'a read-only command changed the deployment'
pass 'management command for the administrator: status and version read-only'

step 'Persistence: recreating from the Compose file alone keeps CAPTCHA Plus'
docker compose -f "$compose" up -d --force-recreate --wait >/dev/null 2>&1
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
pass 'docker compose up --force-recreate: CAPTCHA Plus loaded'

step 'Security console: an Electerm session, then the password once; settings outlive the container'
password=$(sed -n 's/^SERVER_PASS=//p' "$work/.env")
# A setting that v0.13.0, installed on this volume further below, knows too.
console_session "http://127.0.0.1:$port" "$password" '{"RL_IP_LOGIN_PER_MINUTE":"11"}'
docker compose -f "$compose" up -d --force-recreate --wait >/dev/null 2>&1
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
console_session "http://127.0.0.1:$port" "$password"
[ "$(console_setting RL_IP_LOGIN_PER_MINUTE)" = 11 ] || fail 'the setting was lost'
pass 'the same rules and the saved setting in the new container'

step 'Upgrades keep two known-good backups'
for round in 1 2; do
  with_tty y bash "$repo/install.sh" docker upgrade --compose-file "$compose" >"$work/upgrade-$round.log" 2>&1 || { cat "$work/upgrade-$round.log"; fail "upgrade $round failed"; }
  expect_confirmations 1 "$(cat "$work/upgrade-$round.log")" "docker upgrade $round"
done
setsid -w bash "$repo/install.sh" docker upgrade --compose-file "$compose" --yes >"$work/upgrade-3.log" 2>&1 </dev/null || { cat "$work/upgrade-3.log"; fail 'upgrade 3 (--yes) failed'; }
grep -q 'Accepted with --yes' "$work/upgrade-3.log" || { cat "$work/upgrade-3.log"; fail 'plan not shown for --yes'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
# Installer state lives beside the Compose file, named after the service.
backups=$(find "$work/.captcha-plus-electerm-web" -maxdepth 1 -name 'extension-backup-*' | wc -l)
[ "$backups" = 2 ] || fail "expected 2 retained backups, found $backups"
console_session "http://127.0.0.1:$port" "$password"
[ "$(console_setting RL_IP_LOGIN_PER_MINUTE)" = 11 ] || fail 'the setting was lost in an upgrade'
pass 'three upgrades, two backups and the settings kept'

step 'Uninstall restores the official service'
with_tty UNINSTALL bash "$repo/install.sh" docker uninstall --compose-file "$compose" >"$work/uninstall.log" 2>&1 || { cat "$work/uninstall.log"; fail 'uninstall failed'; }
expect_confirmations 1 "$(cat "$work/uninstall.log")" 'docker uninstall'
wait_status 200 "http://127.0.0.1:$port/" 180
expect_status 404 "http://127.0.0.1:$port/captcha-settings/"
cmp -s "$compose" "$work/compose.before" || { diff "$compose" "$work/compose.before"; fail 'the Compose file was not given back as it was'; }
[ ! -e "$HOME/.local/bin/electerm-captcha" ] || fail 'management command left behind after uninstall'
pass 'extension removed; Compose file as before; official service running; command removed'

step 'A volumes list written inline; a layout that cannot be extended is refused before the question'
python3 - "$compose" <<'PY'
import re, sys
text = open(sys.argv[1]).read()
new = re.sub(r'(?m)^    volumes:\n((?:      - .*\n)+)', lambda m: '    volumes: [' + ', '.join(line.strip()[2:] for line in m.group(1).splitlines()) + ']  # inline\n', text, count=1)
assert new != text
open(sys.argv[1], 'w').write(new)
PY
docker compose -f "$compose" up -d --wait >/dev/null 2>&1
cp "$compose" "$work/inline.before"
with_tty y bash "$repo/install.sh" docker install --compose-file "$compose" >"$work/inline.log" 2>&1 || { cat "$work/inline.log"; fail 'install with an inline volumes list failed'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
docker compose -f "$compose" up -d --force-recreate --wait >/dev/null 2>&1
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
with_tty UNINSTALL bash "$repo/install.sh" docker uninstall --compose-file "$compose" >"$work/inline.log" 2>&1 || { cat "$work/inline.log"; fail 'uninstall failed'; }
cmp -s "$compose" "$work/inline.before" || { diff "$compose" "$work/inline.before"; fail 'the inline list was not given back as it was'; }
{ printf 'x-common: &common\n  restart: unless-stopped\n'; sed '0,/^    image:/s//    <<: *common\n    image:/' "$work/inline.before"; } >"$compose"
cp "$compose" "$work/merge.before"
status=0
log=$(CAPTCHA_PLUS_LANG=zh with_tty '' bash "$repo/install.sh" docker install --compose-file "$compose" 2>&1) || status=$?
expect_confirmations 0 "$log" 'a layout that cannot be extended'
[ "$status" = 1 ] && [ "$(grep -c '服务使用了 YAML 合并键' <<<"$log")" = 1 ] && grep -q '失败阶段：条件检查' <<<"$log" || { echo "$log"; fail 'the layout was not explained once, in Chinese, at the first stage'; }
cmp -s "$compose" "$work/merge.before" || fail 'a refused file was changed'
cp "$work/compose.before" "$compose"
docker compose -f "$compose" up -d --wait >/dev/null 2>&1
pass 'inline list extended, kept by a recreation and given back; unsupported layout refused unchanged, without a question'

step 'Upgrade from v0.13.0 (the last release without signature verification)'
previous=$work/captcha-plus-v0.13.0
git -C "$repo" rev-parse -q --verify 'refs/tags/v0.13.0^{commit}' >/dev/null || fail 'tag v0.13.0 missing from the checkout'
git clone -q --branch v0.13.0 "$repo" "$previous" 2>/dev/null
with_tty y bash "$previous/install.sh" docker install --compose-file "$compose" >"$work/v0130.log" 2>&1 || { cat "$work/v0130.log"; fail 'v0.13.0 install failed'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
expect_status 404 "http://127.0.0.1:$port/api/login/client/form.js"
settings_id() { docker compose -f "$compose" exec -T electerm-web sh -c 'sha256sum /home/electerm/data/captcha-plus/settings.key'; }
key_before=$(settings_id)
with_tty y bash "$repo/install.sh" docker upgrade --compose-file "$compose" >"$work/from-v0130.log" 2>&1 || { cat "$work/from-v0130.log"; fail 'upgrade from v0.13.0 failed'; }
expect_confirmations 1 "$(cat "$work/from-v0130.log")" 'docker upgrade from v0.13.0'
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
[ "$key_before" = "$(settings_id)" ] || fail 'the upgrade changed the settings key'
file=$(curl -fsS --noproxy '*' "http://127.0.0.1:$port/api/login/form" | grep -oE 'client/form-[A-Z0-9]{8}\.js') || fail 'the login form names no built file'
headers=$(curl -fsS --noproxy '*' -D - -o /dev/null -H 'Accept-Encoding: gzip' "http://127.0.0.1:$port/api/login/$file") || fail "$file is not served"
grep -qi '^cache-control: public, max-age=31536000, immutable' <<<"$headers" && grep -qi '^content-encoding: gzip' <<<"$headers" || { echo "$headers"; fail 'login files not cacheable or not compressed'; }
pass "settings kept; the official image serves $file, cacheable and compressed"
