#!/usr/bin/env bash
# One-click repair of the reverse proxy, used the way an administrator and
# visitors use it. The same flow, with the same demands, for each supported
# combination of deployment and Nginx (run.sh):
#   proxy-login               source installation, distribution Nginx
#   proxy-login-panel         source installation, BT/aaPanel layout
#   docker-proxy-login        Docker, distribution Nginx
#   docker-proxy-login-panel  Docker, BT/aaPanel layout
# DEPLOY names the deployment (proxy-login-source.sh, proxy-login-docker.sh),
# LAYOUT the Nginx. A real browser outside this container goes through the real
# Nginx (proxy-browser.js); nothing is submitted for it by a script.
#
# On one Nginx: the deployment under test with two domains, a second,
# independent deployment with a domain of its own, and an unrelated site.
#   permissions  online update and console repair: all four combinations, as
#                the console shows them and as the host enforces them
#   rollback     a route that cannot be verified: the console's repair fails,
#                everything is as before, and the console says so
#   partial      a site that cannot be repaired safely is left as it was; the
#                console names it instead of reporting a plain success
#   web          Repair now in the console; both domains used end to end
#   neighbour    untouched so far; repaired from its own console, and then
#                neither deployment disturbs the other
#   withdraw     both permissions withdrawn: the repaired proxy keeps working
#   terminal     original configuration restored, then repair-ip
set -euo pipefail
[ -z "${TRACE:-}" ] || set -x
. /it/lib.sh
domain=ci.example.test alias=www.ci.example.test other=second.example.test static=static.example.test
# shellcheck source=/dev/null
. "/it/proxy-login-$DEPLOY.sh"

# --- Nginx: one certificate, four sites
if [ "$LAYOUT" = panel ]; then
  vhosts=/www/server/panel/vhost/nginx certs=/www/server/panel/vhost/cert/ci
  # The panel's two kinds of proxied sites: a website with a reverse proxy
  # (a file of its own) and a Proxy Project (in the site's file).
  location_file() { [ "$1" = "$domain" ] && echo "$vhosts/proxy/$1/5d1b1b3c.conf" || echo "$vhosts/$1.conf"; }
else
  vhosts=/etc/nginx certs=/etc/nginx/ssl
  location_file() { echo "$vhosts/sites-available/$1.conf"; }
