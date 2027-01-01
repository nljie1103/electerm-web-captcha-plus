#!/usr/bin/env bash
# Two Compose deployments side by side on a root-administered Docker host, both
# with CAPTCHA Plus, both listening on port 5577 inside their containers and
# published on one port of the host, on 127.0.0.1 and 127.0.0.2.
# Runs like docker-host.sh.
#   choose    one list, one numbering, by number at a terminal, by path in a
#             script, never guessed; the domains Nginx really serves
#   attribute each address and domain to the one it belongs to, also when that
#             one is stopped, and to a container on the host's own network
#   change    a CAPTCHA change concerns one of them; a temporary one outlives
#             its container and ends by itself, also with the real five minutes
#   remove    either one uninstalled, and completely, while the other keeps
#             its container, settings, agent, permissions, backups and command
set -euo pipefail
. /it/lib.sh
: "${WORK:?}" "${ELECTERM_WEB_TAG:?}"
cli=/usr/local/bin/electerm-captcha
declare -A port project container
free_port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
port[a]=$(free_port) port[b]=${port[a]}
address() { [ "$1" = a ] && echo 127.0.0.1 || echo 127.0.0.2; }
for x in a b; do
  project[$x]=captcha-plus-two-$x-$$
done
file() { echo "$WORK/$1/compose.yaml"; }
home() { echo "$WORK/$1/.captcha-plus-electerm-web"; }
url() { echo "http://$(address "$1"):${port[$1]}"; }
dc() { docker compose -f "$(file "$1")" -p "${project[$1]}" "${@:2}"; }
cleanup() {
  docker rm -f "captcha-plus-two-host-$$" >/dev/null 2>&1 || true
  systemctl list-units --all --plain --no-legend 'captcha-plus-agent-*' 2>/dev/null | awk '{print $1}' | xargs -r systemctl disable --now >/dev/null 2>&1 || true
  for x in a b; do dc "$x" down --volumes --remove-orphans >/dev/null 2>&1 || true; done
}
trap cleanup EXIT
git config --global --add safe.directory '*'
certs=/www/server/panel/vhost/cert/two
mkdir -p "$certs"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj '/CN=two.example.test' -keyout "$certs/site.key" -out "$certs/site.crt" 2>/dev/null
site() {
  printf 'server { listen 127.0.0.1:443 ssl; server_name %s; ssl_certificate %s; ssl_certificate_key %s; location / { proxy_pass %s; proxy_set_header Host $host; } }\n' \
    "$1" "$certs/site.crt" "$certs/site.key" "$(url "$2")" >"/www/server/panel/vhost/nginx/$1.conf"
}

step 'Two deployments: the same image, service name and container port'
for x in a b; do
  mkdir -p "$WORK/$x"
  cat >"$(file $x)" <<YAML
name: ${project[$x]}
services:
  electerm-web:
    image: zxdong262/electerm-web:$ELECTERM_WEB_TAG
    init: true
    restart: unless-stopped
    ports:
      - "$(address $x):${port[$x]}:5577"
    environment:
      HOST: "0.0.0.0"
      ENABLE_AUTH: "1"
      SERVER_PASS: "$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
      DB_PATH: /home/electerm/data
      CAPTCHA_TYPE: image,altcha
    volumes:
      - data:/home/electerm/data
volumes:
  data:
YAML
  dc $x up -d --quiet-pull >/dev/null 2>&1
  bash /src/install.sh docker install --compose-file "$(file $x)" --online-update --yes >"$WORK/install-$x.log" 2>&1 || { cat "$WORK/install-$x.log"; fail "install of $x failed"; }
  wait_status 401 "$(url $x)/captcha-settings/" 120
