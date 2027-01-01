#!/usr/bin/env bash
# Two source deployments of one administrator that share a port: 127.0.0.1 and
# 127.0.0.2, each with a systemd service, a settings store and a domain on the
# same real Nginx. Runs after source-lifecycle, in a container of its own.
#   attribution   every view shows each with its own address and domains, also
#                 when one has no listener while systemd calls it running
#   selection     an empty name never means the directory somebody stands in
#   uninstall     one with a temporary CAPTCHA change is uninstalled only once
#                 that has ended for good; its settings are used again before and
#                 after the time it was due; the other one notices nothing
set -euo pipefail
. /it/lib.sh
second=$HOME/second/electerm-web
cli=$HOME/.local/bin/electerm-captcha
host() { [ "$1" = a ] && echo "$HOST_DIR" || echo "$second"; }
unit() { [ "$1" = a ] && echo electerm-web.service || echo electerm-second.service; }
data() { [ "$1" = a ] && echo "$HOME/electerm-data" || echo "$HOME/second/data"; }
address() { [ "$1" = a ] && echo 127.0.0.1 || echo 127.0.0.2; }
url() { echo "http://$(address "$1"):5577"; }
settings() { echo "$(data "$1")/captcha-plus"; }
extension() { echo "$(host "$1")-captcha-plus-installed"; }
store() { node --input-type=module -e "const s=(await import('$(extension "$1")/settings/store.js')).openSecurityStore('$(settings "$1")');$2;s.close()"; }
identity() { systemctl show -p MainPID,ExecMainStartTimestampMonotonic "$(unit "$1")" | tr '\n' ' '; }
seen() {
  identity "$1"
  store "$1" 'const {revision,value}=s.read();console.log(revision,(await import("node:crypto")).createHash("sha256").update(JSON.stringify(value)).digest("hex"),JSON.stringify(s.captchaChange()))'
  sha256sum "$(host "$1")/config.js" "$(host "$1")/.env" "$(settings "$1")/settings.key" "/etc/systemd/system/$(unit "$1").d/"*
}

step 'Two services on one port of two addresses'
setup_host
mkdir -p "$HOME/second/data" && chmod 700 "$HOME/second/data"
# Hard links: the two hosts share their unchanged files, not .env.
cp -al "$HOST_DIR" "$HOME/second/"
sed -i "s/^HOST=.*/HOST=127.0.0.2/; s#^DB_PATH=.*#DB_PATH=$HOME/second/data#; s/^SERVER_PASS=.*/SERVER_PASS=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')/" "$second/.env"
sed "s#$HOME/electerm-web#$second#g" /etc/systemd/system/electerm-web.service | admin tee /etc/systemd/system/electerm-second.service >/dev/null
host_alone electerm-second.service
admin systemctl enable --now electerm-second.service >/dev/null 2>&1 </dev/null
wait_status 200 "$(url b)/"
for x in a b; do
  with_tty y bash "$EXT_SRC/install.sh" source install --host "$(host $x)" --systemd "$(unit $x)" --online-update >/tmp/install-$x.log 2>&1 || { cat /tmp/install-$x.log; fail "install of $x failed"; }
  store $x "s.save(s.read().revision,{CAPTCHA_TYPE:'image,altcha'})"
  admin systemctl restart "$(unit $x)" </dev/null
  wait_status 401 "$(url $x)/captcha-settings/"
  expect_asked image,altcha "$(url $x)" "$x"
