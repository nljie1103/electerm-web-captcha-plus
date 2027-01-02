#!/usr/bin/env bash
# Real systemd + sudo + Nginx (LAYOUT=system: Debian/Ubuntu /etc/nginx;
# LAYOUT=panel: the BT/aaPanel layout, its Nginx run by an init script whose
# unit has no main PID and the site's location in a reverse-proxy file): the
# installer infers the HTTPS site and asks one confirmation for the whole
# plan; repairs submitted like the console are run by
# the host worker through the root helper, with the deployment user limited
# to its passwordless grants. Also covers the helper's lifecycle:
#   f2  an include a non-root user can write is refused before Nginx parses it
#   f4  a repair interrupted between apply and commit is rolled back on restart
#   reload  Nginx does not reload, neither for the change nor for undoing it:
#       that is not called a rollback, and the next run completes it
#   permissions  online update and console repair are independent: every
#       combination, each withdrawn alone, without touching the repaired
#       site; terminal repair needs no console permission; Detect and Verify
#       changes nothing
#   f3  uninstall (one confirmation) removes every grant and restores the site;
#       reinstall asks once again
#   outside  (panel) Nginx restarted by the panel's init script outside
#            nginx.service: the helper identifies that master and revoke,
#            authorization and repair keep working; a copied binary or a
#            master in another mount namespace is refused
# STEPS selects steps (default: all, in order). Setup and install always run.
set -euo pipefail
. /it/lib.sh
domain=ci.example.test
probe=(--resolve "$domain:443:127.0.0.1")
settings=$HOME/electerm-data/captcha-plus
site=$(site_path "$domain")
untrusted=$(untrusted_include_path)
default_steps='boundary f2 f4 reload repair permissions f3'
[ "${LAYOUT:-system}" = panel ] && default_steps="$default_steps outside"
STEPS=${STEPS:-$default_steps}

