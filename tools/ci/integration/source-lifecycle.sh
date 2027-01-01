#!/usr/bin/env bash
# Real systemd + sudo: install with online-update authorization and the
# startup guard (persistence), verified upgrades with backup retention,
# restoration after a rebuild, refusal of an incompatible host, rollback of a
# broken candidate, the management menu on a terminal (upgrade, rollback to a
# signed release and back), backups and their restoration, restart, standard
# and complete uninstallation.
set -euo pipefail
. /it/lib.sh
settings=$HOME/electerm-data/captcha-plus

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
clean_transcript "$log" 'the installation'
wait_status 200 http://127.0.0.1:5577/
expect_status 401 http://127.0.0.1:5577/captcha-settings/
ordinary_unit electerm-web.service
measured_restart electerm-web.service http://127.0.0.1:5577/
# The same while a component of the host needs four seconds and a shell is open.
slow_component "$HOME/electerm-data/widgets"
sed -i 's/^DISABLE_LOCAL_TERMINAL=/#&/' "$HOST_DIR/.env"
admin systemctl restart electerm-web.service </dev/null
wait_status 200 http://127.0.0.1:5577/
work_at_stop http://127.0.0.1:5577 "$(sed -n 's/^SERVER_PASS=//p' "$HOST_DIR/.env")" "$HOME/slow-stop.txt" 4000
measured_restart electerm-web.service http://127.0.0.1:5577/
[ "$(cat "$HOME/slow-stop.txt")" = 'began finished' ] || fail "the component was cut off: $(cat "$HOME/slow-stop.txt")"
clean_stops electerm-web.service 'with a slow component and an open shell'
rm -r "$HOME/electerm-data/widgets/slow-stop"
sed -i 's/^#\(DISABLE_LOCAL_TERMINAL=\)/\1/' "$HOST_DIR/.env"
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
grep -q '^  Service  *Running$' <<<"$out" && grep -q '^  Extension  *Loaded$' <<<"$out" && grep -q '^  Backend  *127.0.0.1:5577$' <<<"$out" && grep -q 'Online Update: Authorized' <<<"$out" && grep -q 'Nginx Web Repair Authorization: Unauthorized' <<<"$out" || { echo "$out"; fail 'status output'; }
grep -q "Extension: $EXT_DIR" <<<"$("${offline[@]}" "$cli" --lang en config </dev/null)" || fail 'config'
"${offline[@]}" "$cli" --lang en logs installer -n 3 </dev/null >/dev/null 2>&1 || true
admin systemctl stop electerm-web.service </dev/null
out=$("${offline[@]}" "$cli" --lang en status </dev/null 2>&1) || { echo "$out"; fail 'status with the service stopped failed'; }
# A stopped Node service may end as 'failed' (its exit status on SIGTERM).
grep -qE '^  Service +(Stopped|Failed)$' <<<"$out" || { echo "$out"; fail 'stopped service not reported'; }
"${offline[@]}" "$cli" --lang en doctor </dev/null >/tmp/doctor.log 2>&1 || { cat /tmp/doctor.log; fail 'doctor with the service stopped failed'; }
grep -qE 'Electerm Web service: (Stopped|Failed)' /tmp/doctor.log || { cat /tmp/doctor.log; fail 'doctor does not report the stopped service'; }
admin systemctl start electerm-web.service </dev/null
wait_status 200 http://127.0.0.1:5577/
"${offline[@]}" "$cli" --lang en doctor </dev/null >/tmp/doctor.log 2>&1 && grep -q ': 0 errors, ' /tmp/doctor.log || { cat /tmp/doctor.log; fail 'doctor finds errors in a working deployment'; }
sed 's/^/    | /' /tmp/doctor.log
grep -q 'no required sign-in CAPTCHA' /tmp/doctor.log || fail 'doctor does not warn about the missing CAPTCHA'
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
key_before=$(sha256sum "$settings/settings.key")
upgrade_unattended() { CAPTCHA_PLUS_NONINTERACTIVE=1 bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service >"$1" 2>&1; }
for round in 1 2 3; do
  outage http://127.0.0.1:5577/ 30 "upgrade $round" upgrade_unattended "/tmp/upgrade-$round.log" \
    || { cat /tmp/upgrade-$round.log; fail "upgrade $round failed"; }
  grep -q 'HTTP startup probe passed.' /tmp/upgrade-$round.log || fail "upgrade $round had no health check"