done
admin mkdir -p /etc/nginx/ssl </dev/null
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj '/CN=two.example.test' -keyout /tmp/two.key -out /tmp/two.crt 2>/dev/null
admin cp /tmp/two.key /tmp/two.crt /etc/nginx/ssl/ </dev/null
site() { # <name> <proxy_pass>
  printf 'server { listen 127.0.0.1:443 ssl; server_name %s; ssl_certificate /etc/nginx/ssl/two.crt; ssl_certificate_key /etc/nginx/ssl/two.key; location / { proxy_pass %s; proxy_set_header Host $host; } }\n' "$1" "$2"
}
{
  printf 'upstream second { server 127.0.0.2:5577; keepalive 4; }\n'
  site one.example.test http://127.0.0.1:5577
  site two.example.test http://127.0.0.2:5577
  site three.example.test http://second
} | admin tee /etc/nginx/conf.d/two.conf >/dev/null
admin nginx -t -q </dev/null && admin systemctl reload nginx.service </dev/null
for name in one two three; do wait_site "https://$name.example.test/captcha-settings/" -k --resolve "$name.example.test:443:127.0.0.1" >/dev/null 2>&1 || true; done
# control: which of them really answers behind each name, by its own password
behind() { curl -sk --noproxy '*' --resolve "$1:443:127.0.0.1" -o /dev/null -w '%{http_code}' "https://$1/captcha-settings/"; }
for name in one two three; do [ "$(behind "$name.example.test")" = 401 ] || fail "control: $name.example.test"; done
pass 'installed side by side; three HTTPS sites on the real Nginx'

# of <text> <a|b>: the part of `status` that is about one of them
of() { awk -v path="$(host "$2")" '/^== /{keep=index($0, path " ")>0} keep' <<<"$1"; }
shown() { # <text> <a|b> <what>
  local part domains
  part=$(of "$1" "$2")
  [ "$2" = a ] && domains='one\.example\.test' || domains='three\.example\.test, two\.example\.test'
  grep -qE "^  Domains +$domains\$" <<<"$part" || { echo "$1"; fail "$3: the domains of $2"; }
  grep -qE "^  Backend +$(address "$2"):5577( \(|\$)" <<<"$part" || { echo "$1"; fail "$3: the address of $2"; }
  ! grep -q "$(address "$([ "$2" = a ] && echo b || echo a)"):5577" <<<"$part" || { echo "$1"; fail "$3: $2 is shown with the other address"; }
}

step 'Every view: the own address and the own domains'
log=$("$cli" --lang en status </dev/null 2>&1) || { echo "$log"; fail 'status failed'; }
sed 's/^/    | /' <<<"$log"
for x in a b; do
  shown "$log" $x status
  ! grep -q '^  Backend.*(' <<<"$(of "$log" $x)" || fail "the process of $x is the administrator's own and was not looked at"
done
number() { "$cli" --lang en version </dev/null 2>&1 | sed -n "s|^ *\([0-9]*\)\. Source $(host "$1") .*|\1|p"; }
a=$(number a) b=$(number b)
for x in a b; do
  log=$(ANSWER_MENU="${!x},2,0,3,0,0" with_tty '' "$cli" --lang en --no-color 2>&1) || { echo "$log"; fail 'the menu failed'; }
  log=$(tr -d '\r' <<<"$log")
  [ $x = a ] && line="one.example.test · Source code · 127.0.0.1:5577 · electerm-web.service" || line="three.example.test and 1 more · Source code · 127.0.0.2:5577 · electerm-second.service"
  [ "$(grep -cF "Current deployment: $line" <<<"$log")" = 2 ] || { echo "$log"; fail "the submenus of $x"; }
  log=$(with_tty n "$cli" --lang en restart --deployment "${!x}" 2>&1) && { echo "$log"; fail 'n restarted it'; }
  grep -qF "Backend: $(address $x):5577" <<<"$log" && grep -qF "Affected service: $(unit $x)" <<<"$log" || { echo "$log"; fail "the plan for $x"; }
  grep -qF "Domains: $([ $x = a ] && echo one.example.test || echo 'three.example.test, two.example.test')" <<<"$log" || { echo "$log"; fail "the domains in the plan for $x"; }
done
# By an account that may not look into the service's process, and cannot use sudo.
admin useradd --create-home onlooker </dev/null
admin chmod o+x "$HOME" "$HOME/second" </dev/null
log=$(admin su onlooker -c "PATH=$PATH python3 -c \"
import sys; sys.path.insert(0, '/src/scripts')
from manager import listeners
print([s.address for s in listeners.sockets(5577)], listeners.judged(listeners.sockets(5577), {$(systemctl show -p MainPID --value electerm-second.service)}))\"" </dev/null)
grep -q "None" <<<"$log" && ! grep -q "True" <<<"$log" || { echo "$log"; fail 'control: another account sees the process'; }
pass 'status, chooser, submenus and plans, for both; what another account cannot see it does not claim'