done
site one.example.test a
site two.example.test a
site three.example.test b
nginx -t -q 2>/dev/null && systemctl reload nginx.service
settings() { docker inspect --format '{{range .Mounts}}{{if eq .Destination "/home/electerm/data"}}{{.Source}}{{end}}{{end}}' "$(dc "$1" ps -a -q electerm-web)" | sed 's:$:/captcha-plus:'; }
module() { dc "$1" exec -T electerm-web node --input-type=module -e "const s=(await import('/opt/electerm-captcha-plus/settings/store.js')).openSecurityStore('/home/electerm/data/captcha-plus');$2;s.close()"; }
save() { module "$1" "s.save(s.read().revision,$2)"; dc "$1" restart -t 20 electerm-web >/dev/null 2>&1; wait_status 401 "$(url "$1")/captcha-settings/" 120; }
# Everything of a deployment that an operation on the other one must leave alone.
seen() {
  local id
  id=$(dc "$1" ps -q electerm-web)
  docker inspect --format '{{.Id}} {{.State.StartedAt}} {{.RestartCount}}' "$id"
  module "$1" 'const {revision,value}=s.read();console.log(revision,(await import("node:crypto")).createHash("sha256").update(JSON.stringify(value)).digest("hex"),s.recoveryCount())'
  sha256sum "$(file "$1")" "$(settings "$1")/settings.key"
  (cd "$(home "$1")" && find backups extension/package.json agent -type f ! -name '*.lock' -exec sha256sum {} + | sort)
  systemctl list-units --plain --no-legend 'captcha-plus-agent-*' | awk '{print $1, $3}' | while read -r unit state; do ! grep -q "$(file "$1")" "/etc/systemd/system/$unit" || echo "$unit $state"; done
}
for x in a b; do save $x "{CAPTCHA_TYPE:'image,altcha'}"; container[$x]=$(dc $x ps -q electerm-web); done
pass 'both run with CAPTCHA Plus and a host agent of their own'

step 'One list with what tells them apart'
log=$("$cli" --lang zh status </dev/null 2>&1) || { echo "$log"; fail 'status failed'; }
sed 's/^/    | /' <<<"$log"
of() { awk -v path="$(file "$2")" '/^== /{keep=index($0, path " ")>0} keep' <<<"$1"; }
shown() { # <text of status> <a|b> <what>
  local part domains
  part=$(of "$1" "$2")
  [ "$2" = a ] && domains='one.example.test、two.example.test' || domains='three.example.test'
  grep -q "^  当前域名 *$domains\$" <<<"$part" || { echo "$1"; fail "$3: the domains of $2"; }
  grep -qE "^  后端地址 *$(address "$2"):${port[$2]}(（|\$)" <<<"$part" || { echo "$1"; fail "$3: the address of $2"; }
  ! grep -q "$(address "$([ "$2" = a ] && echo b || echo a)"):" <<<"$part" || { echo "$1"; fail "$3: $2 is shown with the other address"; }
}
for x in a b; do shown "$log" $x 'both running'; done
number() { "$cli" --lang en version </dev/null 2>&1 | sed -n "s|^ *\([0-9]*\)\. Docker Compose $(file "$1") .*|\1|p"; }
a=$(number a) b=$(number b)
[ -n "$a" ] && [ -n "$b" ] && [ "$a" != "$b" ] || fail "numbers: $a, $b"
grep -q "^== $a\. Docker Compose $(file a)" <<<"$log" && grep -q "^== $b\. Docker Compose $(file b)" <<<"$log" || fail 'status and version number them differently'
for command in 'restart --yes' 'doctor' '--disable-captcha image --yes' 'uninstall --yes'; do
  # shellcheck disable=SC2086
  "$cli" --lang en $command </dev/null >"$WORK/refused.log" 2>&1 && { cat "$WORK/refused.log"; fail "$command picked one by itself"; }
  grep -q 'name one with --deployment' "$WORK/refused.log" || { cat "$WORK/refused.log"; fail "$command does not say what is missing"; }
done
for x in a b; do [ "$(dc $x ps -q electerm-web)" = "${container[$x]}" ] || fail 'a refused command changed a container'; done
pass 'told apart by domain and address; nothing is guessed'

