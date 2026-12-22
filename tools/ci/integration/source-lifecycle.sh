#!/usr/bin/env bash
# Real systemd + sudo: install with online-update authorization and the
# startup guard (persistence), verified upgrades with backup retention,
# restoration after a rebuild, refusal of an incompatible host, rollback of a
# broken candidate, the installer menu on a terminal, uninstall.
set -euo pipefail
. /it/lib.sh

step 'Host service'
setup_host

step 'Install with online-update authorization (one plan, one confirmation)'
stopped() { admin journalctl -u electerm-web.service -o cat --no-pager </dev/null | grep -c '^Stopped ' || true; }
stops=$(stopped)
log=$(with_tty y bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || { echo "$log"; fail 'install failed'; }
expect_confirmations 1 "$log" 'source install'
grep -q "Online update: service authorization verified by this run's restart" <<<"$log" || { echo "$log"; fail 'service grant not proven by the install restart'; }
# The new stop/start rule is installed first and proven by the install's own
# restart: the host is stopped once, not once more to verify the rule.
[ "$(( $(stopped) - stops ))" = 1 ] || { echo "$log"; fail "host stopped $(( $(stopped) - stops )) times, expected once"; }
pass 'one restart installs the extension and proves the new permission'
[ "$(cat "$HOST_DIR/config.js" | head -1)" = '// Managed by Electerm Web CAPTCHA Plus; do not edit this generated file.' ] || fail 'host not registered'
wait_status 200 http://127.0.0.1:5577/
expect_status 401 http://127.0.0.1:5577/captcha-settings/
unit=$(systemctl list-units --plain --no-legend 'captcha-plus-update-*' | awk '{print $1}')
[ -n "$unit" ] && systemctl is-active --quiet "$unit" || fail 'updater unit not active'
pass "updater $unit active"
dropin=/etc/systemd/system/electerm-web.service.d/50-captcha-plus.conf
grep -q 'manage-host.js" ensure' "$dropin" && grep -q 'manage-host.js" verify' "$dropin" || fail 'startup guard not installed'
[ "$(stat -c %U:%a "$dropin")" = root:644 ] || fail 'startup guard not root-owned'
pass 'startup guard installed (root-owned drop-in)'

step 'Management command: installed for the administrator; read-only commands change nothing, also offline and with the service stopped'
cli=$HOME/.local/bin/electerm-captcha
[ -x "$cli" ] && grep -q 'electerm-captcha-plus management command' <<<"$(sed -n 2p "$cli")" || fail 'management command not installed'
grep -q 'Open the management menu at any time: electerm-captcha' <<<"$log" && grep -q 'For available commands: electerm-captcha help' <<<"$log" || { echo "$log"; fail 'success message missing'; }
snapshot() { sha256sum "$HOST_DIR/config.js" "$HOST_DIR/.env" "$dropin" 2>/dev/null; find "$EXT_DIR" -maxdepth 1 -printf '%P %s\n' | sort; ls /etc/systemd/system /etc/sudoers.d; }
before=$(snapshot)
offline=(env https_proxy=http://127.0.0.1:9 HTTPS_PROXY=http://127.0.0.1:9 http_proxy=http://127.0.0.1:9 ALL_PROXY=http://127.0.0.1:9)
grep -q '^Usage: electerm-captcha' <<<"$("${offline[@]}" "$cli" help </dev/null)" || fail 'help'
grep -q "Source $HOST_DIR · electerm-web.service: v$(installed_version "$EXT_DIR")" <<<"$("${offline[@]}" "$cli" --lang en version </dev/null)" || fail 'version'
out=$("${offline[@]}" "$cli" --lang en status </dev/null 2>&1) || { echo "$out"; fail 'status failed'; }
grep -q 'Service: active' <<<"$out" || { echo "$out"; fail 'status output'; }
grep -q "Extension: $EXT_DIR" <<<"$("${offline[@]}" "$cli" --lang en config </dev/null)" || fail 'config'
"${offline[@]}" "$cli" --lang en logs installer -n 3 </dev/null >/dev/null 2>&1 || true
admin systemctl stop electerm-web.service </dev/null
out=$("${offline[@]}" "$cli" --lang en status </dev/null 2>&1) || { echo "$out"; fail 'status with the service stopped failed'; }
# A stopped Node service may end as 'failed' (its exit status on SIGTERM).
grep -qE 'Service: (inactive|failed)' <<<"$out" || { echo "$out"; fail 'stopped service not reported'; }
"${offline[@]}" "$cli" --lang en doctor </dev/null >/tmp/doctor.log 2>&1 || { cat /tmp/doctor.log; fail 'doctor with the service stopped failed'; }
admin systemctl start electerm-web.service </dev/null
wait_status 200 http://127.0.0.1:5577/
[ "$before" = "$(snapshot)" ] || fail 'a read-only command changed the deployment'
status=0
"$cli" --lang en update </dev/null >/tmp/update.log 2>&1 || status=$?
[ "$status" = 1 ] || grep -q 'Already up to date' /tmp/update.log || { cat /tmp/update.log; fail 'update without a terminal neither refused nor up to date'; }
pass 'management command: help, version, status, config, logs, doctor read-only (offline, service stopped)'

step 'Privilege boundary: only stop/start of the exact unit run without a password'
# sudo -K drops the administrator's cached credential; from here only
# NOPASSWD grants can run with -n.
sudo -K
sudo -n /usr/bin/systemctl stop electerm-web.service || fail 'stop not granted'
sudo -n /usr/bin/systemctl start electerm-web.service || fail 'start not granted'
wait_status 200 http://127.0.0.1:5577/
if sudo -n /usr/bin/systemctl restart electerm-web.service 2>/dev/null; then fail 'restart unexpectedly granted'; fi
if sudo -n /usr/bin/systemctl stop nginx.service 2>/dev/null; then fail 'another unit unexpectedly granted'; fi
if sudo -n true 2>/dev/null; then fail 'general sudo without a password'; fi
pass 'grant limited to stop/start of electerm-web.service'

step 'Persistence: a rebuild or fresh clone without config.js is registered again at the next start'
rm -f "$HOST_DIR/config.js"
admin systemctl restart electerm-web.service </dev/null
wait_status 200 http://127.0.0.1:5577/
expect_status 401 http://127.0.0.1:5577/captcha-settings/
[ "$(head -1 "$HOST_DIR/config.js")" = '// Managed by Electerm Web CAPTCHA Plus; do not edit this generated file.' ] || fail 'registration not restored'
pass 'config.js restored before the host started; CAPTCHA Plus enforced'

step 'Persistence: a host update that would not enforce CAPTCHA Plus does not start'
auth=$HOST_DIR/src/app/lib/browser-auth.js
cp "$auth" /tmp/browser-auth.js.orig
sed -i 's/loginExtension\.beforePassword/loginExtension.removedHook/g' "$auth"
if admin systemctl restart electerm-web.service </dev/null 2>/dev/null; then fail 'incompatible host started'; fi
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --noproxy '*' http://127.0.0.1:5577/ || true)
[ "$code" = 000 ] || fail "incompatible host answers HTTP $code"
grep -q 'would not enforce CAPTCHA Plus' <<<"$(admin journalctl -u electerm-web.service -o cat --no-pager </dev/null)" || fail 'refusal not logged'
cp /tmp/browser-auth.js.orig "$auth"
admin systemctl reset-failed electerm-web.service </dev/null || true
admin systemctl restart electerm-web.service </dev/null
wait_status 200 http://127.0.0.1:5577/
expect_status 401 http://127.0.0.1:5577/captcha-settings/
pass 'no start without CAPTCHA Plus; starts again once compatible'

step 'Unattended upgrades: health check and retention of two known-good backups'
for round in 1 2 3; do
  CAPTCHA_PLUS_NONINTERACTIVE=1 bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service >/tmp/upgrade-$round.log 2>&1 \
    || { cat /tmp/upgrade-$round.log; fail "upgrade $round failed"; }
  grep -q 'HTTP startup probe passed.' /tmp/upgrade-$round.log || fail "upgrade $round had no health check"
done
[ -f "$EXT_DIR/.captcha-plus-healthy" ] || fail 'active install not marked healthy'
backups=$(find "$HOME" -maxdepth 1 -name 'electerm-web-captcha-plus-installed-backup-*' | wc -l)
[ "$backups" = 2 ] || fail "expected 2 retained backups, found $backups"
pass 'three upgrades, two backups kept'

step 'Broken candidate rolls back to the working version'
cp -a "$EXT_SRC" /tmp/broken-src
echo "throw new Error('integration test: broken candidate')" >> /tmp/broken-src/index.js
git -C /tmp/broken-src -c user.name=ci -c user.email=ci@localhost commit -qam 'ci: broken candidate'
before=$(cat "$EXT_DIR/index.js" | sha256sum)
status=0
CAPTCHA_PLUS_NONINTERACTIVE=1 bash /tmp/broken-src/install.sh source upgrade --host "$HOST_DIR" --systemd electerm-web.service >/tmp/broken.log 2>&1 || status=$?
[ "$status" = 4 ] || { cat /tmp/broken.log; fail "broken candidate exit status $status, expected 4 (health check)"; }
[ "$(cat "$EXT_DIR/index.js" | sha256sum)" = "$before" ] || fail 'working version not restored'
wait_status 200 http://127.0.0.1:5577/
expect_status 401 http://127.0.0.1:5577/captcha-settings/
failed=$(find "$HOME" -maxdepth 2 -name .captcha-plus-failed-candidate | wc -l)
[ "$failed" = 1 ] || fail "expected 1 failed candidate, found $failed"
pass 'rollback restored the working version; failed candidate kept for diagnosis'

step 'Installer menu on a terminal: language, Install / Upgrade, one confirmation'
# English (2), Install / Upgrade (1), keep the components (Enter), the plan (y),
# back to the menu (Enter), Exit (0).
log=$(cd "$HOME" && ANSWER_MENU='2,1,,,0' with_tty y bash "$EXT_SRC/install.sh" --no-color 2>&1) || { echo "$log"; fail 'menu run failed'; }
printf '%s\n' "$log" > /tmp/menu-transcript.log
# The terminal session as the administrator saw it, kept in the scenario log.
sed 's/^/    | /' /tmp/menu-transcript.log
expect_confirmations 1 "$log" 'menu upgrade'
grep -q '== Electerm Web CAPTCHA Plus ==' <<<"$log" && grep -q '1. Install / Upgrade' <<<"$log" || { echo "$log"; fail 'main menu not shown'; }
grep -q '== Choose components ==' <<<"$log" || { echo "$log"; fail 'component selection not shown'; }
grep -q 'passwordless stop/start of electerm-web.service' <<<"$log" || { echo "$log"; fail 'service permission not reused'; }
! grep -q 'New permissions' <<<"$log" || { echo "$log"; fail 'the menu asked for a new permission'; }
grep -q 'Select: ' <<<"$log" && ! grep -q '选择: ' <<<"$log" || { echo "$log"; fail 'menu not in the chosen language'; }
[ "$(python3 -c 'import json,os;print(json.load(open(os.path.expanduser("~/.config/electerm-captcha-plus/menu.json")))["lang"])')" = en ] || fail 'language not kept'
pass 'menu: one language, components kept, one confirmation (transcript above)'

step 'Status asks nothing'
log=$(with_tty '' bash "$EXT_SRC/install.sh" source status --host "$HOST_DIR" 2>&1) || { echo "$log"; fail 'status failed'; }
expect_confirmations 0 "$log" 'status'

step 'Uninstall removes registration and the service grant (one confirmation)'
with_tty y bash "$EXT_SRC/install.sh" source uninstall --host "$HOST_DIR" --systemd electerm-web.service >/tmp/uninstall.log 2>&1 || { cat /tmp/uninstall.log; fail 'uninstall failed'; }
expect_confirmations 1 "$(cat /tmp/uninstall.log)" 'uninstall'
[ ! -e "$HOST_DIR/config.js" ] || fail 'config.js still present'
[ ! -e "$dropin" ] || fail 'startup guard still present'
wait_status 200 http://127.0.0.1:5577/
expect_status 404 http://127.0.0.1:5577/captcha-settings/
sudo -K
if sudo -n /usr/bin/systemctl stop electerm-web.service 2>/dev/null; then fail 'service grant still present'; fi
if systemctl is-active --quiet "$unit"; then fail 'updater still active'; fi
[ ! -e "$HOME/.local/bin/electerm-captcha" ] || fail 'management command left behind after uninstall'
python3 -c 'import json,os,sys; d=json.load(open(os.path.expanduser("~/.local/state/electerm-captcha-plus/installations.json"))); sys.exit(1 if d["installations"] else 0)' || fail 'deployment record left behind'
pass 'uninstalled; startup guard, grant and management command removed; updater stopped'
