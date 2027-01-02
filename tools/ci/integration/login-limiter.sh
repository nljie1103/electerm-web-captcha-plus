#!/usr/bin/env bash
# F21 evidence: the official host's own login-failure backoff
# (src/app/lib/browser-auth.js, keyed on req.socket.remoteAddress), observed
# with real systemd, Nginx and the official host, and the separate budget
# CAPTCHA Plus keeps per verified visitor (login/visitor-budget.js). The
# scenario records the behaviour docs/install.md describes, so a host change
# shows up here.
#   direct    without a proxy, clients on different addresses have separate
#             budgets
#   proxied   behind Nginx every client reaches the host from 127.0.0.1 and
#             shares one budget: failures from one client hold everyone, even
#             with the right password; one request a minute keeps the 60 s
#             backoff armed; restarting the service clears it
#   unproved  CAPTCHA Plus before the proxy repair: nobody can tell visitors
#             apart, so they keep sharing the host's budget
#   captcha   after the repair each visitor waits for his own failures, wrong
#             password or refused CAPTCHA, while another visitor and the
#             allowlisted administrator sign in; a made-up address header
#             changes nothing
#   limits    CAPTCHA Plus's own per-client sign-in limit (v0.12.0) answers
#             429 with Retry-After for the real client behind the proxy,
#             while another client is not affected
# Clients are told apart by their source address on the loopback network
# (127.0.0.2 attacker, 127.0.0.3 user, 127.0.0.4 allowlisted administrator).
set -euo pipefail
. /it/lib.sh
domain=ci.example.test
settings=$HOME/electerm-data/captcha-plus

# login <client> <direct|proxied> <password>: one sign-in attempt; prints
# "<status> <retry-after>".
login() {
  local url=https://$domain/api/login args=(--resolve "$domain:443:127.0.0.1")
  [ "$2" = direct ] && url=http://127.0.0.1:5577/api/login args=()
  curl -s -o /dev/null -D - --max-time 10 --noproxy '*' --interface "$1" "${args[@]}" \
    -H "Origin: https://$domain" -H 'Content-Type: application/json' \
    --data "$(node -e 'console.log(JSON.stringify({password: process.argv[1]}))' "$3")" "$url" \
    | awk 'NR==1{s=$2} tolower($1)=="retry-after:"{r=$2} END{gsub(/\r/,"",r); print s, (r==""?0:r)}'
}
# expect <status> <client> <mode> <password> <what>
expect() {
  local got
  got=$(login "$2" "$3" "$4")
  [ "${got%% *}" = "$1" ] || fail "$5: got ${got%% *}, expected $1"
}
# fail_until_backoff <client> <mode>: wrong passwords until the host answers
# 429; prints how many attempts it took.
fail_until_backoff() {
  local n=0 got
  while :; do
    got=$(login "$1" "$2" wrong)
    n=$((n + 1))
    [ "${got%% *}" = 429 ] && { echo "$n"; return; }
    [ "${got%% *}" = 401 ] || fail "unexpected status ${got%% *}"
    [ "$n" -lt 20 ] || fail 'no backoff after 20 failures'
  done
}
restart_host() {
  admin systemctl restart electerm-web.service
  wait_status 200 http://127.0.0.1:5577/ 60
}

step 'Official host behind a local Nginx TLS site, no extension'
setup_host "https://$domain"
setup_tls_site "$domain"
password=$(sed -n 's/^SERVER_PASS=//p' "$HOST_DIR/.env")
expect 200 127.0.0.3 proxied "$password" 'baseline sign-in'
pass 'the right password signs in'

step 'Direct: separate budgets per client address'
n=$(fail_until_backoff 127.0.0.2 direct)
[ "$n" = 6 ] || fail "backoff after $n attempts, expected the 6th (5 failures)"
expect 401 127.0.0.3 direct wrong 'another address after the first one is held'
pass 'five failures hold only their own address'

