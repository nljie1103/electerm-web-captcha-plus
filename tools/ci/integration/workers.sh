#!/usr/bin/env bash
# One site, two Electerm Web processes of the official host behind an ordinary
# Nginx upstream (round robin), on one settings directory.
#   both      both active: the host keeps sessions per process, so requests of a
#             signed-in browser are refused at random; CAPTCHA Plus notices and
#             says so in the terminal. Recorded, not repaired: the host's design
#   one       PLUS_SINGLE_ACTIVE=1: only one of them listens. Sign-in, second
#             step and limits work as with one process; a policy saved before a
#             takeover holds after it
#   takeover  after a kill, a clean stop and the loss of the shared directory
# Runs in the container of source scenarios.
set -euo pipefail
. /it/lib.sh
domain=ci.example.test
settings=$HOME/electerm-data/captcha-plus
second=electerm-second.service
port() { [ "$1" = electerm-web.service ] && echo 5577 || echo 5578; }
other() { [ "$1" = electerm-web.service ] && echo "$second" || echo electerm-web.service; }
listening() { curl -s -o /dev/null --max-time 2 --noproxy '*' "http://127.0.0.1:$(port "$1")/"; }
visit() { curl -s --max-time 10 --noproxy '*' --resolve "$domain:443:127.0.0.1" -H "Origin: https://$domain" -H 'Content-Type: application/json' "$@"; }
jar=$(mktemp)
sign_in() { # [further JSON fields]: prints the status, keeps the cookie
  : >"$jar"
  visit -o "$jar.body" -w '%{http_code}' -c "$jar" --data "{\"password\":\"$password\"${1:-}}" "https://$domain/api/login"
}
asked() { # <times>: how many of these requests the signed-in browser got
  local good=0
  for _ in $(seq "$1"); do [ "$(visit -o /dev/null -w '%{http_code}' -b "$jar" "https://$domain/api/get-constants")" != 200 ] || good=$((good + 1)); done
  echo "$good"
}
store() { node --input-type=module -e "const s=(await import('$EXT_DIR/settings/store.js')).openSecurityStore('$settings');$1;s.close()"; }
# active [seconds]: the unit that answers, when exactly one does
active() {
  local a b
  for _ in $(seq $((${1:-40} * 2))); do
    a='' b=''
    ! listening electerm-web.service || a=electerm-web.service
    ! listening "$second" || b=$second
    if { [ -n "$a" ] && [ -z "$b" ]; } || { [ -z "$a" ] && [ -n "$b" ]; }; then echo "$a$b"; return; fi
    sleep 0.5
  done
  fail "no single process answers (first: ${a:-no}, second: ${b:-no})"
}

step 'The official host twice, behind an upstream with both'
setup_host "https://$domain"
password=$(sed -n 's/^SERVER_PASS=//p' "$HOST_DIR/.env")
setup_tls_site "$domain"
log=$(with_tty y bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service 2>&1) || { echo "$log"; fail 'install failed'; }
sed 's/^Restart=.*/Restart=always\nRestartSec=1\nEnvironment=PORT=5578/' /etc/systemd/system/electerm-web.service | admin tee "/etc/systemd/system/$second" >/dev/null
site=$(site_path "$domain")
admin sed -i 's#proxy_pass http://127.0.0.1:5577;#proxy_pass http://electerm_workers;#' "$site" </dev/null
printf 'upstream electerm_workers { server 127.0.0.1:5577 max_fails=1 fail_timeout=1s; server 127.0.0.1:5578 max_fails=1 fail_timeout=1s; }\n' | admin tee /etc/nginx/conf.d/workers.conf >/dev/null
admin nginx -t -q </dev/null && admin systemctl reload nginx.service </dev/null
admin systemctl daemon-reload </dev/null
admin systemctl start "$second" </dev/null
wait_status 200 http://127.0.0.1:5578/ 60

step 'Both active: what the host does, and that it is noticed'
[ "$(sign_in)" = 200 ] || fail 'sign-in'
good=$(asked 20)
[ "$good" -gt 0 ] && [ "$good" -lt 20 ] || fail "$good of 20 requests of a signed-in browser were answered; the host may share sessions now"
pass "host: only $good of 20 requests of a signed-in browser were answered"
for _ in $(seq 60); do
  ! grep -q '"severalProcesses":true' "$settings/limits-status.json" 2>/dev/null || break
  sleep 2
done
out=$("$HOME/.local/bin/electerm-captcha" --lang zh --deployment 1 limits </dev/null 2>&1) || { echo "$out"; ls -la "$settings" "$HOME/.local/bin" || true; fail 'the limits command'; }
grep -q '有多个 Electerm Web 进程正在使用同一份设置' <<<"$out" || { echo "$out"; fail 'the terminal does not say it'; }
pass 'noticed within two minutes and named in the terminal'

step 'One at a time: PLUS_SINGLE_ACTIVE=1'
for unit in electerm-web.service "$second"; do
  admin mkdir -p "/etc/systemd/system/$unit.d" </dev/null
  printf '[Service]\nEnvironment=PLUS_SINGLE_ACTIVE=1\nRestart=always\nRestartSec=1\n' | admin tee "/etc/systemd/system/$unit.d/single-active.conf" >/dev/null
done
admin systemctl daemon-reload </dev/null
admin systemctl stop electerm-web.service "$second" </dev/null
admin systemctl start electerm-web.service "$second" </dev/null
now=$(active)
sleep 3
[ "$(active)" = "$now" ] && [ "$(systemctl is-active "$(other "$now")")" = active ] || fail 'the other one does not wait'
pass "$now answers; $(other "$now") runs and waits with its port closed"
[ "$(sign_in)" = 200 ] || fail 'sign-in'
good=$(asked 20)
[ "$good" = 20 ] || fail "only $good of 20 requests were answered"
pass 'a signed-in browser: 20 of 20 requests answered through the same upstream'
# The limit of two sign-ins a second counts once for the site.
for i in 1 2 3 4; do visit -o /dev/null -w '%{http_code}\n' --data '{"password":"x"}' "https://$domain/api/login" >"$jar.$i" & done
wait
[ "$(cat "$jar".[1-4] | grep -c 429)" -ge 1 ] || fail 'the limits are not one'
pass 'limits count once'

step 'Takeover after a kill: the policy saved meanwhile holds, old sessions do not'
secret=JBSWY3DPEHPK3PXPJBSWY3DPEHPK3PXP
store "s.save(s.read().revision,{ENABLE_TOTP:'1',TOTP_SECRET:'$secret'})"
begin=$(date +%s%3N)
# Dead without a goodbye, and not started again for now: systemd would bring it
# back, and then either of the two may be next.
admin systemctl kill -s KILL "$now" </dev/null
admin systemctl stop "$now" </dev/null
next=$(other "$now")
for _ in $(seq 120); do ! listening "$next" || break; sleep 0.25; done
took=$(($(date +%s%3N) - begin))
[ "$(active)" = "$next" ] || fail 'the other one did not take over'
[ "$took" -lt 20000 ] || fail "it took $took ms"
[ "$(asked 3)" = 0 ] || fail 'a session outlived its process'
sleep 2
[ "$(sign_in)" = 202 ] || fail "without the code: $(head -c 200 "$jar.body")"
id=$(node -p "JSON.parse(require('fs').readFileSync('$jar.body','utf8')).challengeId")
code=$(node --input-type=module -e "console.log((await import('$EXT_DIR/login/totp.js')).createTotp('$secret').generate())")
[ "$(sign_in ",\"challengeId\":\"$id\",\"totpCode\":\"$code\"")" = 200 ] || fail "the second step: $(head -c 200 "$jar.body")"
pass "$next took over after $took ms with the new policy; both steps of a sign-in reach it"
# Back again, it waits as a started service: its start check knows why the port
# is closed, and systemd does not restart it over and over.
admin systemctl start "$now" </dev/null
for _ in $(seq 30); do [ "$(systemctl is-active "$now")" != active ] || break; sleep 0.5; done
before=$(systemctl show -p NRestarts --value "$now")
sleep 5
[ "$(systemctl is-active "$now")" = active ] && [ "$(systemctl show -p NRestarts --value "$now")" = "$before" ] || fail "$now does not stay started while it waits"
pass "$now waits as a started service"

step 'Takeover after a clean stop'
begin=$(date +%s%3N)
admin systemctl stop "$next" </dev/null &
stopping=$!
for _ in $(seq 120); do ! listening "$now" || break; sleep 0.1; done
took=$(($(date +%s%3N) - begin))
wait "$stopping"
[ "$took" -lt 9000 ] || fail "it took $took ms"
admin systemctl start "$next" </dev/null
sleep 3
[ "$(active)" = "$now" ] || fail 'the one that was stopped took it back'
pass "$now took over after $took ms; the other one waits again"

step 'The shared directory cannot be used: nobody answers, and it recovers by itself'
rm "$settings/active-process.sqlite" && mkdir "$settings/active-process.sqlite"
for _ in $(seq 80); do listening "$now" || break; sleep 0.5; done
! listening "$now" && ! listening "$next" || fail 'a process goes on without its turn'
rmdir "$settings/active-process.sqlite"
now=$(active 40)
sleep 2
[ "$(sign_in)" = 202 ] || fail 'no sign-in after it came back'
pass "nobody signed in without the turn; $now answers again"
