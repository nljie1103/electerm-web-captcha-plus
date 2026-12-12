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
#   f3  uninstall (one confirmation) removes every grant and restores the site;
#       reinstall asks once again
#   outside  (panel) a master started outside nginx.service is refused
# STEPS selects steps (default: all, in order). Setup and install always run.
set -euo pipefail
. /it/lib.sh
domain=ci.example.test
probe=(--resolve "$domain:443:127.0.0.1")
settings=$HOME/electerm-data/captcha-plus
site=$(site_path "$domain")
untrusted=$(untrusted_include_path)
default_steps='boundary f2 f4 repair f3'
[ "${LAYOUT:-system}" = panel ] && default_steps="$default_steps outside"
STEPS=${STEPS:-$default_steps}

helper_path() { echo /usr/local/lib/captcha-plus-proxy/*/helper; }

install_authorized() {
  local log
  log=$(with_tty y bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || { echo "$log"; fail 'install failed'; }
  grep -q "$domain (PUBLIC_ORIGIN) → 127.0.0.1:5577" <<<"$log" || { echo "$log"; fail 'domain not inferred from PUBLIC_ORIGIN'; }
  if [ "${LAYOUT:-system}" = panel ]; then
    grep -qF "$site (panel)" <<<"$log" || { echo "$log"; fail "plan does not name the reverse-proxy file $site"; }
  fi
  grep -q 'systemctl stop|start electerm-web.service' <<<"$log" || { echo "$log"; fail 'plan does not show the service permission'; }
  grep -q 'Web proxy repair: authorized' <<<"$log" || { echo "$log"; fail 'repair not authorized'; }
  expect_confirmations 1 "$log" 'install with online update and web repair'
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
log=$(with_tty n bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || status=$?
[ "$status" = 1 ] || { echo "$log"; fail "cancel exit status $status, expected 1"; }
grep -q 'Cancelled; nothing was changed' <<<"$log" || { echo "$log"; fail 'cancel not reported'; }
expect_confirmations 1 "$log" 'cancelled install'
status=0
log=$(setsid -w bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1 </dev/null) || status=$?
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
sudo -n "$helper" check >/dev/null || fail 'helper check not granted'
[ "$(sudo -n "$helper" status)" = '{"protocol": 2, "pending": false}' ] || fail 'helper status not granted or unexpected'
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
out=$(sudo -n "$helper" check 2>&1) && fail 'check accepted an untrusted include'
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

f3)
step 'F3: uninstall removes every grant and restores the site'
log=$(with_tty y bash "$EXT_SRC/install.sh" source uninstall --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'uninstall failed'; }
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
step 'Outside systemd: a master the unit does not hold is refused, nothing changed'
wait_capability
before=$(sha256sum < "$site")
admin systemctl stop nginx.service
admin /www/server/nginx/sbin/nginx -c /www/server/nginx/conf/nginx.conf
admin systemctl start nginx.service
[ "$(systemctl show -p MainPID --value nginx.service)" = 0 ] || fail 'unexpected main PID'
pgrep -f '^nginx: master process' >/dev/null || fail 'no master running'
sudo -K
out=$(sudo -n "$helper" check 2>&1) && { echo "$out"; fail 'check accepted a master outside nginx.service'; }
grep -qx 'Proxy helper failed: nginx-unavailable' <<<"$out" || { echo "$out"; fail 'expected nginx-unavailable'; }
status=0
log=$(with_tty '' bash "$EXT_SRC/install.sh" source repair-ip --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || status=$?
[ "$status" != 0 ] || { echo "$log"; fail 'terminal repair accepted a master outside nginx.service'; }
grep -q 'appears to have been started outside systemd' <<<"$log" || { echo "$log"; fail 'expected the outside-systemd explanation'; }
expect_confirmations 0 "$log" 'refused terminal repair'
[ "$(sha256sum < "$site")" = "$before" ] || fail 'refused repair changed the site'
admin /www/server/nginx/sbin/nginx -s quit
for _ in $(seq 50); do pgrep -f '^nginx: master process' >/dev/null || break; sleep 0.2; done
admin systemctl restart nginx.service
sudo -n "$helper" check >/dev/null || fail 'helper check not restored after restarting nginx.service'
pass 'refused with a precise reason; site unchanged; recovered by a restart'
;;

*) fail "unknown step $current";;
esac
done
