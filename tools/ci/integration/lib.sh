# Shared helpers for integration scenarios. Sourced, not executed.
# shellcheck shell=bash disable=SC2034,SC2154
# (SC2034: this file defines paths for the scenario scripts that source it;
#  SC2154: the queue helpers use $settings and $domain set by those scripts.)

# As in an administrator's shell: `docker exec` may start with none at all.
umask 022
step() { printf '\n== %s\n' "$*"; }
fail() { printf 'FAIL: %s\n' "$*" >&2; exit 1; }
pass() { printf 'ok   %s\n' "$*"; }

# expect_status <code> <url> [curl args...]
expect_status() {
  local want=$1 url=$2 got
  shift 2
  got=$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 --noproxy '*' "$@" "$url" || true)
  [ "$got" = "$want" ] || fail "$url returned $got, expected $want"
  pass "$url -> $want"
}

# wait_status <code> <url> [seconds]
wait_status() {
  local want=$1 url=$2 limit=${3:-90} got=
  for _ in $(seq "$limit"); do
    got=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --noproxy '*' "$url" || true)
    [ "$got" = "$want" ] && { pass "$url -> $want"; return 0; }
    sleep 1
  done
  fail "$url returned $got, expected $want within ${limit}s"
}

# wait_site <url> <curl options...>: a reload returns before Nginx has opened
# the new listener; wait until it answers, whatever it answers.
wait_site() {
  local url=$1
  shift
  for _ in $(seq 40); do
    curl -sk -o /dev/null --max-time 3 --noproxy '*' "$@" "$url" && return 0
    sleep 0.25
  done
  fail "Nginx does not answer at $url"
}

# with_tty <answers> <command...>: run on a pseudo-terminal and answer each
# confirmation in order, e.g. with_tty y bash install.sh ..., or with_tty
# UNINSTALL for a removal. The answers are
# exactly the confirmations the run must ask; one more or one fewer fails.
# Confirmation is interactive by design; answer.py supplies the terminal.
with_tty() {
  local answers=$1
  shift
  python3 "${ANSWER_PY:-/it/answer.py}" "$answers" -- "$@"
}

# with_tty_legacy: the same for an older release being upgraded from, whose
# prompts are not under test (extra prompts get the empty answer).
with_tty_legacy() {
  ANSWER_LENIENT=1 with_tty "$@"
}

# confirmations <log>: the number of confirmations answer.py counted.
confirmations() {
  sed -n 's/^answer.py: confirmations asked: \([0-9]*\).*/\1/p' <<<"$1" | tail -1
}

# expect_confirmations <n> <log> <what>
expect_confirmations() {
  local got
  got=$(confirmations "$2")
  [ "$got" = "$1" ] || { echo "$2"; fail "$3: $got confirmations, expected $1"; }
  pass "$3: $1 confirmation(s)"
}