done
[ -f "$EXT_DIR/.captcha-plus-healthy" ] || fail 'active install not marked healthy'
[ "$(sha256sum "$settings/settings.key")" = "$key_before" ] || fail 'the settings key changed'
backups=$(find "$HOME" -maxdepth 1 -name 'electerm-web-captcha-plus-installed-backup-*' | wc -l)
[ "$backups" = 2 ] || fail "expected 2 retained backups, found $backups"
pass 'three upgrades, two backups kept'
# The number given for one run is what its plan says and what is kept after it.
for round in 1 2; do
  log=$(with_tty y bash "$EXT_SRC/install.sh" source upgrade --keep-backups 20 --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'upgrade with --keep-backups failed'; }
  grep -q 'the newest 20 automatic backups are kept (--keep-backups counts for this run only; the stored setting stays 2)' <<<"$log" || { echo "$log"; fail 'the plan does not state the retention of this run'; }
done
kept=$(find "$HOME" -maxdepth 1 -name 'electerm-web-captcha-plus-installed-backup-*' | wc -l)
[ "$kept" = 4 ] || fail "--keep-backups 20 kept $kept backups, expected all 4"
upgrade_unattended /tmp/upgrade-4.log || { cat /tmp/upgrade-4.log; fail 'upgrade 4 failed'; }
kept=$(find "$HOME" -maxdepth 1 -name 'electerm-web-captcha-plus-installed-backup-*' | wc -l)
[ "$kept" = 2 ] || fail "back to the stored setting, $kept backups are kept, expected 2"
pass '--keep-backups 20: planned and kept; the next upgrade returns to the stored 2'

step 'Broken candidate rolls back to the working version'
cp -a "$EXT_SRC" /tmp/broken-src
echo "throw new Error('integration test: broken candidate')" >> /tmp/broken-src/index.js
git -C /tmp/broken-src -c user.name=ci -c user.email=ci@localhost commit -qam 'ci: broken candidate'
before=$(cat "$EXT_DIR/index.js" | sha256sum)
status=0
broken_upgrade() { CAPTCHA_PLUS_NONINTERACTIVE=1 bash /tmp/broken-src/install.sh source upgrade --host "$HOST_DIR" --systemd electerm-web.service >/tmp/broken.log 2>&1 || status=$?; }
outage http://127.0.0.1:5577/ 75 'a broken upgrade, its health check and the rollback' broken_upgrade
[ "$status" = 4 ] || { cat /tmp/broken.log; fail "broken candidate exit status $status, expected 4 (health check)"; }
[ "$(cat "$EXT_DIR/index.js" | sha256sum)" = "$before" ] || fail 'working version not restored'
wait_status 200 http://127.0.0.1:5577/
expect_status 401 http://127.0.0.1:5577/captcha-settings/
failed=$(find "$HOME" -maxdepth 2 -name .captcha-plus-failed-candidate | wc -l)
[ "$failed" = 1 ] || fail "expected 1 failed candidate, found $failed"
pass 'rollback restored the working version; failed candidate kept for diagnosis'
rm -rf /tmp/broken-src
log=$(with_tty y bash "$EXT_SRC/install.sh" source clean-backups --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'clean-backups failed'; }
expect_confirmations 1 "$log" 'clean-backups'
[ -z "$(find "$HOME" -maxdepth 2 -name .captcha-plus-failed-candidate)" ] || fail 'the failed candidate is still there'
[ "$(find "$HOME" -maxdepth 1 -name 'electerm-web-captcha-plus-installed-backup-*' | wc -l)" = 2 ] || fail 'a retained backup was deleted'
pass 'cleaning removes the failed candidate only'