step 'One stopped; one on the network of the host itself'
dc b stop -t 20 electerm-web >/dev/null 2>&1
log=$("$cli" --lang zh status </dev/null 2>&1)
shown "$log" a 'b stopped'; shown "$log" b 'b stopped'
grep -q '已配置，服务未运行' <<<"$(of "$log" b)" || { echo "$log"; fail 'the stopped container is not told'; }
image=zxdong262/electerm-web:$ELECTERM_WEB_TAG
docker run -d --name "captcha-plus-two-host-$$" --network host -e HOST=127.0.0.3 -e PORT="${port[a]}" -e ENABLE_AUTH=1 -e SERVER_PASS="$(head -c 18 /dev/urandom | base64)" -e DB_PATH=/home/electerm/data "$image" >/dev/null
wait_status 200 "http://127.0.0.3:${port[a]}/" 60
site four.example.test a
sed -i "s#proxy_pass [^;]*;#proxy_pass http://127.0.0.3:${port[a]};#" /www/server/panel/vhost/nginx/four.example.test.conf
nginx -t -q 2>/dev/null && systemctl reload nginx.service
sleep 1
log=$("$cli" --lang zh status </dev/null 2>&1)
sed 's/^/    | /' <<<"$log"
shown "$log" a 'a third one on the host network'; shown "$log" b 'a third one on the host network'
part=$(awk -v name="captcha-plus-two-host-$$" '/^== /{keep=index($0, name)>0} keep' <<<"$log")
grep -q '^  当前域名 *four.example.test$' <<<"$part" && grep -q "^  后端地址 *127.0.0.3:${port[a]}（按配置的地址识别" <<<"$part" || fail 'the container on the host network'
docker rm -f "captcha-plus-two-host-$$" >/dev/null
rm /www/server/panel/vhost/nginx/four.example.test.conf
nginx -t -q 2>/dev/null && systemctl reload nginx.service
dc b start electerm-web >/dev/null 2>&1
wait_status 401 "$(url b)/captcha-settings/" 120
container[b]=$(dc b ps -q electerm-web)
pass 'three on one port: each address and domain with its own deployment'

step 'An empty name is no choice, from inside a deployment'
before="$(seen a)$(seen b)"
unset_variable=
for command in 'restart --yes' status --captcha-status '--restore-captcha --yes' 'uninstall --yes'; do
  # shellcheck disable=SC2086
  (cd "$(dirname "$(file b)")" && "$cli" --lang en $command --deployment "$unset_variable" </dev/null) >"$WORK/refused.log" 2>&1 && { cat "$WORK/refused.log"; fail "$command accepted an empty name"; }
  grep -q -- '--deployment is empty' "$WORK/refused.log" || { cat "$WORK/refused.log"; fail "$command does not say why"; }
done
(cd "$(dirname "$(file b)")" && bash /src/install.sh docker uninstall --compose-file "$unset_variable" --yes </dev/null) >"$WORK/refused.log" 2>&1 && fail 'the installer took the current directory'
[ "$(seen a)$(seen b)" = "$before" ] || fail 'a refused command changed something'
pass 'refused; nothing changed'

step 'By number at a terminal, and one confirmation'
other=$(seen a)
log=$(ANSWER_PY=/it/answer.py ANSWER_MENU="$b" with_tty y "$cli" --lang en --disable-captcha image --temporary 5 2>&1) || { echo "$log"; fail 'the temporary change failed'; }
real_begin=$(date +%s)
sed 's/^/    | /' <<<"$log"
expect_confirmations 1 "$log" 'a change of the chosen deployment'
[ "$(grep -c '^== Choose a deployment ==' <<<"$(tr -d '\r' <<<"$log")")" = 1 ] || fail 'asked more than once which one'
grep -q "Backend: 127.0.0.2:${port[b]}" <<<"$log" && ! grep -q 'one.example.test.*Affected' <<<"$log" || fail 'the plan names another deployment'
expect_asked altcha "$(url b)" 'B for a limited time'
expect_asked image,altcha "$(url a)" 'A as before'
[ "$(seen a)" = "$other" ] || { diff <(echo "$other") <(seen a); fail 'A was touched'; }
real_container=$(docker inspect --format '{{.Id}} {{.State.StartedAt}}' "$(dc b ps -q electerm-web)")

step 'The menu keeps the deployment chosen at its start'
log=$(ANSWER_PY=/it/answer.py ANSWER_MENU="$a,2,0,3,0,4,0,5,0,0" with_tty '' "$cli" --lang zh --no-color 2>&1) || { echo "$log"; fail 'the menu failed'; }
log=$(tr -d '\r' <<<"$log")
line="当前部署：one.example.test 等 2 个域名 · Docker Compose · 127.0.0.1:${port[a]} · ${project[a]}-electerm-web-1"
[ "$(grep -cF "$line" <<<"$log")" = 4 ] || { echo "$log"; fail 'a submenu does not name the deployment'; }
! grep -q -- '--\(enable\|disable\|restore\|captcha\)' <<<"$log" || fail 'the parameters are advertised in the menu'
pass 'chosen once; four submenus name it'