# console_session <base-url> <password> [<patch as JSON>]: who gets into the
# security console of a running deployment without a sign-in CAPTCHA. Nothing
# without the Electerm session; with it nothing but the password step; after
# the password everything, without giving it again; nothing after sign-out.
# CONSOLE_STATE is the console's answer to the last request that got one.
console_session() {
  local url=$1 password=$2 patch=${3:-} api=$1/captcha-settings/api work jar revision
  work=$(mktemp -d)
  jar=$work/jar
  : > "$jar"
  console_request() {
    curl -s -o "$work/answer" -w '%{http_code}' --max-time 15 --noproxy '*' -b "$jar" -c "$jar" \
      -H "Origin: $url" -H 'Content-Type: application/json' "$@" || true
  }
  console_password() { printf '{"password":"%s"}' "$1"; }
  console_expect() { [ "$2" = "$1" ] || { head -c 300 "$work/answer"; fail "console: $3 answered $2, expected $1"; }; }
  console_expect 401 "$(console_request "$api")" 'reading without a session'
  console_expect 401 "$(console_password "$password" | console_request -d @- "$api/session")" 'the password step without a session'
  console_expect 401 "$(console_request -H "Cookie: electerm_session=$(printf 'a%.0s' $(seq 64))" "$api")" 'a made-up session'
  sleep 1 # two sign-ins a second are allowed
  console_expect 200 "$(console_password "$password" | console_request -d @- "$url/api/login")" 'the sign-in'
  console_expect 200 "$(console_request "$url/captcha-settings/")" 'the page in a session'
  console_expect 403 "$(console_request "$api")" 'reading before the password step'
  console_expect 403 "$(console_request -d '{"revision":0,"patch":{"ENABLE_CONSOLE_PASSWORD":"0"}}' "$api/save")" 'switching the password step off before it'
  console_expect 403 "$(console_password wrong | console_request -d @- "$api/session")" 'a wrong password'
  console_expect 200 "$(console_password "$password" | console_request -d @- "$api/session")" 'the right password'
  console_expect 200 "$(console_request "$api")" 'reading after it'
  if [ -n "$patch" ]; then
    revision=$(python3 -c 'import json, sys; print(json.load(open(sys.argv[1]))["revision"])' "$work/answer")
    console_expect 200 "$(console_request -d "{\"revision\":$revision,\"patch\":$patch}" "$api/save")" 'a change without the password'
  fi
  CONSOLE_STATE=$(cat "$work/answer")
  sleep 1
  console_expect 200 "$(console_password "$password" | console_request -d @- "$url/api/login")" 'a new sign-in'
  console_expect 403 "$(console_request "$api")" 'reading in the new session'
  console_expect 204 "$(console_request -d '{}' "$url/api/logout")" 'the sign-out'
  console_expect 401 "$(console_request "$api")" 'reading after the sign-out'
  pass "console at $url: session, then the password once; nothing without them"
}

# console_setting <key>: a setting in CONSOLE_STATE.
console_setting() {
  python3 -c 'import json, sys; print(json.load(sys.stdin)["settings"][sys.argv[1]])' "$1" <<<"$CONSOLE_STATE"
}

installed_version() {
  node -p "require('$1/package.json').version"
}

# admin <command...>: run one command as root with the administrator's own
# password, typed on standard input and never cached (-k), on sudo.ws and
# sudo-rs alike. Further standard input reaches the command.
admin() {
  { printf '%s\n' "$CI_ADMIN_PASSWORD"; cat; } | sudo -k -S -p '' -- "$@"
}