step 'No listener although systemd calls it running; stopped; somebody else on its address'
other=$(identity a)
admin mkdir -p /etc/systemd/system/electerm-second.service.d </dev/null
# Without the check after the start, which would refuse exactly this.
printf '[Service]\nExecStartPost=\nExecStart=\nExecStart=%s\n' "$(command -v sleep) infinity" | admin tee /etc/systemd/system/electerm-second.service.d/99-ci-idle.conf >/dev/null
admin systemctl daemon-reload </dev/null
admin systemctl restart electerm-second.service </dev/null
[ "$(systemctl is-active electerm-second.service)" = active ] || fail 'control: the unit is not running'
log=$("$cli" --lang en status </dev/null 2>&1)
shown "$log" a 'b without a listener'; shown "$log" b 'b without a listener'
grep -q '(configured; nothing listens there now)' <<<"$(of "$log" b)" || { echo "$log"; fail 'the missing listener is not told'; }
grep -qE '^  Extension +Unknown, the service does not answer' <<<"$(of "$log" b)" || { echo "$log"; fail 'somebody else answered for b'; }
python3 -c 'import socket, time; s = socket.socket(); s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1); s.bind(("127.0.0.2", 5577)); s.listen(); time.sleep(600)' &
stranger=$!
sleep 1
log=$("$cli" --lang en status </dev/null 2>&1)
grep -q '(configured, but another program listens there)' <<<"$(of "$log" b)" || { echo "$log"; fail 'a stranger on the address is not told'; }
grep -q 'Domains .*unknown (another program listens on its address' <<<"$(of "$log" b)" || { echo "$log"; fail "the stranger's sites are shown for b"; }
shown "$log" a 'a stranger on the address of b'
kill $stranger
admin systemctl stop electerm-second.service </dev/null
log=$("$cli" --lang en status </dev/null 2>&1)
shown "$log" a 'b stopped'; shown "$log" b 'b stopped'
grep -q '(configured; the service is not running)' <<<"$(of "$log" b)" || { echo "$log"; fail 'the stopped service is not told'; }
admin rm /etc/systemd/system/electerm-second.service.d/99-ci-idle.conf </dev/null
admin systemctl daemon-reload </dev/null
admin systemctl start electerm-second.service </dev/null
wait_status 401 "$(url b)/captcha-settings/"
[ "$(identity a)" = "$other" ] || fail 'a was restarted'
pass 'neither its listener nor its domains come from the other one'

step 'An empty name is no choice, from inside a deployment'
before="$(seen a)$(seen b)"
unset_variable=
for command in status --captcha-status doctor '--restore-captcha --yes' 'restart --yes' '--disable-captcha image --yes' 'uninstall --yes'; do
  for value in "$unset_variable" '   '; do
    # shellcheck disable=SC2086
    (cd "$second" && "$cli" --lang en $command --deployment "$value" </dev/null) >/tmp/empty.log 2>&1 && { cat /tmp/empty.log; fail "$command accepted an empty name"; }
    grep -q -- '--deployment is empty' /tmp/empty.log || { cat /tmp/empty.log; fail "$command does not say why"; }
  done
done
(cd "$second" && bash "$EXT_SRC/install.sh" source uninstall --host "$unset_variable" --yes </dev/null) >/tmp/empty.log 2>&1 && fail 'the installer took the current directory'
(cd "$second" && "$cli" --lang en uninstall --deployment= </dev/null) >/tmp/empty.log 2>&1 && fail 'an empty name was accepted'
log=$(cd "$second" && ANSWER_MENU='m,,0' with_tty '' "$cli" --lang en --no-color 2>&1) || { echo "$log"; fail 'the menu failed'; }
grep -q 'No path was entered; no deployment is chosen' <<<"$log" && ! grep -q 'Terminal Management Center' <<<"$log" || { echo "$log"; fail 'an empty path chose a deployment'; }
[ "$(seen a)$(seen b)" = "$before" ] || fail 'a refused command changed something'
log=$(cd "$second" && "$cli" --lang en status --deployment . </dev/null 2>&1) && grep -qF "$second" <<<"$log" && ! grep -qF "$HOST_DIR " <<<"$log" || { echo "$log"; fail '"." does not mean this one'; }
pass 'refused before anything was read or changed; "." still means the directory'