step 'Two of its kinds of recovery: only the named provider, and over a recreated container'
save a "{CAPTCHA_TYPE:'turnstile,hcaptcha',TURNSTILE_SITE_KEY:'unusable-fixture-key',TURNSTILE_SECRET_KEY:'unusable-fixture-key',TURNSTILE_HOSTNAME:'one.example.test',HCAPTCHA_SITE_KEY:'0f1e2d3c-4b5a-6978-8796-a5b4c3d2e1f0',HCAPTCHA_SECRET_KEY:'unusable-fixture-key-hcaptcha'}"
"$cli" --lang en recover-captcha hcaptcha --deployment "$(file a)" --yes </dev/null >"$WORK/recover.log" 2>&1 || { cat "$WORK/recover.log"; fail 'the recovery failed'; }
expect_asked turnstile,altcha "$(url a)" 'only hCaptcha replaced' one.example.test
grep -q 'Check of the sign-in page: it asks for exactly these' "$WORK/recover.log" || { cat "$WORK/recover.log"; fail 'the command did not ask the page as a visitor does'; }
"$cli" --lang en --disable-captcha turnstile --temporary 30 --deployment "$a" --yes </dev/null >"$WORK/off.log" 2>&1 || { cat "$WORK/off.log"; fail 'the temporary change failed'; }
dc a up -d --force-recreate >/dev/null 2>&1
wait_status 401 "$(url a)/captcha-settings/" 120
expect_asked altcha "$(url a)" 'recreated, still for a limited time'
change_ends "$(settings a)" 20
dc a up -d --force-recreate >/dev/null 2>&1
wait_status 401 "$(url a)/captcha-settings/" 120
for _ in $(seq 40); do [ "$(change_state "$(settings a)")" = 'expired expiry' ] && break; sleep 1; done
expect_asked turnstile,altcha "$(url a)" 'over' one.example.test
save a "{CAPTCHA_TYPE:'image,altcha'}"

step 'Five real minutes: B is as before, in the same running container'
while [ $(( $(date +%s) - real_begin )) -lt 330 ]; do [ "$(change_state "$(settings b)")" != 'expired expiry' ] || break; sleep 3; done
[ "$(change_state "$(settings b)")" = 'expired expiry' ] || fail "B's change is $(change_state "$(settings b)")"
[ $(( $(date +%s) - real_begin )) -ge 290 ] || fail 'ended too early'
expect_asked image,altcha "$(url b)" 'B after five minutes'
[ "$(docker inspect --format '{{.Id}} {{.State.StartedAt}}' "$(dc b ps -q electerm-web)")" = "$real_container" ] || fail 'B was restarted'
pass "ended by itself $(( $(date +%s) - real_begin )) s after the command returned at the latest"