fi
write() { admin mkdir -p "$(dirname "$1")" </dev/null && admin tee "$1" >/dev/null; }
certificate() {
  local work
  work=$(mktemp -d)
  (
    cd "$work"
    openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj '/CN=Integration Test CA' -keyout ca.key -out ca.crt 2>/dev/null
    openssl req -newkey rsa:2048 -nodes -subj "/CN=$domain" -keyout site.key -out site.csr 2>/dev/null
    printf 'subjectAltName=DNS:%s,DNS:%s,DNS:%s,DNS:%s\n' "$domain" "$alias" "$other" "$static" >san.ext
    openssl x509 -req -in site.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 2 -extfile san.ext -out site.crt 2>/dev/null
    write /usr/local/share/ca-certificates/integration-test-ca.crt <ca.crt
    write "$certs/ci.crt" <site.crt
    write "$certs/ci.key" <site.key
    admin chmod 0600 "$certs/ci.key" </dev/null
    admin update-ca-certificates >/dev/null 2>&1 </dev/null
  )
  rm -rf "$work"
}
# site <name> <port>: as the distribution's administrator or the panel writes it.
site() {
  if [ "$LAYOUT" = panel ] && [ "$1" = "$domain" ]; then
    write "$vhosts/$1.conf" <<NGINX
server
{
    listen ${LISTEN}80;
    listen ${LISTEN}443 ssl;
    server_name $1;
    root /www/wwwroot/$1;
    ssl_certificate $certs/ci.crt;
    ssl_certificate_key $certs/ci.key;
    error_page 497  https://\$host\$request_uri;
    include $vhosts/proxy/$1/*.conf;
    location ~ ^/(\.user.ini|\.htaccess|\.git|\.env|\.svn|\.project|LICENSE|README.md)
    {
        return 404;
    }
    location ~ \.well-known{
        allow all;
    }
    if ( \$uri ~ "^/\.well-known/.*\.(php|jsp|py|js|css|lua|ts|go|zip|tar\.gz|rar|7z|sql|bak)$" ) {
        return 403;
    }
}
NGINX
    write "$(location_file "$1")" <<NGINX

#PROXY-START/

location /
{
    proxy_pass http://127.0.0.1:$2;
    proxy_set_header Host \$host;
    proxy_set_header X-Real-IP \$remote_addr;
    proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
    proxy_set_header REMOTE-HOST \$remote_addr;
    proxy_set_header Upgrade \$http_upgrade;
    proxy_set_header Connection \$connection_upgrade;
    proxy_http_version 1.1;

    add_header X-Cache \$upstream_cache_status;

    set \$static_files0Bfwm3P 0;
    if ( \$uri ~* "\.(gif|png|jpg|css|js|woff|woff2)$" )
    {
        set \$static_files0Bfwm3P 1;
        expires 1m;
    }
    if ( \$static_files0Bfwm3P = 0 )
    {
        add_header Cache-Control no-cache;
    }
}

#PROXY-END/
NGINX
  elif [ "$LAYOUT" = panel ]; then
    write "$vhosts/$1.conf" <<NGINX
server {
    listen ${LISTEN}80;
    listen ${LISTEN}443 ssl;
    server_name $1;
    root /www/wwwroot/$1;
    ssl_certificate $certs/ci.crt;
    ssl_certificate_key $certs/ci.key;
    error_page 497  https://\$host\$request_uri;

    #WEBSOCKET-SUPPORT START
    proxy_http_version 1.1;
      proxy_set_header Upgrade \$http_upgrade;
      proxy_set_header Connection "upgrade";
    #WEBSOCKET-SUPPORT END

    #PROXY-CONF-START
    location ^~ / {
      proxy_pass http://127.0.0.1:$2;
      proxy_set_header Host \$http_host;
      proxy_set_header X-Real-IP \$remote_addr;
      proxy_set_header X-Real-Port \$remote_port;
      proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
      proxy_set_header REMOTE-HOST \$remote_addr;
      proxy_connect_timeout 60s;
      proxy_send_timeout 600s;
      proxy_read_timeout 600s;
      proxy_http_version 1.1;
      proxy_set_header Upgrade \$http_upgrade;
      proxy_set_header Connection "upgrade";
    }
    #PROXY-CONF-END

    location /.well-known{
        allow all;
        root /www/wwwroot/$1;
    }
}
NGINX
  else
    write "$(location_file "$1")" <<NGINX
server {
    listen ${LISTEN}80;
    server_name $1;
    return 301 https://\$host\$request_uri;
}
server {
    listen ${LISTEN}443 ssl;
    server_name $1;
    ssl_certificate $certs/ci.crt;
    ssl_certificate_key $certs/ci.key;
    location / {
        proxy_pass http://127.0.0.1:$2;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
NGINX
    admin ln -sf "$(location_file "$1")" "$vhosts/sites-enabled/$1.conf" </dev/null
  fi
}
static_site() {
  local file=$vhosts/$static.conf
  [ "$LAYOUT" = panel ] || file=$vhosts/conf.d/$static.conf
  write "$file" <<NGINX
server {
    listen ${LISTEN}80;
    listen ${LISTEN}443 ssl;
    server_name $static;
    ssl_certificate $certs/ci.crt;
    ssl_certificate_key $certs/ci.key;
    location / { default_type text/plain; return 200 "unrelated site\n"; }
}
NGINX
}
# As the panel's own task leaves its directories (class/jobs.py
# files_set_mode, once an hour): closed to every user but root.
close_panel() {
  write /www/server/panel/class/jobs.py <<<'m_paths = [["/www/server/panel/class","","root",600,True],["/www/server/panel/vhost","","root",600,True]]'
  admin chmod -R 600 /www/server/panel/class /www/server/panel/vhost </dev/null
}
# As a new aaPanel 8.0.9 makes it: Nginx reads it as root, and the user of the
# web server owns it. The command the installer names is what changes that.
foreign=$vhosts/0.fastcgi_cache.conf
panel_file() {
  admin test -e "$foreign" </dev/null || write "$foreign" <<<'fastcgi_cache_key "$scheme$request_method$host$request_uri";'
  admin chown www:www "$foreign" </dev/null
}
reload() { admin nginx -t -q </dev/null && admin systemctl reload nginx.service </dev/null; }

# --- what must hold at any time
master() { pgrep -f '^nginx: master process' | head -1; }
workers() { pgrep -P "$(master)" | sort | tr '\n' ' '; }
at() { echo --resolve "$1:443:127.0.0.1" --resolve "$1:80:127.0.0.1"; }
fetch() { local name=$1; shift; curl -sk --max-time 10 --noproxy '*' --resolve "$name:443:127.0.0.1" --resolve "$name:80:127.0.0.1" "$@"; }
http() { fetch "$1" -o /dev/null -w '%{http_code} %{redirect_url}' "http://$1/"; }
proof() { fetch "$1" -o /dev/null -w '%{http_code}' --interface "${2:-127.0.0.2}" "https://$1/captcha-settings/proxy-check"; }
# others: every Nginx file but the ones named, and the second deployment.
others() {
  admin find "$vhosts" "$(dirname "$(nginx -V 2>&1 | grep -o 'conf-path=[^ ]*' | cut -d= -f2 | grep . || echo /www/server/nginx/conf/nginx.conf)")" -type f </dev/null |
    sort -u | grep -vxF "$(printf '%s\n' "$@")" | while read -r file; do admin sha256sum "$file" </dev/null; done | sha256sum
}
undisturbed() { # <what>: the unrelated site and the second deployment
  [ "$(fetch "$static" "https://$static/")" = 'unrelated site' ] || fail "$1: the unrelated site changed"
  [ "$(identity neighbour)" = "$neighbour_before" ] || fail "$1: the second deployment was restarted"
}
# used <deployment> <domain> <visitor or ''> <when>
used() {
  browser "$1" use "$2" "$3" || fail "$2 is not usable $4"
  pass "$2: used end to end $4"
}
settled() { # the console's repair of <deployment> has <succeeded|failed>
  local got='' errors
  for _ in $(seq 120); do
    [ "$(field "$1" operation)" != repair-ip ] || got=$(field "$1" state)
    case $got in succeeded|failed) break;; esac
    sleep 2
  done
  errors="$(field "$1" errorCode) at $(field "$1" phase)"
  [ "$got" = "$2" ] || { host_log; fail "the console's repair: ${got:-no result} ($errors), expected $2"; }
  serving "$1"
  pass "the host reports the repair as $2${3:+ ($errors)}"
}
permissions() { # <update> <repair> <what>, in the host's words and in the console's
  local got=
  for _ in $(seq 40); do
    got="$(field main capabilities.update) $(field main capabilities.repair)"
    case $got in "true usable"|"true true") got='true true';; "false usable"|"false true") got='false true';; "true "*) got='true false';; *) got='false false';; esac
    [ "$got" = "$1 $2" ] && break
    sleep 1
  done
  [ "$got" = "$1 $2" ] || { host_log; fail "$3: update and repair are '$got', expected '$1 $2'"; }
  browser main access "$domain" '' "$1 $2" || fail "$3: the console shows something else"
  pass "$3: online update $1, console repair $2"
}

step "Two deployments, three domains and an unrelated site on one Nginx ($DEPLOY, $LAYOUT)"
deploy
certificate
site "$domain" "$(port main)"
site "$alias" "$(port main)"
site "$other" "$(port neighbour)"
static_site
[ "$LAYOUT" = system ] || close_panel
[ "$LAYOUT" = system ] || panel_file
reload || fail 'the test configuration is invalid'
wait_site "https://$domain/" -k --resolve "$domain:443:127.0.0.1"
manage main install
manage neighbour install
require_altcha main
require_altcha neighbour
ordinary
first=$(location_file "$domain") second=$(location_file "$alias")
admin cat "$first" </dev/null >"$HOME/first.original"
admin cat "$second" </dev/null >"$HOME/second.original"
as_before() { admin cat "$first" </dev/null | cmp -s - "$HOME/first.${1:-original}" && admin cat "$second" </dev/null | cmp -s - "$HOME/second.original"; }
http_before="$(http "$domain") $(http "$other") $(http "$static")"
used main "$domain" '' 'before any repair'
neighbour_before=$(identity neighbour)
others_before=$(others "$first" "$second")

step 'Permissions: online update and console repair in all four combinations'
permissions false false 'after an installation without them'
manage main authorize-update
permissions true false 'only online update authorized'
manage main disable-update
if [ "$LAYOUT" = panel ]; then
  ! asked main authorize-repair || fail 'a configuration file of another user was accepted'
  grep -qF "sudo chown root $foreign && sudo chmod go-w $foreign" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail 'the refusal does not say what to do'; }
  as_before || fail 'a refused authorization changed Nginx'
  permissions false false 'a file that root reads belongs to the web server'
  admin chown root "$foreign" </dev/null
  admin chmod go-w "$foreign" </dev/null
  pass "refused with the file and the command: $foreign"
fi
manage main authorize-repair
named_in_plan "$first" "$second"
permissions false true 'only console repair authorized'
manage main authorize-update
permissions true true 'both authorized'
[ "$(field main helper)" = current ] || fail "helper: $(field main helper)"
[ "$(field main repairDomains)" = "$domain,$alias" ] || fail "domains: $(field main repairDomains)"
as_before || fail 'an authorization changed Nginx'
undisturbed 'authorizing'
pass 'deployment, backend port, both site files and domains identified; helper current; nothing changed yet'

step 'A route that cannot be verified: the repair is rolled back and reported'
# fault <text>: the location of the first site starts with it.
fault() {
  sed "0,/proxy_pass/s##$1\n        proxy_pass#" "$HOME/first.original" >"$HOME/first.broken"
  grep -qF "$1" "$HOME/first.broken" || fail 'control: the fault was not written'
  write "$first" <"$HOME/first.broken"
  reload || fail 'control: the fault is not valid Nginx'
}
# The visitor the repair plays is not let in: nothing is wrong with the file.
fault 'deny 127.0.0.2;'
trust_before=$(trust main)
outage "http://127.0.0.1:$(port main)/" 45 'a console repair that is undone' browser main repair "$domain" '' failed || fail 'the repair in the console did not go as it should'
settled main failed told
as_before broken || fail 'the sites were not restored'
[ "$(trust main)" = "$trust_before" ] || fail 'the proxy trust was not restored'
admin nginx -t -q </dev/null || fail 'invalid Nginx configuration left behind'
browser main report "$domain" '' failed || fail 'the console does not report the failure'
write "$first" <"$HOME/first.original"
reload
used main "$domain" '' 'after the rollback'
undisturbed 'a rolled back repair'

step 'A site that cannot be repaired safely: left out, and the console names it'
fault 'if ($request_uri = "/captcha-settings/proxy-check") { return 503; }'
browser main repair "$domain" '' partial || fail 'the repair in the console did not go as it should'
settled main succeeded
admin cat "$first" </dev/null | cmp -s - "$HOME/first.broken" || fail 'the unsafe site was changed'
[ "$(proof "$alias")" = 204 ] || fail 'the other domain was not repaired'
[ "$(field main notRepaired.0.domain)" = "$domain" ] || fail "left out: $(field main notRepaired.0.domain)"
browser main report "$domain" '' partial || fail 'the console does not name the domain it left out'
write "$first" <"$HOME/first.original"
reload
manage main revoke-repair
as_before || fail 'the original sites were not restored'
browser main report "$domain" '' undone || fail 'the console still reports the undone repair as a success'
undisturbed 'a partial repair'

# looked <domain:answer ...>: the host's service has looked again and found this
looked() {
  local got=
  admin systemctl restart 'captcha-plus-update-*.service' 'captcha-plus-agent-*.service' </dev/null >/dev/null 2>&1 || true
  for _ in $(seq 40); do
    got=$({ status_json main 2>/dev/null || true; } | node -e "let t='';process.stdin.on('data',d=>t+=d).on('end',()=>{let v;try{v=JSON.parse(t).proof.domains.map(d=>d.domain+':'+d.answer).join(' ')}catch{};console.log(v||'')})")
    [ "$got" = "$1" ] && return
    sleep 1
  done
  host_log
  fail "the host found '$got', expected '$1'"
}
# told <text ...>: status in the terminal, read by the deployment's own user
told() {
  local out text
  out=$("$(command -v electerm-captcha || echo "$HOME/.local/bin/electerm-captcha")" --lang en --deployment "$(file_of_deployment)" status </dev/null 2>&1) || { echo "$out"; fail 'status failed'; }
  for text in "$@"; do grep -qF "$text" <<<"$out" || { echo "$out"; fail "status does not say: $text"; }; done
  pass "status in the terminal: $(grep -F "$1" <<<"$out" | head -1 | sed 's/^ *//')"
}

step 'Repair now in the security console'
manage main authorize-repair
permissions true true 'authorized again'
master_before=$(master) workers_before=$(workers)
outage "http://127.0.0.1:$(port main)/" 45 'a console repair' browser main repair "$domain" '' succeeded || fail 'the repair in the console did not go as it should'
settled main succeeded
browser main report "$domain" "$(visitor)" succeeded || fail 'the console does not report the repair'
for file in "$first" "$second"; do admin grep -q 'captcha-plus-nginx' "$file" </dev/null || fail "$file was not repaired"; done
admin nginx -t -q </dev/null || fail 'invalid Nginx configuration'
[ "$(master)" = "$master_before" ] && [ "$(workers)" != "$workers_before" ] || fail 'Nginx was not reloaded in place'
[ "$(trust main)" != "$trust_before" ] || fail 'no proxy trust was configured'
for name in "$domain" "$alias"; do
  [ "$(proof "$name")" = 204 ] || fail "$name does not carry the proof"
done
[ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 10 --noproxy '*' -H 'X-Electerm-Client-IP: 127.0.0.2' -H "X-Electerm-Proxy-Token: $(printf 'f%.0s' $(seq 64))" "http://127.0.0.1:$(port main)/captcha-settings/proxy-check")" = 404 ] || fail 'forged headers on the published port are believed'
[ "$(others "$first" "$second")" = "$others_before" ] || fail 'other Nginx files were changed'
[ "$(http "$domain") $(http "$other") $(http "$static")" = "$http_before" ] || fail 'HTTP behaves differently'
undisturbed 'the repair'
pass 'both sites repaired, Nginx reloaded in place, trust configured; other sites, HTTP and the second deployment as before'
used main "$domain" "$(visitor)" 'after the console repair'
used main "$alias" "$(visitor)" 'after the console repair'

step 'Past outcome and present state: one site written again, then one without an answer'
admin cat "$second" </dev/null >"$HOME/second.repaired"
write "$second" <"$HOME/second.original"
reload
looked "$domain:holds $alias:lost"
browser main report "$domain" "$(visitor)" lost "$alias" || fail 'the console does not tell the outcome from what holds now'
told "$alias: no longer sends the private proof; $domain: still verified"
sed "s#127.0.0.1:$(port main)#127.0.0.1:9#" "$HOME/second.repaired" | write "$second"
reload
# The workers of before the reload may still take this request or the next.
for _ in $(seq 20); do
  code=$(fetch "$alias" -o /dev/null -w '%{http_code}' "https://$alias/" || true)
  [ "$code" = 502 ] && break
  sleep 0.5
done
[ "$code" = 502 ] || fail "control: the site still answers with $code"
looked "$domain:holds $alias:unknown"
browser main report "$domain" "$(visitor)" unknown "$alias" || fail 'the console does not tell the outcome from what holds now'
told "$alias: does not answer; $domain: still verified"
write "$second" <"$HOME/second.repaired"
reload
looked "$domain:holds $alias:holds"
browser main report "$domain" "$(visitor)" succeeded || fail 'the console does not see that both hold again'
told 'Verified (holds now'
undisturbed 'a site written again'
pass 'the date and outcome of the repair stay; what holds now is said for each domain; no repair was needed for a missing answer'

step 'The second deployment: untouched, then repaired from its own console'
used neighbour "$other" '' 'while the first one is repaired'
manage neighbour authorize-repair
for _ in $(seq 60); do [ "$(field neighbour repairDomains)" = "$other" ] && break; sleep 1; done
[ "$(field neighbour repairDomains)" = "$other" ] || fail "the second deployment is offered $(field neighbour repairDomains)"
main_before=$(identity main)
browser neighbour repair "$other" '' succeeded || fail 'the repair in the second console did not go as it should'
settled neighbour succeeded
used neighbour "$other" "$(visitor)" 'after its own repair'
[ "$(identity main)" = "$main_before" ] || fail 'the first deployment was restarted'
used main "$domain" "$(visitor)" 'after the repair of the second one'
neighbour_before=$(identity neighbour)

step 'Withdrawn permissions leave the repaired proxy alone'
manage main authorize-repair
manage main revoke-web-repair
permissions true false 'console repair withdrawn'
browser main report "$domain" "$(visitor)" succeeded || fail 'withdrawing the permission is shown as undoing the repair'
manage main disable-update
permissions false false 'online update withdrawn too'
used main "$domain" "$(visitor)" 'without any permission'
browser main report "$domain" "$(visitor)" verified || fail 'without any permission the repair is not shown as in force'
undisturbed 'withdrawing permissions'

step 'Repair from the terminal, after the original configuration was restored'
manage main revoke-repair
as_before || fail 'the original sites were not restored byte for byte'
[ "$(proof "$domain")" != 204 ] || fail 'control: the restored site still carries the proof'
browser main report "$domain" '' restored || fail 'the console still shows a success'
manage main repair-ip
for name in "$domain" "$alias"; do grep -q "$name: .*Verified over HTTPS" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail "$name was not verified"; }; done
permissions false false 'a terminal repair grants nothing'
used main "$domain" "$(visitor)" 'after the terminal repair'
used main "$alias" "$(visitor)" 'after the terminal repair'
browser main report "$domain" "$(visitor)" verified || fail 'the console does not see the terminal repair'
undisturbed 'the terminal repair'
used neighbour "$other" "$(visitor)" 'at the end'
stopped_cleanly