helper_path() { echo /usr/local/lib/captcha-plus-proxy/*/helper; }
panel_master_pid() { pgrep -f '^nginx: master process /www/server/nginx/sbin/nginx( |$)' | head -1; }
start_time() { awk '{print $22}' "/proc/$1/stat"; }
# stop_master: stop whatever Nginx master the PID file names (test cleanup).
# helper_run <operation>: the fixed helper, as the test user's sudo runs it.
# No retries: an operation that meets another (the update worker's periodic
# check) waits for it inside the helper, so helper-busy here is a failure.
helper_run() {
  sudo -n "$helper" "$1"
}

stop_master() {
  local pid
  pid=$(admin cat /www/server/nginx/logs/nginx.pid)
  admin kill -QUIT "$pid"
  for _ in $(seq 50); do [ -d "/proc/$pid" ] || return 0; sleep 0.2; done
  fail "Nginx master $pid did not stop"
}

install_authorized() {
  local log
  log=$(with_tty y bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update --web-repair 2>&1) || { echo "$log"; fail 'install failed'; }
  grep -q "$domain (PUBLIC_ORIGIN) → 127.0.0.1:5577" <<<"$log" || { echo "$log"; fail 'domain not inferred from PUBLIC_ORIGIN'; }
  if [ "${LAYOUT:-system}" = panel ]; then
    grep -qF "$site (panel)" <<<"$log" || { echo "$log"; fail "plan does not name the reverse-proxy file $site"; }
  fi
  grep -q 'systemctl stop|start electerm-web.service' <<<"$log" || { echo "$log"; fail 'plan does not show the service permission'; }
  grep -q 'Web proxy repair: authorized' <<<"$log" || { echo "$log"; fail 'repair not authorized'; }
  expect_confirmations 1 "$log" 'install with online update and web repair'
  clean_transcript "$log" 'install with online update and web repair'
  pass 'one plan, one confirmation; no typed domain'
  helper=$(helper_path)
  [ -x "$helper" ] || fail 'root helper not installed'
}

step 'Host service behind a local Nginx TLS site'
setup_host "https://$domain"
setup_tls_site "$domain"
cp "$site" "$HOME/site.original"
cp "$HOST_DIR/.env" "$HOME/env.original"

if [ "${LAYOUT:-system}" = panel ]; then
  step 'Panel Nginx as on BT hosts: init-script unit without a main PID'
  [ "$(systemctl show -p MainPID --value nginx.service)" = 0 ] || fail 'nginx.service unexpectedly has a main PID'
  systemctl is-active --quiet nginx.service || fail 'nginx.service not active'
  pgrep -f '^nginx: master process' >/dev/null || fail 'no Nginx master running'
  pass 'nginx.service active with MainPID=0'
fi

step 'Cancelled or unconfirmable install changes nothing'
snapshot() { { admin find /etc/sudoers.d /etc/systemd/system /usr/local/lib -maxdepth 2 2>/dev/null | sort; ls -a "$HOME"; sha256sum "$site" "$HOST_DIR/.env"; } | sha256sum; }
before=$(snapshot)
status=0
log=$(with_tty n bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update --web-repair 2>&1) || status=$?
[ "$status" = 1 ] || { echo "$log"; fail "cancel exit status $status, expected 1"; }
grep -q 'Cancelled; nothing was changed' <<<"$log" || { echo "$log"; fail 'cancel not reported'; }
expect_confirmations 1 "$log" 'cancelled install'
status=0
log=$(setsid -w bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update --web-repair 2>&1 </dev/null) || status=$?
[ "$status" = 1 ] || { echo "$log"; fail "no-terminal exit status $status, expected 1"; }
grep -q 'No terminal to confirm on; nothing was changed' <<<"$log" || { echo "$log"; fail 'missing terminal not reported'; }
[ "$(snapshot)" = "$before" ] || fail 'a cancelled run changed the host'
[ ! -e "$EXT_DIR" ] || fail 'extension directory created by a cancelled run'
pass 'nothing created, granted or edited'

step 'Install: domain inferred, one confirmation for the whole plan'
install_authorized

for current in $STEPS; do
case $current in
boundary)
step 'Privilege boundary: fixed helper operations, nothing else'
sudo -K
helper_run check >/dev/null || fail 'helper check not granted'
[ "$(sudo -n "$helper" status)" = '{"protocol": 2, "pending": false}' ] || fail 'helper status not granted or unexpected'
# Regression (helper-busy race): operations that meet wait for each other.
pids=()
for i in 1 2 3 4; do helper_run check >"/tmp/concurrent-$i.log" 2>&1 & pids+=("$!"); done
for i in 1 2 3 4; do wait "${pids[$((i - 1))]}" || { cat "/tmp/concurrent-$i.log"; fail "concurrent check $i failed"; }; done
pass 'four concurrent helper checks all succeed (no helper-busy)'
for denied in "$helper revoke" "$helper apply extra" "/usr/bin/nginx -t" "/usr/bin/systemctl reload nginx.service" "true"; do
  # shellcheck disable=SC2086
  if sudo -n $denied >/dev/null 2>&1; then fail "unexpectedly allowed: $denied"; fi
done
if "$helper" check >/dev/null 2>&1; then fail 'helper ran without root'; fi
expect_status 404 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
pass 'only fixed helper operations and the service grant are passwordless'
;;

f2)
step 'F2: an include a non-root user can write is refused before Nginx parses it'
# Parsing this file as root creates the marker: Nginx opens every
# error_log while testing a configuration.
marker=/var/tmp/captcha-plus-f2-parsed-as-root.log
printf 'error_log %s;\n' "$marker" | admin tee "$untrusted" >/dev/null
admin nginx -t -q 2>/dev/null
admin test -e "$marker" || fail 'control: Nginx did not open the marker while testing'
admin rm -f "$marker"
admin chown deployer "$untrusted"
sudo -K
out=$(sudo -n "$helper" apply 2>&1) && fail 'apply accepted an include owned by the deployment user'
[ ! -e "$marker" ] || { echo "$out"; fail 'Nginx parsed the untrusted include as root'; }
grep -qx 'Proxy helper failed: nginx-tree-untrusted' <<<"$out" || { echo "$out"; fail 'expected nginx-tree-untrusted'; }
out=$(helper_run check 2>&1) && fail 'check accepted an untrusted include'
[ ! -e "$marker" ] || fail 'check parsed the untrusted include as root'
grep -qx 'Proxy helper failed: nginx-tree-untrusted' <<<"$out" || { echo "$out"; fail 'check: expected nginx-tree-untrusted'; }
admin chown root "$untrusted"
admin chmod 0666 "$untrusted"
sudo -K
out=$(sudo -n "$helper" apply 2>&1) && fail 'apply accepted a world-writable include'
[ ! -e "$marker" ] || fail 'Nginx parsed a world-writable include as root'
admin rm "$untrusted"
cmp -s "$site" "$HOME/site.original" || fail 'site changed by a refused apply'
pass 'refused before nginx -T ran; site untouched'
;;

f4)
step 'F4: a repair interrupted between apply and commit is rolled back on restart'
wait_capability
helper_dir=$(dirname "$helper")
unit=$(systemctl list-units --all --plain --no-legend 'captcha-plus-update-*' | awk '{print $1}' | head -1)
enqueue_repair
for _ in $(seq 600); do [ -e "$helper_dir/pending.json" ] && break; sleep 0.05; done
[ -e "$helper_dir/pending.json" ] || fail 'repair never reached apply'
# The worker runs as the deployment user; SIGKILL is a crash it cannot handle.
kill -KILL "$(systemctl show -p MainPID --value "$unit")"
pass 'worker killed while the repair was pending'
result=$(wait_repair)
[ "$result" = 'failed interrupted' ] || { worker_journal; fail "after restart: $result"; }
cmp -s "$site" "$HOME/site.original" || { diff "$HOME/site.original" "$site" || true; fail 'site not restored'; }
cmp -s "$HOST_DIR/.env" "$HOME/env.original" || fail '.env not restored'
[ ! -e "$helper_dir/pending.json" ] || fail 'helper still pending'
[ "$(status_field notice)" = repair-recovered ] || fail 'recovery not reported to the console'
sudo -K
[ "$(sudo -n "$helper" status)" = '{"protocol": 2, "pending": false}' ] || fail 'helper status unexpected'
[ ! -e "$settings/proxy-repair-journal.json" ] || fail 'repair journal left behind'
wait_status 200 http://127.0.0.1:5577/ 60
pass 'site, .env and service restored; console told'
;;

reload)
step 'A reload that fails, also for the undo: not called a rollback, and completed by the next run'
wait_capability
helper_dir=$(dirname "$helper")
unit=$(systemctl list-units --all --plain --no-legend 'captcha-plus-update-*' | awk '{print $1}' | head -1)
# The last repair as the terminal shows it.
last_repair() {
  python3 - "$EXT_DIR/scripts" "$settings" <<'PY'
import io
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
import tui
from manager import status
from proxy_repair import verification

found = verification.last_repair(verification.load(Path(sys.argv[2])))
print(status.last_repair_text(tui.UI(io.StringIO(), 'zh', False), {'last_repair': found}))
PY
}
# A stopped master takes no reload: no new worker appears.
master=$(pgrep -fo '^nginx: master process')
admin kill -STOP "$master"
enqueue_repair
result=$(wait_repair)
admin kill -CONT "$master"
[ "$result" = 'failed rollback-incomplete' ] || { worker_journal; fail "repair without a reload: $result"; }
[ "$(sudo -n "$helper" status)" = '{"protocol": 2, "pending": true}' ] || fail 'control: the helper has nothing to undo'
[ -e "$settings/proxy-repair-journal.json" ] || fail 'the next run is not told'
said=$(last_repair)
grep -q '未完全撤销.*nginx-unavailable' <<<"$said" || fail "the terminal says: $said"
! grep -q '已回滚' <<<"$said" || fail "the terminal says: $said"
grep -q 'First failure: nginx-unavailable' <<<"$(worker_journal)" || { worker_journal; fail 'the log does not say why it failed first'; }
pass "$said"
admin systemctl restart "$unit"
for _ in $(seq 60); do [ "$(status_field notice)" != repair-recovered ] || break; sleep 1; done
[ "$(status_field notice) $(status_field errorCode)" = 'repair-recovered nginx-unavailable' ] || { worker_journal; fail 'the restarted service did not complete the undo'; }
[ "$(sudo -n "$helper" status)" = '{"protocol": 2, "pending": false}' ] || fail 'helper still pending'
[ ! -e "$helper_dir/pending.json" ] && [ ! -e "$settings/proxy-repair-journal.json" ] || fail 'a journal was left behind'
cmp -s "$site" "$HOME/site.original" || { diff "$HOME/site.original" "$site" || true; fail 'site not restored'; }
cmp -s "$HOST_DIR/.env" "$HOME/env.original" || fail '.env changed'
expect_status 200 "https://$domain/" "${probe[@]}"
said=$(last_repair)
grep -q '失败，已回滚' <<<"$said" || fail "the terminal says: $said"
pass "$said"
;;

repair)
step 'Repair submitted like the console, run by the host worker'
wait_capability
enqueue_repair
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "repair job: $result"; }
pass 'repair job succeeded'
grep -q '^PLUS_LOGIN_IP_SOURCE=trusted-proxy$' "$HOST_DIR/.env" || fail '.env not updated'
grep -q 'include /etc/captcha-plus-nginx/' "$site" || fail 'Nginx include missing'
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
expect_status 404 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.1
expect_status 404 http://127.0.0.1:5577/captcha-settings/proxy-check --interface 127.0.0.2 \
  -H 'X-Electerm-Client-IP: 127.0.0.2' -H "X-Electerm-Proxy-Token: $(printf '0%.0s' $(seq 64))"
pass 'proxy proof required; forged headers rejected'
;;

permissions)
step 'Permissions: online update and console repair are granted and withdrawn separately'
unit=$(systemctl list-units --all --plain --no-legend 'captcha-plus-update-*' | awk '{print $1}' | head -1)
flags() { sed -n 's/^ExecStart=.*update-agent.py//p' "/etc/systemd/system/$unit" 2>/dev/null | grep -oE -- '--no-(update|repair)' | tr '\n' ' ' || true; }
enqueue_update() { node --input-type=module -e "const {createUpdateQueue}=await import('$EXT_DIR/settings/update-queue.js');try{createUpdateQueue('$settings').enqueue('v90.0.0');console.log('queued')}catch{console.log('refused')}"; }
offer_repair() { node --input-type=module -e "const {createUpdateQueue}=await import('$EXT_DIR/settings/update-queue.js');try{createUpdateQueue('$settings').enqueueRepair();console.log('queued')}catch{console.log('refused')}"; }
# action <confirmations> <install.sh source arguments...>; the output is in $log
action() {
  local count=$1 answers=
  shift
  [ "$count" = 0 ] || answers=y
  log=$(with_tty "$answers" bash "$EXT_SRC/install.sh" source "$1" --host "$HOST_DIR" --systemd electerm-web.service "${@:2}" 2>&1) || { echo "$log"; fail "$1 failed"; }
  expect_confirmations "$count" "$log" "$1"
}
proved() { expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2; }
repaired=$(sha256sum "$site" "$HOST_DIR/.env")
unchanged() { [ "$(sha256sum "$site" "$HOST_DIR/.env")" = "$repaired" ] || fail "$1 changed the repaired site or .env"; proved; }
service_rule() { admin grep -rqs 'systemctl stop electerm-web.service' /etc/sudoers.d </dev/null; }
wait_grants true true 'both granted by the installation'
[ -z "$(flags)" ] || fail "unit flags: $(flags)"

action 1 disable-update
wait_grants false true 'online update withdrawn'
[ "$(flags)" = '--no-update ' ] || fail "unit flags: $(flags)"
[ "$(enqueue_update)" = refused ] || fail 'a withdrawn update permission was used'
service_rule || fail 'the service permission the console repair needs was removed'
unchanged disable-update
[ "$(offer_repair)" = queued ] || fail 'console repair no longer offered'
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "console repair without the update permission: $result"; }
pass 'console repair keeps working without the online update permission'

action 1 revoke-web-repair
! systemctl is-active --quiet "$unit" || fail 'the host task service runs without any permission'
if service_rule; then fail 'the service permission outlived both capabilities'; fi
sudo -K
if sudo -n "$helper" status >/dev/null 2>&1; then fail 'the helper rule outlived the console repair'; fi
[ "$(offer_repair)" = refused ] || fail 'a withdrawn repair permission was used'
unchanged revoke-web-repair
expect_status 401 http://127.0.0.1:5577/captcha-settings/
pass 'neither: nothing passwordless is left, the repaired site still proves the client address'

action 1 repair-ip
grep -q "$domain: .*Verified over HTTPS" <<<"$log" || { echo "$log"; fail 'terminal repair without the console permission'; }
! systemctl is-active --quiet "$unit" || fail 'terminal repair started the host task service'
sudo -K
if sudo -n "$helper" status >/dev/null 2>&1; then fail 'terminal repair granted the console repair'; fi
unchanged 'a terminal repair of a repaired site'
host_files() { { admin find /etc/nginx /etc/captcha-plus-nginx /www/server /usr/local/lib/captcha-plus-proxy /etc/sudoers.d /etc/systemd/system -type f -not -path '*/logs/*' -not -name '*.log' -not -name '*.pid' -exec sha256sum {} + 2>/dev/null </dev/null || true; } | sort | sha256sum; }
before=$(host_files)
action 0 verify-proxy
grep -q "$domain: \(已验证 / \)\?verified" <<<"$log" || { echo "$log"; fail 'Detect and Verify proved nothing'; }
[ "$before" = "$(host_files)" ] || fail 'Detect and Verify changed the host'
pass 'terminal repair and Detect and Verify need and grant no console permission'

action 1 authorize-repair
wait_grants false true 'only the console repair'
[ "$(flags)" = '--no-update ' ] || fail "unit flags: $(flags)"
[ "$(enqueue_update)" = refused ] || fail 'the repair permission brought the update permission'
unchanged authorize-repair

action 1 authorize-update
wait_grants true true 'online update added'
unchanged authorize-update
action 1 revoke-web-repair
wait_grants true false 'console repair withdrawn'
[ "$(flags)" = '--no-repair ' ] || fail "unit flags: $(flags)"
[ "$(offer_repair)" = refused ] || fail 'a withdrawn repair permission was used'
service_rule || fail 'the service permission online updates need was removed'
unchanged revoke-web-repair
log=$(with_tty y bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'upgrade failed'; }
expect_confirmations 1 "$log" 'upgrade with one permission'
! grep -q 'New permissions' <<<"$log" || { echo "$log"; fail 'an upgrade asked for a permission'; }
wait_grants true false 'after an upgrade'
unchanged upgrade
pass 'an upgrade keeps a withdrawn permission withdrawn'
action 1 authorize-repair
wait_grants true true 'both again'
;;

f3)
step 'F3: uninstall removes every grant and restores the site'
log=$(with_tty UNINSTALL bash "$EXT_SRC/install.sh" source uninstall --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'uninstall failed'; }
echo "$log" | grep -i 'repair' || true
expect_confirmations 1 "$log" 'uninstall'
cmp -s "$site" "$HOME/site.original" || { diff "$HOME/site.original" "$site" || true; fail 'site not restored'; }
left=$(admin find /etc/sudoers.d -name '*captcha-plus*')
[ -z "$left" ] || fail "sudo rules left: $left"
[ ! -e "$(dirname "$helper")" ] || fail 'helper directory left'
[ -z "$(admin ls /etc/captcha-plus-nginx 2>/dev/null || true)" ] || fail 'private include left'
! grep -q '^PLUS_' "$HOST_DIR/.env" || fail '.env still trusts the proxy'
[ ! -e "$settings/proxy-repair.json" ] || fail 'repair plan left'
wait_status 200 http://127.0.0.1:5577/ 60
expect_status 404 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
pass 'nothing privileged left behind'

[ ! -e /usr/local/lib/captcha-plus-proxy ] || fail 'the empty helper directory was left behind'
pass 'the directory of the repair helpers went with the last one'

step 'F3: reinstall asks once and repairs again'
install_authorized
wait_capability
enqueue_repair
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "repair after reinstall: $result"; }
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
pass 'reinstalled and repaired'
;;

outside)
step 'Panel restart: Nginx restarted by its init script outside nginx.service'
wait_capability
# What the panel's own "restart Nginx" does: its init script, run outside systemd.
admin /etc/init.d/nginx restart >/dev/null
master=$(panel_master_pid)
[ -n "$master" ] || fail 'no Nginx master after the panel restart'
started=$(start_time "$master")
[ "$(systemctl show -p MainPID --value nginx.service)" = 0 ] || fail 'unexpected main PID'
systemctl is-active --quiet nginx.service || fail 'nginx.service not active'
! grep -q 'nginx.service' "/proc/$master/cgroup" || fail 'the master is still in nginx.service'
pass "master $master runs outside nginx.service"
sudo -K
helper_run check >/dev/null || fail 'helper check refused the panel master'
pass 'the helper verifies the panel master'

step 'Panel restart: revoke, re-authorize and repair, all reloading the panel master'
log=$(with_tty y bash "$EXT_SRC/install.sh" source revoke-repair --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'revoke failed'; }
expect_confirmations 1 "$log" 'revoke-repair'
cmp -s "$site" "$HOME/site.original" || { diff "$HOME/site.original" "$site" || true; fail 'site not restored by revoke'; }
log=$(with_tty y bash "$EXT_SRC/install.sh" source authorize-repair --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'authorize-repair failed'; }
expect_confirmations 1 "$log" 'authorize-repair with the panel master'
helper=$(helper_path)
wait_capability
enqueue_repair
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "repair through the panel master: $result"; }
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}" --interface 127.0.0.2
[ "$(panel_master_pid)" = "$master" ] && [ "$(start_time "$master")" = "$started" ] || fail 'the panel master was replaced instead of reloaded'
pass 'revoke, authorization and repair work without restarting Nginx through systemd'

step 'Panel restart: a copy of the binary or another mount namespace is refused'
before=$(sha256sum < "$site")
admin /etc/init.d/nginx stop >/dev/null
admin cp -p /www/server/nginx/sbin/nginx /www/server/nginx/sbin/nginx-copy
admin /www/server/nginx/sbin/nginx-copy -c /www/server/nginx/conf/nginx.conf
sudo -K
out=$(helper_run check 2>&1) && { echo "$out"; fail 'check accepted a copy of the binary'; }
grep -qx 'Proxy helper failed: nginx-unavailable' <<<"$out" || { echo "$out"; fail 'copy: expected nginx-unavailable'; }
status=0
log=$(with_tty '' bash "$EXT_SRC/install.sh" source repair-ip --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || status=$?
[ "$status" != 0 ] || { echo "$log"; fail 'terminal repair accepted a copy of the binary'; }
grep -q 'could not be verified as the authorized one' <<<"$log" || { echo "$log"; fail 'copy: expected the verification explanation'; }
expect_confirmations 0 "$log" 'refused repair (copied binary)'
stop_master
admin rm -f /www/server/nginx/sbin/nginx-copy
admin unshare --mount --propagation private /www/server/nginx/sbin/nginx -c /www/server/nginx/conf/nginx.conf
sudo -K
out=$(helper_run check 2>&1) && { echo "$out"; fail 'check accepted a master in another mount namespace'; }
grep -qx 'Proxy helper failed: nginx-unavailable' <<<"$out" || { echo "$out"; fail 'namespace: expected nginx-unavailable'; }
status=0
log=$(with_tty '' bash "$EXT_SRC/install.sh" source repair-ip --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || status=$?
[ "$status" != 0 ] || { echo "$log"; fail 'terminal repair accepted a master in another mount namespace'; }
grep -q 'another mount namespace, which this repair cannot manage' <<<"$log" || { echo "$log"; fail 'namespace: expected its explanation'; }
expect_confirmations 0 "$log" 'refused repair (other mount namespace)'
[ "$(sha256sum < "$site")" = "$before" ] || fail 'a refused repair changed the site'
stop_master
admin systemctl restart nginx.service
sudo -K
helper_run check >/dev/null || fail 'helper check not restored after restarting nginx.service'
pass 'refused with a precise reason; site unchanged; nginx.service restores it'
;;

*) fail "unknown step $current";;
esac
done
