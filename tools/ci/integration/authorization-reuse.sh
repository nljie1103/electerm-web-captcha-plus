#!/usr/bin/env bash
# Real systemd + sudo + Nginx: a host authorized by v0.7.0 keeps its grants
# across ordinary updates. An unattended upgrade (as the online updater runs
# it) needs no terminal and leaves the root helper alone; the worker keeps
# offering repair; a terminal upgrade asks once, reuses both permissions and
# brings the helper up to this release. A deployment user with passwordless
# root is told so in the plan; its sudoers rule is left alone.
# Run on Debian 12 (sudo.ws) and Ubuntu 26.04 (sudo-rs).
set -euo pipefail
. /it/lib.sh
domain=ci.example.test
probe=(--resolve "$domain:443:127.0.0.1")
# shellcheck disable=SC2034 # used by the queue helpers in lib.sh
settings=$HOME/electerm-data/captcha-plus
digest() { admin sha256sum "$1" | cut -c1-64; }

step 'Host behind a local Nginx TLS site'
setup_host "https://$domain"
setup_tls_site "$domain"

step 'v0.7.0 installs; one confirmation per grant'
old=$HOME/captcha-plus-v0.7.0
git -C "$EXT_SRC" rev-parse -q --verify 'refs/tags/v0.7.0^{commit}' >/dev/null || fail 'tag v0.7.0 missing from the checkout'
git clone -q --branch v0.7.0 "$EXT_SRC" "$old" 2>/dev/null
log=$(with_tty_legacy y,y bash "$old/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || { echo "$log"; fail 'v0.7.0 install failed'; }
grep -q 'Web proxy repair: authorized' <<<"$log" || { echo "$log"; fail 'v0.7.0 did not authorize repair'; }
helper=$(echo /usr/local/lib/captcha-plus-proxy/*/helper)
installed=$(digest "$helper")$(digest "$(dirname "$helper")/proxy_config.py")
wait_capability
enqueue_repair
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "v0.7.0 repair: $result"; }
pass 'v0.7.0 authorized and repaired'

step 'Unattended upgrade: no terminal, helper untouched, repair still offered'
CAPTCHA_PLUS_NONINTERACTIVE=1 bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service >/tmp/unattended.log 2>&1 </dev/null || { cat /tmp/unattended.log; fail 'unattended upgrade failed'; }
grep -q 'HTTP startup probe passed.' /tmp/unattended.log || fail 'unattended upgrade had no health check'
# Load the worker shipped with the new release, as its own update job would.
admin systemctl restart "$(systemctl list-units --all --plain --no-legend 'captcha-plus-update-*' | awk '{print $1}' | head -1)"
[ "$(digest "$helper")$(digest "$(dirname "$helper")/proxy_config.py")" = "$installed" ] || fail 'unattended upgrade changed the root helper'
wait_capability
[ -z "$(status_field notice)" ] || fail "worker notice: $(status_field notice)"
enqueue_repair
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "repair after upgrade: $result"; }
pass 'repair works after an unattended upgrade without re-authorization'

step 'Terminal upgrade: one confirmation, both permissions reused, helper brought current'
log=$(with_tty y bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || { echo "$log"; fail 'interactive upgrade failed'; }
expect_confirmations 1 "$log" 'terminal upgrade from v0.7.0'
! grep -q 'New permissions' <<<"$log" || { echo "$log"; fail 'existing grants were requested again'; }
grep -q 'passwordless stop/start of electerm-web.service' <<<"$log" || { echo "$log"; fail 'service permission not shown as reused'; }
grep -qE "replaced with this release's files; still only (these|the) fixed operations" <<<"$log" || { echo "$log"; fail 'helper upgrade not in the plan'; }
[ "$(digest "$helper")" = "$(digest "$EXT_SRC/scripts/proxy-root.py")" ] || fail 'helper not brought up to this release'
sudo -K
[ "$(sudo -n "$helper" status)" = '{"protocol": 2, "pending": false}' ] || fail 'helper rule not reused'
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
pass 'both permissions reused; nothing re-entered'

step 'A second terminal upgrade reuses everything as is'
log=$(with_tty y bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service --online-update --web-repair 2>&1) || { echo "$log"; fail 'second upgrade failed'; }
expect_confirmations 1 "$log" 'second terminal upgrade'
grep -q 'Web proxy repair: existing fixed authorization reused and verified' <<<"$log" || { echo "$log"; fail 'repair authorization not reused'; }
pass 'repair reused and verified'

step 'F18: passwordless root for the deployment user is stated, never changed'
! grep -q '注意 / Caution' <<<"$log" || { echo "$log"; fail 'caution shown without broad sudo'; }
rule=/etc/sudoers.d/zz-ci-unrestricted
printf 'deployer ALL=(ALL) NOPASSWD: ALL\n' | admin tee "$rule" >/dev/null
admin chmod 0440 "$rule"
log=$(with_tty y bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || { echo "$log"; fail 'upgrade with broad sudo failed'; }
expect_confirmations 1 "$log" 'upgrade with broad sudo'
grep -q 'the narrow permissions this installer grants add no isolation' <<<"$log" || { echo "$log"; fail 'broad sudo not stated in the plan'; }
[ "$(admin cat "$rule")" = 'deployer ALL=(ALL) NOPASSWD: ALL' ] || fail 'the installer changed the rule'
admin rm "$rule"
pass 'stated in the plan, still one confirmation; the rule left as the administrator set it'