step 'Management menu on a terminal: language, upgrade, one confirmation'
# The installer is one release ahead, so that the menu has an upgrade to offer.
next=/tmp/next-src
cp -a "$EXT_SRC" "$next"
node -e "const f='$next/package.json',p=require(f);p.version='90.0.0';require('fs').writeFileSync(f,JSON.stringify(p,null,2)+'\n')"
git -C "$next" -c user.name=ci -c user.email=ci@localhost commit -qam 'ci: next release'
current=$(installed_version "$EXT_DIR")
# English (2), Upgrade (1), the plan (y), back (Enter), Exit (0).
log=$(cd "$HOME" && ANSWER_MENU='2,1,,0' with_tty y bash "$next/install.sh" --no-color 2>&1) || { echo "$log"; fail 'menu run failed'; }
# The terminal session as the administrator saw it, kept in the scenario log.
sed 's/^/    | /' <<<"$log"
expect_confirmations 1 "$log" 'menu upgrade'
clean_transcript "$log" 'the menu and its upgrade'
for part in '1. Upgrade CAPTCHA Plus' '2. Component Management' '3. Service Maintenance and Diagnostics' '4. Backup and Recovery' '5. Uninstallation' '6. Language Settings' '0. Exit' "CAPTCHA Plus: v$current" '[Success]'; do
  grep -qF -- "$part" <<<"$log" || fail "main menu without: $part"
done
! grep -q '^7\. ' <<<"$log" || fail 'a seventh category'
! grep -q 'Select Installation Components' <<<"$log" || fail 'an upgrade asked for components'
grep -q 'same permissions, loads the new release afterwards' <<<"$log" || fail 'service permission not reused'
! grep -q 'New permissions' <<<"$log" || fail 'the menu asked for a new permission'
grep -q 'Select: ' <<<"$log" && ! grep -q '请选择' <<<"$log" || fail 'menu not in the chosen language'
[ "$(installed_version "$EXT_DIR")" = 90.0.0 ] || fail 'the menu did not upgrade'
[ "$(python3 -c 'import json,os;print(json.load(open(os.path.expanduser("~/.config/electerm-captcha-plus/menu.json")))["lang"])')" = en ] || fail 'language not kept'
wait_status 401 http://127.0.0.1:5577/captcha-settings/
pass 'menu: six categories, one language, components kept, one confirmation (transcript above)'

step 'Menu: roll back to a signed official release'
# Backup and Recovery (4), Roll Back (3), the first release offered (1), the
# plan (y), back (Enter, 0), Exit (0). The language is remembered.
clean_stops electerm-web.service 'upgrades and rollbacks'
# The signed release predates the clean stop: its own stops are not measured.
host_alone electerm-web.service
if git ls-remote --exit-code https://github.com/nljie1103/electerm-web-captcha-plus.git refs/tags/v0.14.1 >/dev/null; then
  log=$(cd "$HOME" && ANSWER_MENU='4,3,1,,0,0' with_tty y bash "$next/install.sh" --no-color 2>&1) || { echo "$log"; fail 'menu rollback failed'; }
  sed 's/^/    | /' <<<"$log"
  expect_confirmations 1 "$log" 'menu rollback'
  back=$(installed_version "$EXT_DIR")
  case $back in 0.*) ;; *) fail "rolled back to $back" ;; esac
  wait_status 401 http://127.0.0.1:5577/captcha-settings/
  pass "rolled back to the signed release v$back, one confirmation"
else
  pass 'SKIPPED: GitHub is not reachable from this container'
fi
log=$(with_tty y bash "$EXT_SRC/install.sh" source upgrade --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'upgrade after the rollback failed'; }
expect_confirmations 1 "$log" 'upgrade after the rollback'
[ "$(installed_version "$EXT_DIR")" = "$current" ] || fail 'this release is not installed again'
wait_status 401 http://127.0.0.1:5577/captcha-settings/
wait_grants true false 'after the rollback and the upgrade'
ordinary_unit electerm-web.service