step 'Tianai: one of them in a directory the panel resets, the other not'
# Only what a BaoTa server lists there is read. b has the choice and no Java,
# as a release that skipped Tianai there has left it.
admin mkdir -p /www/server/panel/class </dev/null
printf '%s\n' 'def files_set_mode():' "    data = [[\"$HOME/second\",\"\",\"www\",755,True]]" | admin tee /www/server/panel/class/jobs.py >/dev/null
mkdir -p "$(extension b)/.runtime"
touch "$(extension b)/.runtime/tianai-enabled"
unmoved() { seen a; seen b; find "$(extension b)" -printf '%p %m %u:%g %i\n' | sort; find "$HOME" -maxdepth 2 \( -name '*backup*' -o -name '.captcha-plus-*' \) | sort; }
impossible_tianai 'source in a directory the panel resets' "$(extension b)" unmoved "$EXT_SRC/install.sh" source --host "$(host b)" --systemd "$(unit b)"
log=$("$cli" --lang en status </dev/null 2>&1) || { echo "$log"; fail 'status failed'; }
grep -qE '^  Tianai Runtime: Not supported in this deployment directory; skipped, no repair needed$' <<<"$(of "$log" b)" || { of "$log" b; fail 'the state of b'; }
grep -qE '^  Tianai Runtime: Not installed' <<<"$(of "$log" a)" || { of "$log" a; fail 'the state of a'; }
# a: the runtime alone, for real. Nothing else of a, and nothing of b, moves.
alone() { unmoved; find "$(extension a)" -maxdepth 1 -not -path "$(extension a)" -not -name .runtime -printf '%p %i\n' | sort; }
before=$(alone)
log=$(with_tty y env CAPTCHA_PLUS_LANG=en bash "$EXT_SRC/install.sh" source install-tianai --host "$(host a)" --systemd "$(unit a)" 2>&1) || { echo "$log"; fail 'the runtime could not be installed'; }
grep -q '\[Done\] Tianai CAPTCHA runtime: installed, self-test passed' <<<"$log" && ! grep -qiE 'building the release|restarting' <<<"$log" || { echo "$log"; fail 'the result'; }
[ "$(alone)" = "$before" ] || { diff <(echo "$before") <(alone); fail 'more than the runtime of a changed'; }
rm -rf "$(extension a)/.runtime/jre/lib"
grep -qE '^  Tianai Runtime: Damaged or incomplete' <<<"$(of "$("$cli" --lang en status </dev/null 2>&1)" a)" || fail 'control: real damage is not shown'
log=$(with_tty y env CAPTCHA_PLUS_LANG=en bash "$EXT_SRC/install.sh" source install-tianai --host "$(host a)" --systemd "$(unit a)" 2>&1) || { echo "$log"; fail 'the runtime could not be repaired'; }
grep -qE '^  Tianai Runtime: Installed' <<<"$(of "$("$cli" --lang en status </dev/null 2>&1)" a)" || fail 'the repaired runtime is not shown as installed'
[ "$(alone)" = "$before" ] || { diff <(echo "$before") <(alone); fail 'a repair changed more than the runtime'; }
store a "s.save(s.read().revision,{CAPTCHA_TYPE:'image,tianai'})"
admin systemctl restart "$(unit a)" </dev/null
wait_status 401 "$(url a)/captcha-settings/"
expect_asked image,tianai "$(url a)" 'a with the runtime installed alone'
damaged_service 'source' "$(extension a)" unmoved "$EXT_SRC/install.sh" source --host "$(host a)" --systemd "$(unit a)"
log=$("$cli" --lang en doctor --deployment "$a" </dev/null 2>&1 || true)
grep -qi 'the checksum of the Tianai service file is empty or malformed' <<<"$log" && grep -q 'electerm-captcha repair' <<<"$log" && ! grep -q Traceback <<<"$log" || { echo "$log"; fail 'the health check does not name the damaged part'; }
grep -qE '^  Tianai Runtime: Service file damaged or missing; the same release must be installed again' <<<"$(of "$("$cli" --lang en status </dev/null 2>&1)" a)" || fail 'the status does not name the damaged part'
mine_b=$(seen b)
with_tty y env CAPTCHA_PLUS_LANG=en bash "$EXT_SRC/install.sh" source upgrade --host "$(host a)" --systemd "$(unit a)" >/tmp/again.log 2>&1 || { cat /tmp/again.log; fail 'the same release could not be installed again'; }
grep -q '\[Kept\] Tianai CAPTCHA runtime: installed, self-test passed' /tmp/again.log || { cat /tmp/again.log; fail 'the Java runtime was not kept'; }
recovered_service 'source' "$(extension a)"
[ "$(seen b)" = "$mine_b" ] || fail 'the recovery of a touched b'
wait_status 401 "$(url a)/captcha-settings/"
expect_asked image,tianai "$(url a)" 'a after the recovery'
store a "s.save(s.read().revision,{CAPTCHA_TYPE:'image,altcha'})"
admin systemctl restart "$(unit a)" </dev/null
wait_status 401 "$(url a)/captcha-settings/"
with_tty y bash "$EXT_SRC/install.sh" source remove-tianai --host "$(host a)" --systemd "$(unit a)" >/tmp/remove.log 2>&1 || { cat /tmp/remove.log; fail 'the runtime could not be removed'; }
rm -rf "$(extension b)/.runtime"
admin rm -r /www </dev/null
pass 'a: installed, damaged and repaired alone, no restart; b: refused each time, untouched'