sql() { python3 -c 'import sqlite3, sys; db = sqlite3.connect(sys.argv[1], timeout=10); db.execute(sys.argv[2]); db.commit()' "$(settings "$1")/settings.sqlite" "$2"; }
stopped_safely() { # <a|b> <what>: the uninstallation ends nothing and removes nothing
  local before
  before=$(sha256sum "$(file "$1")"; dc "$1" ps -a -q electerm-web)
  "$cli" --lang en uninstall --deployment "$(file "$1")" --yes </dev/null >"$WORK/stopped.log" 2>&1 && { cat "$WORK/stopped.log"; fail "$1, $2: reported as done"; }
  sed -n '/== Result/,$p' "$WORK/stopped.log" | sed 's/^/    | /'
  grep -q 'nothing was uninstalled' "$WORK/stopped.log" && ! grep -qE 'All requested operations completed|before anybody can sign in|unregistered' "$WORK/stopped.log" || { cat "$WORK/stopped.log"; fail "$1, $2: the result"; }
  [ "$(change_state "$(settings "$1")")" = 'active -' ] || fail "$1, $2: the temporary change is $(change_state "$(settings "$1")")"
  [ "$(sha256sum "$(file "$1")"; dc "$1" ps -a -q electerm-web)" = "$before" ] || fail "$1, $2: something was changed"
}
# removed <x> <the other> <minutes>: standard uninstallation of x during a
# temporary change, a new installation with the kept settings, then the
# complete uninstallation, while the other one does not notice.
removed() {
  local x=$1 y=$2 other mine due
  "$cli" --lang en --disable-captcha altcha --temporary "$3" --deployment "$(file "$x")" --yes </dev/null >"$WORK/off.log" 2>&1 || { cat "$WORK/off.log"; fail 'the temporary change failed'; }
  due=$(( $(date +%s) + $3 * 60 ))
  other=$(seen "$y")
  # The database refuses every write, as on a full disk; then the service is stopped.
  mine=$(seen "$x")
  sql "$x" "CREATE TRIGGER ci_refuse BEFORE UPDATE ON captcha_changes BEGIN SELECT RAISE(ABORT, 'integration test'); END"
  stopped_safely "$x" 'a refused write'
  sql "$x" 'DROP TRIGGER ci_refuse'
  [ "$(seen "$x")" = "$mine" ] || { diff <(echo "$mine") <(seen "$x"); fail "the stopped uninstallation changed $x"; }
  dc "$x" stop -t 20 electerm-web >/dev/null 2>&1
  stopped_safely "$x" 'a stopped service'
  dc "$x" start electerm-web >/dev/null 2>&1
  wait_status 401 "$(url "$x")/captcha-settings/" 120
  expect_asked image "$(url "$x")" "$x as during the change"
  "$cli" --lang en uninstall --deployment "$(file "$x")" --yes </dev/null >"$WORK/uninstall-$x.log" 2>&1 || { cat "$WORK/uninstall-$x.log"; fail "uninstall of $x failed"; }
  wait_status 200 "$(url "$x")/" 120
  expect_status 404 "$(url "$x")/captcha-settings/"
  [ "$(change_state "$(settings "$x")")" = 'restored root' ] || fail "the temporary change of $x is $(change_state "$(settings "$x")")"
  [ "$(seen "$y")" = "$other" ] || { diff <(echo "$other") <(seen "$y"); fail "the uninstallation of $x touched $y"; }
  "$cli" --lang en doctor </dev/null >"$WORK/doctor.log" 2>&1 && grep -qF "$(file "$y")" "$WORK/doctor.log" || { cat "$WORK/doctor.log"; fail "the command does not manage $y any more"; }
  bash /src/install.sh docker install --compose-file "$(file "$x")" --yes >"$WORK/kept-$x.log" 2>&1 || { cat "$WORK/kept-$x.log"; fail "installing $x with its kept settings failed"; }
  wait_status 401 "$(url "$x")/captcha-settings/" 120
  [ "$(date +%s)" -lt "$due" ] || fail 'too late to look before the time it was due'
  expect_asked image,altcha "$(url "$x")" "$x installed again $(( due - $(date +%s) )) s before the time it was due"
  if [ "$3" = 5 ]; then
    mine=$(dc "$x" ps -q electerm-web)
    while [ "$(date +%s)" -lt $(( due + 5 )) ]; do sleep 3; done
    expect_asked image,altcha "$(url "$x")" "$x after that time"
    [ "$(dc "$x" ps -q electerm-web)" = "$mine" ] || fail "$x got another container"
  fi
  bash /src/install.sh docker uninstall --purge --compose-file "$(file "$x")" --yes >"$WORK/purge-$x.log" 2>&1 || { cat "$WORK/purge-$x.log"; fail "complete uninstallation of $x failed"; }
  [ ! -e "$(home "$x")" ] && [ ! -e "$(settings "$x")" ] || fail "data of $x left behind"
  [ "$(seen "$y")" = "$other" ] || { diff <(echo "$other") <(seen "$y"); fail "the complete uninstallation of $x touched $y"; }
  expect_asked image,altcha "$(url "$y")" "$y meanwhile"
  [ -x "$cli" ] || fail 'the management command is gone'
  pass "$x removed; container, settings, key, backups, permissions and agent of $y untouched"
}
step 'A removed while B works'
removed a b 5
bash /src/install.sh docker install --compose-file "$(file a)" --online-update --yes >"$WORK/again.log" 2>&1 || { cat "$WORK/again.log"; fail 'installing A again failed'; }
wait_status 401 "$(url a)/captcha-settings/" 120
expect_asked image,altcha "$(url a)" 'A installed again'
step 'B removed while A works'
removed b a 60
"$cli" --lang en restart --yes </dev/null >"$WORK/restart.log" 2>&1 || { cat "$WORK/restart.log"; fail 'A cannot be managed alone'; }
pass 'the one that is left needs no choice'
