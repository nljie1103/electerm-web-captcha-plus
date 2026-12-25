#!/usr/bin/env bash
# Real systemd + sudo + Nginx: a host whose web repair was authorized by
# v0.6.7 (protocol 1 helper) moves to this release.
#   - An unattended upgrade, as the online updater runs it, never touches the
#     root helper; the worker tells the console to re-authorize.
#   - The terminal upgrade asks exactly once, replaces the helper files and
#     the sudo rule, and repair works afterwards.
#   - A helper that matches no release is never replaced automatically.
set -euo pipefail
. /it/lib.sh
domain=ci.example.test
probe=(--resolve "$domain:443:127.0.0.1")
# shellcheck disable=SC2034 # used by the queue helpers in lib.sh
settings=$HOME/electerm-data/captcha-plus
v1_helper=a501961b9a4494b34c2ade13766aa623c5a554028716c8cac76c0d1247119950
v1_config=bf7a1eb30bc8fa40b1332ed9c1864538a2da66c50601c5ac32c4e68c90cc594e
digest() { sha256sum "$1" | cut -c1-64; }

step 'Host behind a local Nginx TLS site'
setup_host "https://$domain"
setup_tls_site "$domain"

step 'v0.6.7 installs and authorizes web repair (protocol 1 helper)'
old=$HOME/captcha-plus-v0.6.7
git -C "$EXT_SRC" rev-parse -q --verify 'refs/tags/v0.6.7^{commit}' >/dev/null || fail 'tag v0.6.7 missing from the checkout'
git clone -q --branch v0.6.7 "$EXT_SRC" "$old" 2>/dev/null
log=$(with_tty_legacy y,y bash "$old/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || { echo "$log"; fail 'v0.6.7 install failed'; }
grep -q 'Web proxy repair: authorized' <<<"$log" || { echo "$log"; fail 'v0.6.7 did not authorize repair'; }
helper=$(echo /usr/local/lib/captcha-plus-proxy/*/helper)
dir=$(dirname "$helper")
[ "$(digest "$helper")" = $v1_helper ] && [ "$(digest "$dir/proxy_config.py")" = $v1_config ] || fail 'not the released protocol 1 helper'
policy=/etc/sudoers.d/zz-captcha-plus-proxy-$(basename "$dir")
v1_rule=$(admin cat "$policy")
pass 'protocol 1 helper and rule installed'

step 'Unattended upgrade leaves the root helper alone; console told to re-authorize'
CAPTCHA_PLUS_NONINTERACTIVE=1 bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service >/tmp/unattended.log 2>&1 || { cat /tmp/unattended.log; fail 'unattended upgrade failed'; }
# Load the worker shipped with the new release, as its own update job would.
admin systemctl restart "$(systemctl list-units --all --plain --no-legend 'captcha-plus-update-*' | awk '{print $1}' | head -1)"
[ "$(digest "$helper")" = $v1_helper ] && [ "$(digest "$dir/proxy_config.py")" = $v1_config ] || fail 'unattended upgrade changed the root helper'
[ "$(admin cat "$policy")" = "$v1_rule" ] || fail 'unattended upgrade changed the sudo rule'
notice=
for _ in $(seq 30); do
  notice=$(status_field notice)
  [ "$notice" = helper-upgrade-required ] && break
  sleep 2
done
[ "$notice" = helper-upgrade-required ] || fail "worker notice: '$notice'"
[ -z "$(status_field repairDomain)" ] || fail 'protocol 1 helper still offered for repair'
pass 'helper and rule unchanged; console asks for re-authorization'

step 'Terminal upgrade asks once and replaces helper and rule'
log=$(with_tty y bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || { echo "$log"; fail 'terminal upgrade failed'; }
grep -q 'Web proxy repair: helper upgraded' <<<"$log" || { echo "$log"; fail 'helper not upgraded'; }
grep -qE "replaced with this release's files; still only (these|the) fixed operations" <<<"$log" || { echo "$log"; fail 'helper upgrade not in the plan'; }
expect_confirmations 1 "$log" 'terminal upgrade from v0.6.7'
[ "$(digest "$helper")" = "$(digest "$EXT_SRC/scripts/proxy-root.py")" ] || fail 'helper not replaced'
[ "$(digest "$dir/proxy_config.py")" = "$(digest "$EXT_SRC/scripts/proxy_config.py")" ] || fail 'helper module not replaced'
sudo -K
[ "$(sudo -n "$helper" status)" = '{"protocol": 2, "pending": false}' ] || fail 'status not granted after upgrade'
pass 'protocol 2 helper and rule installed with one confirmation'

step 'Repair works after the upgrade'
wait_capability
enqueue_repair
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "repair job: $result"; }
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
pass 'repair succeeded through the upgraded helper'

step 'A helper matching no release is never replaced'
printf '\n# local change\n' | admin tee -a "$helper" >/dev/null
edited=$(digest "$helper")
log=$(with_tty '' bash "$EXT_SRC/install.sh" source authorize-repair --host "$HOST_DIR" --systemd electerm-web.service --domain "$domain" 2>&1) && { echo "$log"; fail 'edited helper accepted'; }
grep -q 'matches no release' <<<"$log" || { echo "$log"; fail 'expected administrator review message'; }
expect_confirmations 0 "$log" 'refused before any plan was offered'
[ "$(digest "$helper")" = "$edited" ] || fail 'edited helper was replaced'
pass 'edited helper left for administrator review'