step 'Uninstalling during a temporary change that cannot be ended'
"$cli" --lang en --disable-captcha image --temporary 5 --deployment "$b" --yes </dev/null >/tmp/off.log 2>&1 || { cat /tmp/off.log; fail 'the temporary change failed'; }
due=$(( $(date +%s) + 300 ))
expect_asked altcha "$(url b)" 'b for five minutes'
other=$(seen a) mine=$(seen b)
stopped_safely() { # <what>
  "$cli" --lang en uninstall --deployment "$b" --yes </dev/null >/tmp/uninstall.log 2>&1 && { cat /tmp/uninstall.log; fail "$1: reported as done"; }
  sed 's/^/    | /' /tmp/uninstall.log | sed -n '/== Result/,$p'
  grep -q '\[Failed\] The operation did not complete' /tmp/uninstall.log && grep -q 'nothing was uninstalled' /tmp/uninstall.log || { cat /tmp/uninstall.log; fail "$1: the result"; }
  ! grep -qE 'All requested operations completed|before anybody can sign in|unregistered' /tmp/uninstall.log || { cat /tmp/uninstall.log; fail "$1: contradicts itself"; }
  [ -e "$(host b)/config.js" ] && [ -x "$cli" ] || fail "$1: something was removed"
}
# The database refuses every write, as on a full or read-only disk.
python3 -c "
import sqlite3
db = sqlite3.connect('$(settings b)/settings.sqlite', timeout=10)
db.execute(\"CREATE TRIGGER ci_refuse BEFORE UPDATE ON captcha_changes BEGIN SELECT RAISE(ABORT, 'integration test'); END\"); db.commit()"
stopped_safely 'a refused write'
expect_asked altcha "$(url b)" 'still the temporary choice'
[ "$(change_state "$(settings b)")" = 'active -' ] || fail "the change is $(change_state "$(settings b)")"
python3 -c "
import sqlite3
db = sqlite3.connect('$(settings b)/settings.sqlite', timeout=10); db.execute('DROP TRIGGER ci_refuse'); db.commit()"
# Nobody can tell what is in force.
mv "$(settings b)/settings.key" /tmp/b.key
head -c 32 /dev/urandom >"$(settings b)/settings.key" && chmod 600 "$(settings b)/settings.key"
stopped_safely 'unreadable settings'
mv /tmp/b.key "$(settings b)/settings.key"
[ "$(seen b)" = "$mine" ] || { diff <(echo "$mine") <(seen b); fail 'a stopped uninstallation changed b'; }
[ "$(seen a)" = "$other" ] || fail 'a stopped uninstallation changed a'
pass 'stopped with an error both times; service, settings, registration, command and the other deployment as before'

step 'The same uninstallation once it can: ended for good, used again before and after the time'
with_tty UNINSTALL "$cli" --lang en uninstall --deployment "$b" >/tmp/uninstall.log 2>&1 || { cat /tmp/uninstall.log; fail 'uninstall failed'; }
sed 's/^/    | /' /tmp/uninstall.log
grep -q 'Temporary CAPTCHA change: ended, and read back' /tmp/uninstall.log && grep -q 'All requested operations completed' /tmp/uninstall.log || fail 'the result'
[ "$(change_state "$(settings b)")" = 'restored deployer' ] || fail "the change is $(change_state "$(settings b)")"
wait_status 200 "$(url b)/"
expect_status 404 "$(url b)/captcha-settings/"
[ "$(seen a)" = "$other" ] || { diff <(echo "$other") <(seen a); fail 'the uninstallation of b touched a'; }
with_tty y bash "$EXT_SRC/install.sh" source install --host "$(host b)" --systemd "$(unit b)" >/tmp/install-b.log 2>&1 || { cat /tmp/install-b.log; fail 'installing again failed'; }
wait_status 401 "$(url b)/captcha-settings/"
[ "$(date +%s)" -lt "$due" ] || fail 'too late to look before the time it was due'
expect_asked image,altcha "$(url b)" "installed again $(( due - $(date +%s) )) s before the time it was due"
running=$(identity b)
while [ "$(date +%s)" -lt "$(( due + 5 ))" ]; do sleep 3; done
expect_asked image,altcha "$(url b)" 'after that time'
[ "$(identity b)" = "$running" ] || fail 'the service was restarted'
[ "$("$cli" --lang en --captcha-status --deployment "$b" </dev/null 2>&1 | grep -c 'Temporary change: .*ends')" = 0 ] || fail 'a temporary change is left over'

step 'The other way round: a uninstalled while b works'
other=$(seen b)
"$cli" --lang en --disable-captcha altcha --temporary 60 --deployment "$a" --yes </dev/null >/tmp/off.log 2>&1 || { cat /tmp/off.log; fail 'the temporary change failed'; }
with_tty UNINSTALL "$cli" --lang en uninstall --deployment "$a" >/tmp/uninstall.log 2>&1 || { cat /tmp/uninstall.log; fail 'uninstall failed'; }
[ "$(change_state "$(settings a)")" = 'restored deployer' ] || fail "the change of a is $(change_state "$(settings a)")"
[ "$(seen b)" = "$other" ] || { diff <(echo "$other") <(seen b); fail 'the uninstallation of a touched b'; }
[ -x "$cli" ] || fail 'the management command is gone'
# Its check after each start asks b itself: a answers without CAPTCHA Plus now.
expect_status 404 "$(url a)/captcha-settings/"
log=$(with_tty y "$cli" --lang en restart 2>&1) || { echo "$log"; admin journalctl --no-pager -n 40 -u electerm-second.service </dev/null; fail 'b cannot be managed next to a without CAPTCHA Plus'; }
admin systemctl stop electerm-web.service </dev/null
log=$(with_tty y "$cli" --lang en restart 2>&1) || { echo "$log"; admin journalctl --no-pager -n 40 -u electerm-second.service </dev/null; fail 'b cannot be managed alone'; }
pass 'b keeps process, settings, key, guard and command'
