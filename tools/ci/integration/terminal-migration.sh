#!/usr/bin/env bash
# Real systemd + sudo + Nginx: a host repaired by v0.6.7's terminal repair-ip
# moves to this release. The upgrade's single confirmation migrates the same proxy proof to
# the fixed helper and retires the include terminal repair wrote; .env is
# untouched. The console's repair and terminal repair-ip then run the same
# job through the same helper, and uninstall removes everything.
set -euo pipefail
. /it/lib.sh
domain=ci.example.test
probe=(--resolve "$domain:443:127.0.0.1")
# shellcheck disable=SC2034 # used by the queue helpers in lib.sh
settings=$HOME/electerm-data/captcha-plus
site=/etc/nginx/sites-available/electerm

step 'Host behind a local Nginx TLS site'
setup_host "https://$domain"
setup_tls_site "$domain"
cp "$site" "$HOME/site.original"
cp "$HOST_DIR/.env" "$HOME/env.original"

step 'v0.6.7 installs and repairs from the terminal (no web authorization)'
old=$HOME/captcha-plus-v0.6.7
git -C "$EXT_SRC" rev-parse -q --verify 'refs/tags/v0.6.7^{commit}' >/dev/null || fail 'tag v0.6.7 missing from the checkout'
git clone -q --branch v0.6.7 "$EXT_SRC" "$old" 2>/dev/null
log=$(with_tty_legacy '' bash "$old/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'v0.6.7 install failed'; }
wait_status 401 http://127.0.0.1:5577/captcha-settings/ 60
log=$(with_tty_legacy y bash "$old/install.sh" source repair-ip --domain "$domain" --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'v0.6.7 terminal repair failed'; }
legacy=$(grep -o 'include /etc/captcha-plus-nginx/[a-f0-9]\{16\}\.conf' "$site" | cut -d' ' -f2)
[ -n "$legacy" ] || fail 'terminal repair include not found'
token=$(grep '^PLUS_TRUSTED_PROXY_TOKEN=' "$HOST_DIR/.env")
[ -n "$token" ] || fail 'terminal repair did not set the proxy token'
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
[ ! -e /usr/local/lib/captcha-plus-proxy ] || [ -z "$(ls /usr/local/lib/captcha-plus-proxy)" ] || fail 'terminal repair should not install a helper'
pass "terminal repair active through $legacy"

step 'Upgrade: one confirmation covers both new grants and the migration'
log=$(with_tty y bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service --online-update --web-repair 2>&1) || { echo "$log"; fail 'upgrade failed'; }
grep -q 'earlier terminal repair taken over by the helper' <<<"$log" || { echo "$log"; fail 'migration not in the plan'; }
grep -q 'systemctl stop|start electerm-web.service' <<<"$log" || { echo "$log"; fail 'service permission not in the plan'; }
grep -q 'Web proxy repair: terminal repair migrated' <<<"$log" || { echo "$log"; fail 'migration not completed'; }
expect_confirmations 1 "$log" 'upgrade with migration'
helper=$(echo /usr/local/lib/captcha-plus-proxy/*/helper)
include=/etc/captcha-plus-nginx/$(basename "$(dirname "$helper")").conf
grep -q "include $include; # Electerm Web CAPTCHA Plus" "$site" || fail 'site does not use the helper include'
! grep -q "$legacy" "$site" || fail 'site still uses the terminal include'
admin test -s "$include" || fail 'helper include missing'
! admin test -e "$legacy" || fail 'terminal include not retired'
[ "$(grep '^PLUS_TRUSTED_PROXY_TOKEN=' "$HOST_DIR/.env")" = "$token" ] || fail 'proxy token changed'
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
[ "$(sudo -n "$helper" status)" = '{"protocol": 2, "pending": false}' ] || fail 'helper status unexpected'
pass 'same proof, now managed by the helper'

step 'The console repair recognizes the migrated repair'
wait_capability
before=$(sha256sum < "$site")
enqueue_repair
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "repair job: $result"; }
[ "$(sha256sum < "$site")" = "$before" ] || fail 'verified repair changed the site'
pass 'console repair verified it without changes'

step 'Terminal repair-ip runs the same job: one confirmation, no new grant'
log=$(with_tty y bash "$EXT_SRC/install.sh" source repair-ip --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'terminal repair failed'; }
grep -q "$domain: .*Verified over HTTPS" <<<"$log" || { echo "$log"; fail 'terminal repair did not complete'; }
expect_confirmations 1 "$log" 'terminal repair-ip'
! grep -q 'New permissions' <<<"$log" || { echo "$log"; fail 'terminal repair asked for a new grant'; }
[ "$(sha256sum < "$site")" = "$before" ] || fail 'terminal repair changed the site'
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
pass 'terminal and console repair share one implementation'

step 'Uninstall removes the migrated repair completely (one confirmation)'
log=$(with_tty UNINSTALL bash "$EXT_SRC/install.sh" source uninstall --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'uninstall failed'; }
cmp -s "$site" "$HOME/site.original" || { diff "$HOME/site.original" "$site" || true; fail 'site not restored'; }
! grep -q '^PLUS_' "$HOST_DIR/.env" || fail '.env still trusts the proxy'
left=$(admin find /etc/sudoers.d -name '*captcha-plus*')
[ -z "$left" ] || fail "sudo rules left: $left"
[ ! -e "$(dirname "$helper")" ] || fail 'helper directory left'
pass 'site and .env back to their state before any repair'