step 'Proxied: every client shares the proxy address'
restart_host
for _ in 1 2 3 4 5; do expect 401 127.0.0.2 proxied wrong 'attacker failure'; done
expect 429 127.0.0.3 proxied "$password" 'another client, right password'
pass 'five failures from one client hold another client with the right password'
# Reach the 60 s ceiling (backoff 1, 2, 4, 8, 16, 32 s), one failure each time.
retry=0
while [ "$retry" -lt 60 ]; do
  got=$(login 127.0.0.2 proxied wrong)
  case ${got%% *} in
    429) sleep "${got##* }"; continue ;;
    401) ;;
    *) fail "unexpected status ${got%% *}" ;;
  esac
  got=$(login 127.0.0.3 proxied "$password")
  [ "${got%% *}" = 429 ] || fail "user signed in during the backoff: $got"
  retry=${got##* }
done
pass "backoff reached ${retry} s for every client"
sleep 61
expect 401 127.0.0.2 proxied wrong 'one attacker request after the backoff'
got=$(login 127.0.0.3 proxied "$password")
[ "$got" = '429 60' ] || fail "user after one more failure: $got, expected 429 60"
pass 'one failure a minute keeps every client held for another 60 s'
restart_host
expect 200 127.0.0.3 proxied "$password" 'after a restart'
pass 'restarting the service clears the backoff'

step 'CAPTCHA Plus: installed, trusted client IP, image CAPTCHA, allowlist'
log=$(with_tty y bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service --web-repair 2>&1) || { echo "$log"; fail 'install failed'; }
expect_confirmations 1 "$log" 'install'
wait_capability

step 'CAPTCHA Plus before the repair: visitors are not proved, one budget'
restart_host
for _ in 1 2 3 4 5; do expect 401 127.0.0.2 proxied wrong 'attacker failure'; sleep 0.6; done
expect 429 127.0.0.3 proxied "$password" 'another client, not told apart'
pass 'without a verified address every client still shares one budget'
restart_host

step 'CAPTCHA Plus: trusted client IP, image CAPTCHA, allowlist'
enqueue_repair
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "repair job: $result"; }
grep -qx 'PLUS_LOGIN_IP_SOURCE=trusted-proxy' "$HOST_DIR/.env" || fail 'trusted client IP not configured'
node --input-type=module -e "
const { openSecurityStore } = await import('$EXT_DIR/settings/store.js')
const store = openSecurityStore('$settings')
try { store.save(store.read().revision, { CAPTCHA_TYPE: 'image', ENABLE_IP_WHITELIST: '1', IP_WHITELIST: '127.0.0.4' }) } finally { store.close() }"
restart_host
expect 401 127.0.0.3 proxied "$password" 'right password without a CAPTCHA'
expect 200 127.0.0.4 proxied "$password" 'allowlisted administrator'
pass 'CAPTCHA required; the allowlisted address signs in with the password alone'