# The units of the scenarios are ordinary ones, with systemd's own limit of
# 90 s for a stop. Electerm Web of every supported version handles SIGTERM
# without exiting (src/app/widgets/load-widget.js), so while it runs without
# CAPTCHA Plus, or with a release before v0.16.0, each stop takes all of them.
#   host_alone <unit>     a temporary limit for those phases, which are not
#                         what is measured here
#   ordinary_unit <unit>  from here on the unit is what an administrator has;
#                         CAPTCHA Plus must be installed and running
host_alone() {
  # In the unit itself: a drop-in of the administrator rules out the grants.
  grep -q '^TimeoutStopSec=10$' "/etc/systemd/system/$1" || admin sed -i '/^\[Service\]$/a TimeoutStopSec=10' "/etc/systemd/system/$1" </dev/null
  admin systemctl daemon-reload </dev/null
}
ordinary_unit() {
  admin sed -i '/^TimeoutStopSec=10$/d' "/etc/systemd/system/$1" </dev/null
  admin systemctl daemon-reload </dev/null
  [ "$(systemctl show -p TimeoutStopUSec --value "$1")" = 1min\ 30s ] || fail "$1 is not an ordinary unit"
  ORDINARY_SINCE=$(date '+%Y-%m-%d %H:%M:%S')
}
# clean_stops <unit> <what>: since ordinary_unit no stop was forced, and none
# ended before the host's components, answers and writes were finished.
clean_stops() {
  local journal
  journal=$(admin journalctl -u "$1" -o cat --no-pager --since "$ORDINARY_SINCE" </dev/null)
  # (a helper of a start that is given up ends with TERM, which is not forced)
  ! grep -E 'timed out\. Killing|Killing process|status=9/KILL' <<<"$journal" || fail "$2: a stop was forced"
  confirmed_stops "$2" <<<"$journal"
  pass "$2: every stop was clean ($(grep -c '^Stopped ' <<<"$journal" || true) stops, limit 90 s)"
}
# confirmed_stops <what>, the host's log on stdin
confirmed_stops() {
  local ends
  ends=$(grep -F 'Electerm Web stopped after SIGTERM' || true)
  [ -n "$ends" ] || fail "$1: no stop is on record"
  ! grep -vF 'its components, its answers and the writes of CAPTCHA Plus are finished' <<<"$ends" || fail "$1: a stop was not confirmed as clean"
}
# slow_component <directory>: writes a user component of the host that takes
# its time to stop, and records in a file that it began and that it is through.
slow_component() {
  mkdir -p "$1/slow-stop"
  echo '{"name":"slow-stop","version":"1.0.0","main":"main.js","electerm":{"type":"instance"}}' >"$1/slow-stop/package.json"
  cat >"$1/slow-stop/main.js" <<'JS'
const { appendFileSync } = require('node:fs')
exports.widgetInfo = { name: 'Slow stop', type: 'instance' }
exports.widgetRun = ({ file, ms }) => ({
  instanceId: 'slow-stop-1',
  start: async () => ({ success: true }),
  stop: async () => {
    appendFileSync(file, 'began ')
    await new Promise(resolve => setTimeout(resolve, ms))
    appendFileSync(file, 'finished')
  }
})
JS
}
# work_at_stop <base-url> <password> <file> <milliseconds>: that component and
# a shell run in the host; both are in use until it ends.
work_at_stop() {
  local log
  log=$(mktemp)
  SIGN_IN_PASSWORD=$2 node /it/stop-work.mjs "$1" "$3" "$4" >"$log" 2>&1 &
  for _ in $(seq 60); do
    ! grep -q '^ready' "$log" || return 0
    sleep 0.5
  done
  cat "$log"
  fail 'the component and the shell did not start'
}
# measured_restart <unit> <url>: stop and start, each with its time.
measured_restart() {
  local begin stopped ready
  begin=$(date +%s%3N)
  admin systemctl stop "$1" </dev/null
  stopped=$(date +%s%3N)
  [ "$(systemctl show -p Result --value "$1")" = success ] || fail "$1 did not stop cleanly: $(systemctl show -p Result,ExecMainCode,ExecMainStatus "$1" | tr '\n' ' ')"
  admin systemctl start "$1" </dev/null
  wait_status 200 "$2" 60 >/dev/null
  ready=$(date +%s%3N)
  [ $((stopped - begin)) -lt 9000 ] || fail "$1 took $((stopped - begin)) ms to stop"
  pass "$1: stopped in $((stopped - begin)) ms, sign-in page $((ready - stopped)) ms after the start"
}
# impossible_tianai <what> <extension directory> <state command> <install.sh> <arguments up to the action>...
# Where the panel resets the directory: the built-in Tianai asked for alone,
# again and again, in the ways a menu, an earlier menu and a script ask. Each
# time it is refused with the reason, before anything is prepared or changed.
# <state command> prints everything that must stay as it is.
impossible_tianai() {
  local what=$1 extension=$2 state=$3 script=$4 mode=$5 before out code round action
  shift 5
  before=$($state)
  for round in 1 2 3; do
    for action in 'install-tianai' 'upgrade --tianai' 'install --tianai'; do
      code=0
      # shellcheck disable=SC2086
      out=$(CAPTCHA_PLUS_LANG=en bash "$script" "$mode" ${action%% *} "$@" --yes ${action#"${action%% *}"} 2>&1) || code=$?
      [ "$code" = 1 ] || { echo "$out"; fail "$what: '$action' ended with $code"; }
      for text in '[Not Performed] The requested operation is not possible in this deployment; nothing was changed' 'it is skipped and needs no repair'; do
        grep -qF "$text" <<<"$out" || { echo "$out"; fail "$what: '$action' does not say: $text"; }
      done
      ! grep -qE 'Success|Backup|installed successfully|Execution plan' <<<"$out" || { echo "$out"; fail "$what: '$action' says something else as well"; }
      [ "$($state)" = "$before" ] || { diff <(echo "$before") <($state) || true; fail "$what: '$action' changed the deployment (attempt $round)"; }
    done
  done
  [ -z "$(find "$(dirname "$extension")" -maxdepth 1 -name '.captcha-plus-stage-*')" ] || fail "$what: something was prepared"
  pass "$what: nine requests for it alone, each refused with status 1; nothing changed"
}
# damaged_service <what> <extension> <state> <install.sh> <mode> <options...>:
# Tianai's service file belongs to the extension. While it or its checksum is
# damaged, a request for the Java runtime alone is refused, as often as it is
# made, and says which recovery there is; that one brings the file back and
# keeps the Java runtime. <state command> prints what must stay as it is.
damaged_service() {
  local what=$1 extension=$2 state=$3 script=$4 mode=$5 jar sums java before out code words damage
  shift 5
  jar=$extension/runtime/tianai-service.jar sums=$extension/runtime/SHA256SUMS java=$extension/.runtime/jre/bin/java
  cp -p "$jar" /tmp/service.kept
  cp -p "$sums" /tmp/sums.kept
  java=$(sha256sum <"$java")
  for damage in 'cut off' 'no checksum'; do
    if [ "$damage" = 'cut off' ]; then
      truncate -s 100000 "$jar"
      words='the Tianai service file is incomplete or was changed'
    else
      cp -p /tmp/service.kept "$jar"
      : >"$sums"
      words='the checksum of the Tianai service file is empty or malformed'
    fi
    before=$($state)
    for _ in 1 2; do
      code=0
      out=$(CAPTCHA_PLUS_LANG=en bash "$script" "$mode" install-tianai "$@" --yes 2>&1) || code=$?
      [ "$code" = 1 ] || { echo "$out"; fail "$what, $damage: ended with $code"; }
      for text in '[Not Performed] The requested operation is not possible' "$words" 'electerm-captcha repair'; do
        grep -qiF "$text" <<<"$out" || { echo "$out"; fail "$what, $damage: the refusal does not say: $text"; }
      done
      ! grep -qE 'Traceback|Success|Backup|Execution plan|Downloading' <<<"$out" || { echo "$out"; fail "$what, $damage: something else was said or done"; }
      [ "$($state)" = "$before" ] || { diff <(echo "$before") <($state) || true; fail "$what, $damage: the refusal changed the deployment"; }
    done
    out=$(CAPTCHA_PLUS_LANG=en bash "$script" "$mode" install-tianai "$@" --yes 2>&1 || true)
    pass "$what, $damage: refused with status 1 each time; $(grep -oiE 'the [^.]*Tianai service file[^.]*' <<<"$out" | head -1)"
  done
  # Both at once, for the supported recovery that follows.
  truncate -s 100000 "$jar"
  DAMAGED_JAVA=$java
}
recovered_service() { # <what> <extension>
  cmp -s /tmp/service.kept "$2/runtime/tianai-service.jar" && cmp -s /tmp/sums.kept "$2/runtime/SHA256SUMS" || fail "$1: the service file is not the released one again"
  [ "$(sha256sum <"$2/.runtime/jre/bin/java")" = "$DAMAGED_JAVA" ] || fail "$1: another Java"
  rm -f /tmp/service.kept /tmp/sums.kept
  pass "$1: the same release installed again brings the service file back and keeps the Java runtime"
}
# outage <url> <most seconds> <what> <command...>: how long the address did not
# answer while the command ran, asked five times a second. The command may be a
# function that sets variables of the scenario, hence the names here.
outage() {
  local _url=$1 _most=$2 _what=$3 _seen _status=0 _watcher _longest
  shift 3
  _seen=$(mktemp)
  (
    while :; do
      printf '%s %s\n' "$(date +%s%3N)" "$(curl -sk -o /dev/null -w '%{http_code}' --max-time 2 --noproxy '*' "$_url" || true)"
      sleep 0.2
    done
  ) >"$_seen" 2>/dev/null &
  _watcher=$!
  "$@" || _status=$?
  sleep 1
  kill "$_watcher" 2>/dev/null || true
  wait "$_watcher" 2>/dev/null || true
  _longest=$(awk '{ ok = $2 == 200 } !ok && !since { since = last ? last : $1 } ok && since { if ($1 - since > most) most = $1 - since; since = 0 } ok { last = $1 } END { print most + 0 }' "$_seen")
  rm -f "$_seen"
  [ "$_status" = 0 ] || return "$_status"
  [ "$_longest" -lt $((_most * 1000)) ] || fail "$_what: no answer for $_longest ms"
  pass "$_what: the sign-in page was away for $_longest ms at most"
}
# clean_transcript <text> <what>: the administrator reads stages and results,
# nothing of the programs behind them.
clean_transcript() {
  local foreign
  foreign=$(tr -d '\r' <<<"$1" | grep -nE '^(npm |> |added [0-9]+ package|found [0-9]+ vuln|up to date|Created symlink|Removed .?/etc|nginx: | *(Container|Network|Volume|Image) [^ ]+ )|parsed OK|\[\+\] ' || true)
  [ -z "$foreign" ] || { echo "$1"; fail "$2 shows foreign output: $foreign"; }
  grep -q '^==> ' <<<"$1" || { echo "$1"; fail "$2 names no stage"; }
  pass "$2: stages and results only"
}

# Run the official host from ~/electerm-web as a systemd service of deployer.
# setup_host [public-origin]
setup_host() {
  local secret
  secret=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')
  mkdir -p "$HOME/electerm-data" && chmod 700 "$HOME/electerm-data"
  umask 077
  cat > "$HOME/electerm-web/.env" <<ENV
ENABLE_AUTH=1
SERVER_PASS=$secret
HOST=127.0.0.1
PORT=5577
DB_PATH=$HOME/electerm-data
DISABLE_LOCAL_TERMINAL=1
PUBLIC_ORIGIN=${1:-}
ENV
  umask 022
  admin tee /etc/systemd/system/electerm-web.service >/dev/null <<UNIT
[Unit]
Description=Electerm Web (integration test)
After=network.target

[Service]
User=deployer
WorkingDirectory=$HOME/electerm-web
Environment=NODE_ENV=production
ExecStart=$(command -v node) $HOME/electerm-web/src/app/app.js
Restart=on-failure

[Install]
WantedBy=multi-user.target
UNIT
  host_alone electerm-web.service
  admin systemctl enable --now electerm-web.service >/dev/null 2>&1
  wait_status 200 http://127.0.0.1:5577/
}

# altcha_sign_in <base-url> <password> <installed extension>: signs in as a
# browser does when ALTCHA guards the sign-in; the work it asks for is done.
altcha_sign_in() {
  SIGN_IN_PASSWORD=$2 node /it/altcha-sign-in.mjs "$1" "$3"
}

# site_path <domain>: the file holding the site's proxied location for this
# LAYOUT (system: Debian's sites-available; panel: the reverse-proxy file the
# BT/aaPanel panel includes from the site's vhost).
site_path() {
  if [ "${LAYOUT:-system}" = panel ]; then echo "/www/server/panel/vhost/nginx/proxy/$1/5d1b1b3c.conf"
  else echo /etc/nginx/sites-available/electerm; fi
}

# vhost_path <domain>: the panel's server block for the site.
vhost_path() {
  echo "/www/server/panel/vhost/nginx/$1.conf"
}

# untrusted_include_path: a file the live configuration includes by wildcard.
untrusted_include_path() {
  if [ "${LAYOUT:-system}" = panel ]; then echo /www/server/panel/vhost/nginx/zz-untrusted.conf
  else echo /etc/nginx/conf.d/zz-untrusted.conf; fi
}

# setup_tls_site <domain>: an Nginx TLS site proxying / to the host on 5577,
# with a certificate from a throwaway CA this container trusts, so HTTPS
# proof checks verify certificates exactly as in production.
setup_tls_site() {
  local domain=$1 work site certs=/etc/nginx/ssl
  site=$(site_path "$domain")
  [ "${LAYOUT:-system}" = panel ] && certs=/www/server/panel/vhost/cert/$domain
  work=$(mktemp -d)
  admin mkdir -p "$certs"
  (
    cd "$work" || exit 1
    openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj '/CN=Integration Test CA' -keyout ca.key -out ca.crt 2>/dev/null
    openssl req -newkey rsa:2048 -nodes -subj "/CN=$domain" -keyout site.key -out site.csr 2>/dev/null
    printf 'subjectAltName=DNS:%s\n' "$domain" > san.ext
    openssl x509 -req -in site.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 2 -extfile san.ext -out site.crt 2>/dev/null
    admin install -m 0644 ca.crt /usr/local/share/ca-certificates/integration-test-ca.crt
    admin update-ca-certificates >/dev/null 2>&1
    admin install -m 0644 site.crt "$certs/ci.crt"
    admin install -m 0600 site.key "$certs/ci.key"
  )
  rm -rf "$work"
  if [ "${LAYOUT:-system}" = panel ]; then
    # As the panel writes a site with its reverse-proxy feature enabled: the
    # vhost includes the proxy directory, the location lives in a file there.
    admin mkdir -p "$(dirname "$site")"
    admin tee "$(vhost_path "$domain")" >/dev/null <<NGINX
server
{
    listen 80;
    listen 443 ssl;
    server_name $domain;
    index index.html index.htm default.htm default.html;
    root /www/wwwroot/$domain;
    ssl_certificate $certs/ci.crt;
    ssl_certificate_key $certs/ci.key;
    #PROXY-START/
    include /www/server/panel/vhost/nginx/proxy/$domain/*.conf;
    #PROXY-END/
    location ~ \.well-known {
        allow all;
    }
    access_log  /www/wwwlogs/$domain.log;
    error_log  /www/wwwlogs/$domain.error.log;
}
NGINX
    admin tee "$site" >/dev/null <<'NGINX'
#PROXY-START/
location ^~ /
{
    proxy_pass http://127.0.0.1:5577;
    proxy_set_header Host $host;
    proxy_set_header X-Real-IP $remote_addr;
    proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
    proxy_set_header REMOTE-HOST $remote_addr;
    proxy_set_header Upgrade $http_upgrade;
    proxy_set_header Connection $connection_upgrade;
    proxy_http_version 1.1;
    add_header X-Cache $upstream_cache_status;
    set $static_fileci 0;
    if ( $uri ~* "\.(gif|png|jpg|css|js|woff|woff2)$" )
    {
        set $static_fileci 1;
        expires 1m;
    }
    if ( $static_fileci = 0 )
    {
        add_header Cache-Control no-cache;
    }
}
#PROXY-END/
NGINX
  else
    admin tee "$site" >/dev/null <<NGINX
server {
    listen 443 ssl;
    server_name $domain;
    ssl_certificate $certs/ci.crt;
    ssl_certificate_key $certs/ci.key;
    location / {
        proxy_pass http://127.0.0.1:5577;
        proxy_set_header Host \$host;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
NGINX
    admin ln -sf "$site" /etc/nginx/sites-enabled/electerm
  fi
  admin nginx -t -q
  admin systemctl restart nginx.service
  expect_status 200 "https://$domain/" --resolve "$domain:443:127.0.0.1"
}

# Repair-queue helpers shared by the Nginx scenarios (need $settings, $domain).
status_field() {
  node -e "try{const s=require('$settings/online-update/status.json');console.log(String(s[process.argv[1]]??''))}catch{console.log('')}" "$1"
}

wait_capability() {
  local seen=
  for _ in $(seq 60); do
    seen=$(status_field repairDomain)
    [ "$seen" = "$domain" ] && return 0
    sleep 2
  done
  fail 'worker never reported repair capability'
}

enqueue_repair() {
  node --input-type=module -e "const {createUpdateQueue}=await import('$EXT_DIR/settings/update-queue.js');createUpdateQueue('$settings').enqueueRepair()" && return
  date +%s%3N; ls -A "$settings/online-update"; cat "$settings/online-update/status.json"; worker_journal
  fail 'the console cannot submit a repair'
}

# wait_repair: prints "<state> <errorCode>" of the finished repair job, read
# through the console's own queue view, so a submitted job counts as queued
# or running until the worker has finished it.
wait_repair() {
  local state=
  for _ in $(seq 120); do
    state=$(node --input-type=module -e "const {createUpdateQueue}=await import('$EXT_DIR/settings/update-queue.js');const s=createUpdateQueue('$settings').status();console.log(s.operation==='repair-ip'&&['succeeded','failed'].includes(s.state)?s.state+' '+(s.errorCode||''):'pending')" 2>/dev/null || echo pending)
    case $state in succeeded*|failed*) echo "$state"; return 0;; esac
    sleep 2
  done
  echo timeout
}

# grants: the console's view of the two permissions, "<update> <repair>".
grants() {
  node -e "try{const c=require('$settings/online-update/status.json').capabilities;console.log(c.update+' '+(c.repair!=='none'&&c.repair!==false))}catch{console.log('absent')}"
}

# wait_grants <update> <repair> <what>: until the worker reports exactly these.
wait_grants() {
  local got=
  for _ in $(seq 30); do
    got=$(grants)
    [ "$got" = "$1 $2" ] && { pass "$3: online update $1, console repair $2"; return 0; }
    sleep 2
  done
  worker_journal
  fail "$3: the console sees '$got', expected '$1 $2'"
}

worker_journal() {
  admin journalctl -u 'captcha-plus-update-*' --no-pager | tail -40 || true
}

# Paths used by the scenario scripts.
EXT_SRC=$HOME/captcha-plus-src
EXT_DIR=$HOME/electerm-web-captcha-plus-installed
HOST_DIR=$HOME/electerm-web

# asked <base-url> [domain]: the CAPTCHAs the sign-in page asks a browser for,
# in order; as a visitor of https://domain when one is given. Asked too often
# (429), later, as the page itself does.
asked() {
  local host=${1#*://} origin=$1
  [ -z "${2:-}" ] || { host=$2; origin=https://$2; }
  { curl -sSf --max-time 20 --retry 3 --noproxy '*' -H "Host: $host" -H "Origin: $origin" -H 'Content-Type: application/json' -d '{"browser":true}' "$1/api/login/challenge" || echo '{"type":"no answer"}'; } |
    python3 -c 'import json, sys; d = json.load(sys.stdin); print(",".join(p["type"] for p in d.get("challenges") or [d]))'
}
# expect_asked <types> <base-url> <what> [domain]
expect_asked() {
  local got
  got=$(asked "$2" "${4:-}")
  [ "$got" = "$1" ] || fail "$3: the sign-in page asks for $got, expected $1"
  pass "$3: the sign-in page asks for $1"
}
# change_ends <settings directory> <seconds>: the temporary change in force
# ends that many seconds from now instead of minutes later.
change_ends() {
  python3 - "$1/settings.sqlite" "$2" <<'PY'
import json, sqlite3, sys, time
db = sqlite3.connect(sys.argv[1], timeout=10)
seq, data = db.execute('SELECT seq, data FROM captcha_changes ORDER BY seq DESC LIMIT 1').fetchone()
change = json.loads(data)
assert change['state'] == 'active' and change['expiresAt'], change
change['expiresAt'] = int((time.time() + float(sys.argv[2])) * 1000)
db.execute('UPDATE captcha_changes SET data = ? WHERE seq = ?', (json.dumps(change), seq))
db.commit()
PY
}
# change_state <settings directory>: state and who ended the last change.
change_state() {
  python3 - "$1/settings.sqlite" <<'PY'
import json, sqlite3, sys
row = sqlite3.connect(sys.argv[1], timeout=10).execute('SELECT data FROM captcha_changes ORDER BY seq DESC LIMIT 1').fetchone()
change = json.loads(row[0]) if row else {}
print(change.get('state', 'none'), change.get('endedBy', '-'))
PY
}
