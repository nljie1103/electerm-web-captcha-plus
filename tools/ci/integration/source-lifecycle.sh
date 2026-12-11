#!/usr/bin/env bash
# Real systemd + sudo: install with online-update authorization, verified
# upgrades with backup retention, rollback of a broken candidate, uninstall.
set -euo pipefail
. /it/lib.sh

step 'Host service'
admin_sudo
setup_host

step 'Install with online-update authorization (one explicit grant)'
log=$(with_tty y bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --online-update 2>&1) || { echo "$log"; fail 'install failed'; }
grep -q 'Online update: authorized and verified only stop/start' <<<"$log" || { echo "$log"; fail 'service grant not created'; }
[ "$(cat "$HOST_DIR/config.js" | head -1)" = '// Managed by Electerm Web CAPTCHA Plus; do not edit this generated file.' ] || fail 'host not registered'
wait_status 200 http://127.0.0.1:5577/
expect_status 401 http://127.0.0.1:5577/captcha-settings/
unit=$(systemctl list-units --plain --no-legend 'captcha-plus-update-*' | awk '{print $1}')
[ -n "$unit" ] && systemctl is-active --quiet "$unit" || fail 'updater unit not active'
pass "updater $unit active"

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

step 'Uninstall removes registration and the service grant'
admin_sudo
bash "$EXT_SRC/install.sh" source uninstall --host "$HOST_DIR" --systemd electerm-web.service >/tmp/uninstall.log 2>&1 || { cat /tmp/uninstall.log; fail 'uninstall failed'; }
[ ! -e "$HOST_DIR/config.js" ] || fail 'config.js still present'
wait_status 200 http://127.0.0.1:5577/
expect_status 404 http://127.0.0.1:5577/captcha-settings/
sudo -K
if sudo -n /usr/bin/systemctl stop electerm-web.service 2>/dev/null; then fail 'service grant still present'; fi
if systemctl is-active --quiet "$unit"; then fail 'updater still active'; fi
pass 'uninstalled; grant revoked; updater stopped'
