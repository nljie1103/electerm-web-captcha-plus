# Shared helpers for integration scenarios. Sourced, not executed.
# shellcheck shell=bash disable=SC2034,SC2154
# (SC2034: this file defines paths for the scenario scripts that source it;
#  SC2154: the queue helpers use $settings and $domain set by those scripts.)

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

installed_version() {
  node -p "require('$1/package.json').version"
}

# admin <command...>: run one command as root with the administrator's own
# password, typed on standard input and never cached (-k), on sudo.ws and
# sudo-rs alike. Further standard input reaches the command.
admin() {
  { printf '%s\n' "$CI_ADMIN_PASSWORD"; cat; } | sudo -k -S -p '' -- "$@"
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
# Upstream Electerm Web handles SIGTERM without exiting
# (src/app/widgets/load-widget.js), so a stop otherwise waits the default
# 90 s before SIGKILL. The shorter timeout keeps the scenarios fast.
TimeoutStopSec=10

[Install]
WantedBy=multi-user.target
UNIT
  admin systemctl daemon-reload
  admin systemctl enable --now electerm-web.service >/dev/null 2>&1
  wait_status 200 http://127.0.0.1:5577/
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