step 'CAPTCHA Plus: each verified visitor waits for his own failures'
# only_attacker_waits <what>: after five failures of 127.0.0.2.
only_attacker_waits() {
  local got
  got=$(login 127.0.0.2 proxied "$password")
  [ "${got%% *}" = 429 ] && [ "${got##* }" -ge 1 ] || fail "$1: the client that failed got $got, expected 429 and a wait"
  expect 200 127.0.0.4 proxied "$password" "$1: allowlisted administrator"
  expect 401 127.0.0.3 proxied "$password" "$1: another client, refused for its missing CAPTCHA only"
}
restart_host
# 0.6 s apart: CAPTCHA Plus allows 2 sign-in attempts a second per client
# (RL_IP_LOGIN_PER_SECOND), checked in the next step.
for _ in 1 2 3 4 5; do expect 401 127.0.0.2 proxied "$password" 'right password, no CAPTCHA'; sleep 0.6; done
only_attacker_waits 'CAPTCHA-stage rejections'
pass 'five CAPTCHA-stage rejections hold only the client that sent them'
node --input-type=module -e "
const { openSecurityStore } = await import('$EXT_DIR/settings/store.js')
const store = openSecurityStore('$settings')
try { store.save(store.read().revision, { CAPTCHA_TYPE: 'none' }) } finally { store.close() }"
restart_host
for _ in 1 2 3 4 5; do expect 401 127.0.0.2 proxied wrong 'wrong password'; sleep 0.6; done
got=$(login 127.0.0.2 proxied "$password")
[ "${got%% *}" = 429 ] || fail "the client that failed got $got with the right password, expected 429"
expect 200 127.0.0.3 proxied "$password" 'another client, right password'
expect 200 127.0.0.4 proxied "$password" 'allowlisted administrator'
# Three more failures, each after its wait: 8 s now, so the next question comes
# before they are over.
for _ in 1 2 3; do
  while got=$(login 127.0.0.2 proxied wrong); [ "${got%% *}" = 429 ]; do sleep "${got##* }"; done
  [ "${got%% *}" = 401 ] || fail "a wrong password after the wait got $got, expected 401"
done
# A visitor cannot choose whom the failures count for.
got=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 --noproxy '*' --interface 127.0.0.2 --resolve "$domain:443:127.0.0.1" \
  -H "Origin: https://$domain" -H 'Content-Type: application/json' -H 'X-Electerm-Client-IP: 127.0.0.9' -H 'X-Forwarded-For: 127.0.0.9' \
  --data '{"password":"wrong"}' "https://$domain/api/login")
[ "$got" = 429 ] || fail "a made-up address header got $got, expected 429"
pass 'wrong passwords hold only the client that sent them'
grep -q '"mode":"per-visitor"' "$settings/limits-status.json" || fail 'the status does not name separate budgets'
node --input-type=module -e "
const { openSecurityStore } = await import('$EXT_DIR/settings/store.js')
const store = openSecurityStore('$settings')
try { store.save(store.read().revision, { CAPTCHA_TYPE: 'image' }) } finally { store.close() }"

step 'CAPTCHA Plus: its own per-client sign-in limit behind the proxy'
restart_host
# Three attempts from one client at the same moment (the default limit is two
# a second and two at a time per client): CAPTCHA Plus refuses at least one
# itself, with 429, Retry-After and its own error, before the password. Four
# failures in all stay below the host's own backoff of five.
body=$(node -e 'console.log(JSON.stringify({password: process.argv[1]}))' "$password")
burst=$(mktemp -d)
for i in 1 2 3; do
  curl -s -o "$burst/$i.body" -D "$burst/$i.head" --max-time 10 --noproxy '*' --interface 127.0.0.2 \
    --resolve "$domain:443:127.0.0.1" -H "Origin: https://$domain" -H 'Content-Type: application/json' \
    --data "$body" "https://$domain/api/login" &
done
wait
limited=0
for i in 1 2 3; do
  status=$(awk 'NR==1{print $2}' "$burst/$i.head")
  retry=$(awk 'tolower($1)=="retry-after:"{gsub(/\r/,"",$2); print $2}' "$burst/$i.head")
  case $status in
    401) ;;
    429)
      grep -q '"error":"rate-limited"' "$burst/$i.body" || fail "attempt $i: 429 without the extension's error: $(head -c 200 "$burst/$i.body")"
      [ "${retry:-0}" -ge 1 ] || fail "attempt $i: 429 without Retry-After"
      limited=$((limited + 1)) ;;
    *) fail "attempt $i: unexpected status $status" ;;
  esac
done
rm -rf "$burst"
[ "$limited" -ge 1 ] || fail 'three simultaneous attempts from one client were all admitted'
expect 401 127.0.0.3 proxied "$password" 'another client in the same second'
pass "the real client is limited with Retry-After ($limited of 3 refused); another client is not"
restart_host