step 'Security console: an Electerm session, then the password once; settings outlive a restart'
password=$(sed -n 's/^SERVER_PASS=//p' "$HOST_DIR/.env")
console_session http://127.0.0.1:5577 "$password" '{"CAPTCHA_VALIDITY_SECONDS":"180"}'
admin systemctl restart electerm-web.service </dev/null
wait_status 401 http://127.0.0.1:5577/captcha-settings/
console_session http://127.0.0.1:5577 "$password"
[ "$(console_setting CAPTCHA_VALIDITY_SECONDS)" = 180 ] || fail 'the setting was lost'
pass 'the same rules and the saved setting after a restart'

step 'Backup and restore: extension, settings and key together'
policy() {
  node --input-type=module -e "
const { openSecurityStore } = await import('$EXT_DIR/settings/store.js')
const store = openSecurityStore('$settings')
try { if (process.argv[1]) store.save(store.read().revision, JSON.parse(process.argv[1])); console.log(store.read().value.CAPTCHA_TYPE) } finally { store.close() }" "${1:-}"
}
policy '{"CAPTCHA_TYPE":"image"}' >/dev/null
log=$(with_tty '' bash "$EXT_SRC/install.sh" source backup --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'backup failed'; }
saved=$(sed -n 's/.*Backup ID: //p' <<<"$log" | tr -d '\r')
[ -n "$saved" ] || { echo "$log"; fail 'no backup ID'; }
store=$(echo "$HOME"/.local/state/electerm-captcha-plus/backups/*)
[ "$(stat -c %a "$store/$saved")" = 700 ] && [ "$(stat -c %a "$store/$saved/settings/settings.key")" = 600 ] || fail 'the backup is readable by others'
policy '{"CAPTCHA_TYPE":"altcha"}' >/dev/null
[ "$(policy)" = altcha ] || fail 'control: policy not changed'
restore() { log=$(with_tty y bash "$EXT_SRC/install.sh" source restore --backup "$saved" --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'restore failed'; }; }
outage http://127.0.0.1:5577/ 30 'the restore' restore
clean_transcript "$log" 'the restore'
expect_confirmations 1 "$log" 'restore'
[ "$(policy)" = image ] || fail 'the settings were not restored'
wait_status 401 http://127.0.0.1:5577/captcha-settings/
printf x >> "$store/$saved/extension/index.js"
log=$(with_tty '' bash "$EXT_SRC/install.sh" source restore --backup "$saved" --host "$HOST_DIR" --systemd electerm-web.service 2>&1) && { echo "$log"; fail 'a damaged backup was restored'; }
expect_confirmations 0 "$log" 'refused restore'
log=$(with_tty y bash "$EXT_SRC/install.sh" source clean-backups --backup "$saved" --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'clean-backups failed'; }
[ ! -e "$store/$saved" ] || fail 'the chosen backup is still there'
[ -n "$(ls "$store")" ] || fail 'other backups were deleted'
pass 'restored with one confirmation; a damaged backup is refused; only the chosen one is deleted'

step 'No usable sign-in CAPTCHA: replaced in the host terminal'
# A vendor whose keys are refused: nobody can sign in, so nobody reaches the
# console that would change it.
policy '{"CAPTCHA_TYPE":"turnstile","TURNSTILE_SITE_KEY":"unusable-fixture-key","TURNSTILE_SECRET_KEY":"unusable-fixture-key","TURNSTILE_HOSTNAME":"localhost"}' >/dev/null
admin systemctl restart electerm-web.service </dev/null
wait_status 401 http://127.0.0.1:5577/captcha-settings/
before=$(sha256sum "$settings/settings.sqlite" "$settings/settings.key")
with_tty n "$cli" --lang en recover-captcha >/tmp/recover.log 2>&1 && { cat /tmp/recover.log; fail 'a cancelled recovery reports success'; }
[ "$(sha256sum "$settings/settings.sqlite" "$settings/settings.key")" = "$before" ] && [ "$(policy)" = turnstile ] || fail 'a cancelled recovery changed the settings'
log=$(with_tty y "$cli" --lang en recover-captcha 2>&1) || { echo "$log"; fail 'the recovery failed'; }
sed 's/^/    | /' <<<"$log"
expect_confirmations 1 "$log" 'recovery of the sign-in CAPTCHA'
[ "$(policy)" = altcha ] || fail "the sign-in CAPTCHA is $(policy)"
! grep -q 'unusable-fixture-key' <<<"$log" || fail 'a saved key is shown'
code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 --noproxy '*' -H 'Origin: http://127.0.0.1:5577' -H 'Content-Type: application/json' -d "{\"password\":\"$password\"}" http://127.0.0.1:5577/api/login)
[ "$code" != 200 ] || fail 'signed in without a CAPTCHA after the recovery'
altcha_sign_in http://127.0.0.1:5577 "$password" "$EXT_DIR" || fail 'the new CAPTCHA does not let the administrator in'
policy '{"CAPTCHA_TYPE":"image"}' >/dev/null
pass 'cancelled: nothing changed; confirmed: ALTCHA instead, saved keys kept and never shown, sign-in works with it only'

step 'Only the named CAPTCHA is replaced; the others keep their place and credentials'
# (the hostname the fixture allows for Turnstile)
url=http://localhost:5577
policy '{"CAPTCHA_TYPE":"hcaptcha,altcha,turnstile","HCAPTCHA_SITE_KEY":"0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0","HCAPTCHA_SECRET_KEY":"unusable-fixture-key-hcaptcha"}' >/dev/null
admin systemctl restart electerm-web.service </dev/null
wait_status 401 $url/captcha-settings/
expect_asked hcaptcha,altcha,turnstile $url 'before'
log=$(with_tty y "$cli" --lang zh recover-captcha hcaptcha 2>&1) || { echo "$log"; fail 'the recovery of one provider failed'; }
sed 's/^/    | /' <<<"$log"
expect_confirmations 1 "$log" 'recovery of one provider'
! grep -q 'unusable-fixture-key' <<<"$log" || fail 'a saved key is shown'
[ "$(policy)" = altcha,turnstile ] || fail "saved: $(policy)"
expect_asked altcha,turnstile $url 'only hCaptcha replaced'

step 'CAPTCHA parameters of the installed command: status, off, on, back'
policy '{"CAPTCHA_TYPE":"image,altcha"}' >/dev/null
admin systemctl restart electerm-web.service </dev/null
wait_status 401 $url/captcha-settings/
pid() { systemctl show -p MainPID --value electerm-web.service; }
before=$(sha256sum "$settings/settings.sqlite") running=$(pid)
log=$("$cli" --lang en --captcha-status </dev/null 2>&1) || { echo "$log"; fail '--captcha-status failed'; }
sed 's/^/    | /' <<<"$log"
grep -q 'Running service: the same as saved' <<<"$log" && grep -q '\[hcaptcha\] *off, completely configured' <<<"$log" && ! grep -q 'unusable-fixture-key' <<<"$log" || fail 'the status of the CAPTCHAs'
# Both come from the one status file of the running service.
log=$("$cli" --lang en limits </dev/null 2>&1) && grep -qE '^ +[^:]+: 2 / 8 / 1$' <<<"$log" || { echo "$log"; fail 'the configured limits'; }
"$cli" --lang en --disable-captcha image </dev/null >/tmp/off.log 2>&1 && fail 'changed without a confirmation'
"$cli" --lang en --disable-captcha image --disable-captcha altcha --temporary 5 --yes </dev/null >/tmp/off.log 2>&1 && fail 'the last CAPTCHA was switched off'
grep -q 'the last CAPTCHA of the sign-in' /tmp/off.log || { cat /tmp/off.log; fail 'the refusal is not explained'; }
"$cli" --lang en --enable-captcha geetest --yes </dev/null >/tmp/on.log 2>&1 && fail 'a provider without credentials was switched on'
"$cli" --lang en --enable-captcha altcha --yes </dev/null >/tmp/on.log 2>&1 || { cat /tmp/on.log; fail 'what is on already is not a failure'; }
[ "$(sha256sum "$settings/settings.sqlite")" = "$before" ] && [ "$(pid)" = "$running" ] || fail 'a refusal or a request for the present state changed something'
"$cli" --lang en --disable-captcha altcha --yes </dev/null >/tmp/off.log 2>&1 || { cat /tmp/off.log; fail 'switching off failed'; }
expect_asked image $url 'ALTCHA off'
"$cli" --lang en --restore-captcha --yes </dev/null >/tmp/back.log 2>&1 || { cat /tmp/back.log; fail 'taking it back failed'; }
expect_asked image,altcha $url 'back, in the original order'
running=$(pid)
"$cli" --lang en --restore-captcha </dev/null >/tmp/back.log 2>&1 && grep -q 'already been taken back' /tmp/back.log || { cat /tmp/back.log; fail 'a second restore'; }
[ "$(pid)" = "$running" ] || fail 'a second restore restarted the service'

step 'A temporary change ends by itself: running, restarted, or stopped at that time'
log=$(with_tty y "$cli" --lang zh --disable-captcha image --temporary 5 2>&1) || { echo "$log"; fail 'the temporary change failed'; }
sed 's/^/    | /' <<<"$log"
expect_confirmations 1 "$log" 'temporary change'
expect_asked altcha $url 'for a limited time'
"$cli" --lang en --enable-captcha image --yes </dev/null >/tmp/on.log 2>&1 && fail 'a second change on top of a temporary one'
altcha_sign_in $url "$password" "$EXT_DIR" || fail 'the CAPTCHA that is left does not let the administrator in'
# A restart neither ends nor prolongs it; this one also reads the nearer end.
change_ends "$settings" 25
admin systemctl restart electerm-web.service </dev/null
wait_status 401 $url/captcha-settings/
expect_asked altcha $url 'after a restart'
running=$(pid)
for _ in $(seq 40); do [ "$(change_state "$settings")" = 'expired expiry' ] && break; sleep 1; done
[ "$(change_state "$settings")" = 'expired expiry' ] || fail "the change is $(change_state "$settings")"
expect_asked image,altcha $url 'at its end'
[ "$(pid)" = "$running" ] || fail 'the end of a temporary change restarted the service'
"$cli" --lang en --disable-captcha altcha --temporary 5 --yes </dev/null >/tmp/off.log 2>&1 || { cat /tmp/off.log; fail 'the temporary change failed'; }
admin systemctl stop electerm-web.service </dev/null
change_ends "$settings" -1
log=$("$cli" --lang en --captcha-status </dev/null 2>&1) || true
grep -q 'not written back yet' <<<"$log" || { echo "$log"; fail 'an overdue change is not told'; }
admin systemctl start electerm-web.service </dev/null
wait_status 401 $url/captcha-settings/
expect_asked image,altcha $url 'started after its end'
pass 'five minutes, brought forward: ended by the service itself, without a restart, and before the first sign-in after a stop'

step 'Restart: only this service, CAPTCHA Plus verified afterwards'
log=$(with_tty y bash "$EXT_SRC/install.sh" source restart --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'restart failed'; }
expect_confirmations 1 "$log" 'restart'
grep -q 'CAPTCHA Plus is loaded' <<<"$log" || { echo "$log"; fail 'the restart was not verified'; }
clean_stops electerm-web.service 'settings, restore and restart'
host_alone electerm-web.service

step 'Status asks nothing'
log=$(with_tty '' bash "$EXT_SRC/install.sh" source status --host "$HOST_DIR" 2>&1) || { echo "$log"; fail 'status failed'; }
expect_confirmations 0 "$log" 'status'

step 'Uninstall removes registration and the service grant (one confirmation)'
# With a temporary change in force: nothing would end it without the extension.
"$cli" --lang en --disable-captcha altcha --temporary 60 --yes </dev/null >/tmp/off.log 2>&1 || { cat /tmp/off.log; fail 'the temporary change failed'; }
expect_asked image http://127.0.0.1:5577 'for an hour'
log=$(with_tty y bash "$EXT_SRC/install.sh" source uninstall --host "$HOST_DIR" --systemd electerm-web.service 2>&1) && { echo "$log"; fail 'y accepted instead of UNINSTALL'; }
[ -e "$HOST_DIR/config.js" ] || fail 'a cancelled uninstall changed the host'
with_tty UNINSTALL bash "$EXT_SRC/install.sh" source uninstall --host "$HOST_DIR" --systemd electerm-web.service >/tmp/uninstall.log 2>&1 || { cat /tmp/uninstall.log; fail 'uninstall failed'; }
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
[ -f "$settings/settings.key" ] && [ -f "$EXT_DIR/package.json" ] && [ -n "$(ls "$store")" ] || fail 'a standard uninstallation removed settings, files or backups'

step 'Complete uninstallation: everything of the extension, nothing of Electerm Web'
log=$(with_tty y bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || { echo "$log"; fail 'install over kept data failed'; }
[ "$(policy)" = image,altcha ] || fail "the kept settings hold $(policy), not the original sign-in CAPTCHAs"
expect_asked image,altcha http://127.0.0.1:5577 'installed again over kept data'
echo kept > "$HOME/electerm-data/marker"
env_before=$(sha256sum "$HOST_DIR/.env")
log=$(with_tty UNINSTALL bash "$EXT_SRC/install.sh" source uninstall --purge --host "$HOST_DIR" --systemd electerm-web.service 2>&1) && { echo "$log"; fail 'UNINSTALL accepted instead of PURGE'; }
# Uninstallation (5), Complete (2), the plan (PURGE), from the installed copy that deletes itself.
log=$(cd "$HOME" && ANSWER_MENU='5,2,' with_tty PURGE "$HOME/.local/bin/electerm-captcha" --no-color 2>&1) || { echo "$log"; fail 'complete uninstallation failed'; }
sed 's/^/    | /' <<<"$log"
expect_confirmations 1 "$log" 'complete uninstallation'
for path in "$EXT_DIR" "$settings" "$store" "$dropin" "$HOST_DIR/config.js" "$HOME/.local/bin/electerm-captcha"; do
  [ ! -e "$path" ] || { echo "$log"; fail "left behind: $path"; }
done
[ -z "$(find "$HOME" -maxdepth 1 -name 'electerm-web-captcha-plus-installed-backup-*')" ] || fail 'retired copies left behind'
# What the manager kept for its user: gone, except what this very run still
# used, and that is named.
state=$HOME/.local/state/electerm-captcha-plus
[ ! -e "$HOME/.config/electerm-captcha-plus" ] || fail 'the language choice was left behind'
[ ! -e "$state/installations.json" ] || fail 'the list of installations was left behind'
left=$(find "$state" -type f -name '*.log')
[ "$(wc -l <<<"$left")" = 1 ] || { echo "$left"; fail 'earlier logs were left behind'; }
grep -qF "$left" <<<"$log" && grep -q 'still in use; delete them yourself afterwards' <<<"$log" || { echo "$log"; fail 'the log that stays is not named'; }
[ "$(cat "$HOME/electerm-data/marker")" = kept ] && [ "$(sha256sum "$HOST_DIR/.env")" = "$env_before" ] || fail 'Electerm data or .env changed'
wait_status 200 http://127.0.0.1:5577/
expect_status 404 http://127.0.0.1:5577/captcha-settings/
pass 'the official service runs with its own data and password; nothing of the extension is left'
