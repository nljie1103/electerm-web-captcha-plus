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
#   rollback     a route that cannot be verified, and one that answers the
#                second visitor of the check with HTTP 500: the console's repair
#                fails, everything is as before, and the console says so
#   partial      a site that cannot be repaired safely is left as it was; the
#                console names it instead of reporting a plain success
#   web          Repair now in the console; both domains used end to end
#   silence      sites that give no usable answer, with nothing verified before
#                (refused, broken TLS, silent, rate limited), and one new name
#                beside two verified ones: neither a failure nor an all-clear,
#                and no reason to repair; a site that answers without the proof is
#   half         after a complete success only one of the proof's two visitors
#                gets an answer (429, 500 to 599): every view says unknown until
#                both do, the dates of before stay, and looking changes nothing;
#                the proof for both is a failure, called just that
#   neighbour    untouched so far; repaired from its own console, and then
#                neither deployment disturbs the other
#   withdraw     both permissions withdrawn: the repaired proxy keeps working
#   terminal     original configuration restored, then repair-ip, first against
#                HTTP 500, which undoes it; with the distribution's Nginx once
#                more with both names in one file
# On the way the terminal's own words: authorizing says that Nginx was not
# changed, and neither writes nor reloads it; permission, last repair and what
# holds now are three lines of the menu; a check that gets no answer forgets
# nothing.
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
# Where the site's server block is: the panel's website has its proxy elsewhere.
server_file() { if [ "$LAYOUT" = panel ]; then echo "$vhosts/$1.conf"; else location_file "$1"; fi; }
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
# The workers that take connections; the ones of an earlier configuration end
# by themselves, whenever their last connection does.
workers() { pgrep -P "$(master)" -f '^nginx: worker process$' | sort | tr '\n' ' '; }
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

# only_granted <master and workers before> <next|no next>: what an authorization
# says of itself, and that Nginx runs on as it did.
only_granted() {
  local log="$HOME/manage.log"
  grep -q 'Repair in the web console is authorized; the Nginx configuration was not changed' "$log" || { cat "$log"; fail 'the result does not say that this is only a permission'; }
  ! grep -qE 'Verified over HTTPS|\[Success\].*repaired' "$log" || { cat "$log"; fail 'an authorization claims a repair'; }
  if [ "$2" = next ]; then grep -q 'Next: open the security console → Access protection → Repair now' "$log"
  else ! grep -q 'Next: open the security console' "$log"; fi || { cat "$log"; fail "the next step ($2)"; }
  [ "$(master) $(workers)" = "$1" ] || fail 'authorizing reloaded Nginx'
  # Nobody who looks now may be told otherwise: where the host's service itself
  # has to see the permission, the installer ends only after that. No waiting here.
  [ "$DEPLOY" = docker ] || [ "$(field main capabilities.repair)" = usable ] || { host_log; fail 'said to be authorized before the host service saw it'; }
  pass "authorized: said to be only that, Nginx untouched, $2 step"
}
# screen <regular expression ...>: lines of the menu's Nginx page, looked at
# now; the page itself, in Chinese, goes to the log.
nginx_page() { # <language> <first words of its title>
  ANSWER_MENU='2,3,0,0,0' with_tty '' "$(command -v electerm-captcha || echo "$HOME/.local/bin/electerm-captcha")" --lang "$1" --no-color --deployment "$(file_of_deployment)" 2>&1 |
    tr -d '\r' | awk -v title="== $2" '!done && index($0, title)==1{on=1} on; on && /^0\. /{on=0; done=1}'
}
screen() {
  local out text
  out=$(nginx_page en 'Nginx Reverse Proxy Management') || { echo "$out"; fail 'the menu failed'; }
  for text in "$@" '2\. Authorize Repair in the Web Console \(permission only\)' '3\. Repair Now from the Terminal'; do
    [ -z "$text" ] || grep -qE "^$text\$" <<<"$out" || { echo "$out"; fail "the menu does not show: $text"; }
  done
  nginx_page zh 'Nginx 反向代理管理' | sed 's/^/    | /'
  pass "menu: $(grep -E '^(Web Repair|Last Repair|Real Client)' <<<"$out" | tr '\n' '|')"
}
[ "$DEPLOY" = docker ] && used_up=Consumed || used_up=Valid
# A panel closes its site files to the user of a source deployment.
seen_files() { [ "$DEPLOY$LAYOUT" = sourcepanel ] || echo "Nginx Site Files: $1"; }
stamp='[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2}'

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
screen 'Web Repair Authorization: Unauthorized' 'Last Repair: none on record' 'Real Client IP: Not configured' "$(seen_files 2)"
nginx_before="$(master) $(workers)"
manage main authorize-repair
only_granted "$nginx_before" next
named_in_plan "$first" "$second"
grep -q "Only authorize\|only authorize" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail 'the plan does not say that it only authorizes'; }
screen 'Web Repair Authorization: Valid.*' 'Last Repair: none on record' 'Real Client IP: Not configured' "$(seen_files 2)"
permissions false true 'only console repair authorized'
manage main authorize-update
permissions true true 'both authorized'
[ "$(field main helper)" = current ] || fail "helper: $(field main helper)"
[ "$(field main repairDomains)" = "$domain,$alias" ] || fail "domains: $(field main repairDomains)"
as_before || fail 'an authorization changed Nginx'
undisturbed 'authorizing'
pass 'deployment, backend port, both site files and domains identified; helper current; nothing changed yet'

second_visitor() { # <address> <directive>: what this one gets from the site on stdin
  sed "s#server_name [^;]*;#&\n    if (\$remote_addr = $1) { $2 }#"
}
answers() { # <domain> <first> <second>: once the new workers have taken over
  local got=
  for _ in $(seq 40); do
    got="$(proof "$1") $(proof "$1" 127.0.0.3)"
    [ "$got" = "$2 $3" ] && return
    sleep 0.5
  done
  fail "control: $1 answers the two visitors with $got, not $2 $3"
}
# The two sites with their owners and modes, and what the deployment trusts.
all_now() { admin stat -c '%n %U %G %a' "$first" "$second" </dev/null; admin sha256sum "$first" "$second" </dev/null; trust main; }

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
screen "Last Repair: $stamp from the web console failed, rolled back \(.+\)" 'Real Client IP: Not configured'
write "$first" <"$HOME/first.original"
reload
# The proof arrives, and the visitor that must not get it is answered with an
# error. That is no refusal: the repair is not kept.
second_visitor 127.0.0.3 'return 500;' <"$HOME/second.original" | write "$second"
reload || fail 'control: the site is not valid'
sleep 1
all_before=$(all_now)
outage "http://127.0.0.1:$(port main)/" 45 'a console repair that is undone' browser main repair "$alias" '' failed || fail 'the repair in the console did not go as it should'
settled main failed told
[ "$(field main errorCode) $(field main failedDomain)" = "proof-http-error $alias" ] || fail "recorded: $(field main errorCode) $(field main failedDomain)"
[ "$(all_now)" = "$all_before" ] || { diff <(all_now) <(echo "$all_before") || true; fail 'not everything is as before the repair'; }
[ "$(others "$first" "$second")" = "$others_before" ] || fail 'other Nginx files were changed'
admin nginx -t -q </dev/null || fail 'invalid Nginx configuration left behind'
[ "$(proof "$alias")" != 204 ] || fail 'the site still carries the proof'
out=$(browser main report "$alias" '' failed) || { echo "$out"; fail 'the console does not report the failure'; }
echo "$out"
grep -qF 'HTTP error (429 or 5xx), so the result could not be confirmed; it was rolled back' <<<"$out" || fail 'the console does not say why'
screen "Last Repair: $stamp from the web console failed, rolled back \(.*HTTP error.*\)" 'Real Client IP: Not configured'
write "$second" <"$HOME/second.original"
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

# looked <domain:answer ...>: the host's service, started again, has asked the
# sites itself and found this; what it had written before does not count
looked() {
  local since
  since=$(date +%s)000 # the console's queue counts in milliseconds
  admin systemctl restart 'captcha-plus-update-*.service' 'captcha-plus-agent-*.service' </dev/null >/dev/null 2>&1 || true
  noticed "$1" "$since"
}
# noticed <domain:answer ...> [since]: the same without a restart, which would
# make it forget what it saw last
noticed() {
  local got=
  for _ in $(seq 40); do
    got=$({ status_json main 2>/dev/null || true; } | node -e "let t='';process.stdin.on('data',d=>t+=d).on('end',()=>{let v;try{const {checked,domains}=JSON.parse(t).proof;v=checked>=process.argv[1]?domains.map(d=>d.domain+':'+d.answer).join(' '):'only what it saw before'}catch{};console.log(v||'')})" "${2:-0}")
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
screen "Web Repair Authorization: $used_up" "Last Repair: $stamp from the web console completed" 'Real Client IP: Verified \(holds now; last complete check: .+\)'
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
told "1 verified, 1 no longer in force ($alias: answers, but no longer with a valid private proof; $domain: holds now"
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
told "1 verified, 1 not confirmed ($alias: Nginx answers with HTTP 502; $domain: holds now"
# The site leads here again, and its TLS answers nobody.
sed "s#server_name $alias;#&\n    ssl_reject_handshake on;#" "$HOME/second.repaired" | write "$second"
reload || fail 'control: the site without TLS is not valid'
sleep 1
! fetch "$alias" -o /dev/null "https://$alias/" || fail 'control: the site still answers'
sites_now=$(admin cat "$first" "$second" </dev/null | sha256sum)
check=$(cli_check) || { echo "$check"; fail 'Detect and Verify failed'; }
for text in "$domain: verified" "$alias: cannot be confirmed now" 'This is no reason to repair again'; do
  grep -qF "$text" <<<"$check" || { echo "$check"; fail "Detect and Verify does not say: $text"; }
done
! grep -qE 'NOT repaired|Repair Now.*writes it again' <<<"$check" || { echo "$check"; fail 'a missing answer asks for a repair'; }
[ "$(admin cat "$first" "$second" </dev/null | sha256sum)" = "$sites_now" ] || fail 'a check changed a site'
told "1 verified, 1 not confirmed ($alias: no TLS connection to it can be made; $domain: holds now"
screen "Last Repair: $stamp from the web console completed" "Real Client IP: 1 verified, 1 not confirmed \($alias: no TLS connection to it can be made; $domain: holds now; last complete check: $stamp\)"
write "$second" <"$HOME/second.repaired"
reload
looked "$domain:holds $alias:holds"
browser main report "$domain" "$(visitor)" succeeded || fail 'the console does not see that both hold again'
told 'Verified (holds now'
undisturbed 'a site written again'
pass 'the date and outcome of the repair stay; what holds now is said for each domain; no repair was needed for a missing answer'

step 'No usable answer from any site, and nothing verified before'
# The repair is in place and its trust configured; only the record is missing,
# as after an earlier release that kept none.
admin mv "$(verified_file)" "$HOME/verified.kept"
identity_before=$(identity main) trust_now=$(trust main)
server_a=$(server_file "$domain") server_b=$(server_file "$alias")
admin cat "$server_a" </dev/null >"$HOME/a.repaired"
admin cat "$server_b" </dev/null >"$HOME/b.repaired"
both() { # <sed expression>: the two repaired sites, changed the same way
  sed "$1" "$HOME/a.repaired" | write "$server_a"
  sed "$1" "$HOME/b.repaired" | write "$server_b"
}
repaired_again() {
  both ''
  reload
}
sites_sum() { admin cat "$first" "$second" "$server_a" "$server_b" </dev/null | sha256sum; }
# silent <why>: what the check, the terminal and a new permission say
silent() {
  local text nginx_before sites_now
  sites_now=$(sites_sum)
  check=$(cli_check) || { echo "$check"; fail "Detect and Verify failed ($1)"; }
  nginx_before="$(master) $(workers)"
  for text in "$domain" "$alias"; do
    grep -qF "$text: cannot be confirmed now: $1. This is no reason to repair again" <<<"$check" || { echo "$check"; fail "Detect and Verify does not say why ($1): $text"; }
  done
  ! grep -qE 'writes it again|\[Failed\]' <<<"$check" || { echo "$check"; fail "a missing answer is called a failure ($1)"; }
  told "Cannot be confirmed now ($domain, $alias: $1)"
  manage main authorize-repair
  only_granted "$nginx_before" 'no next'
  grep -qF "$domain, $alias cannot be confirmed now: check that the site and Nginx can be reached" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail "the permission's result does not say what to do ($1)"; }
  [ "$(sites_sum)" = "$sites_now" ] || fail "a check or a permission changed a site ($1)"
  [ "$(identity main) $(trust main)" = "$identity_before $trust_now" ] || fail "a check or a permission restarted the deployment or changed its trust ($1)"
}
both "s#server_name [^;]*;#&\n    ssl_reject_handshake on;#"
reload || fail 'control: sites without TLS are not valid'
silent 'no TLS connection to it can be made'
looked "$domain:unknown $alias:unknown"
[ "$(field main proof.state) $(field main proof.full.at)" = 'in-force ' ] || fail "the console is told: $(field main proof.state), last complete check $(field main proof.full.at)"
# Written, and not in force yet: nothing listens there.
both 's#443 ssl;#8443 ssl;#'
silent 'it cannot be reached over HTTPS on this host'
# One request a minute: the rest is refused, or kept waiting.
limited() { # <parameters of limit_req>
  both "s#server_name [^;]*;#&\n    limit_req zone=ci_rate $1;\n    limit_req_status 429;#"
  { echo 'limit_req_zone $server_name zone=ci_rate:1m rate=1r/m;'; admin cat "$server_a" </dev/null; } >"$HOME/a.limited"
  write "$server_a" <"$HOME/a.limited"
  reload || fail 'control: the rate limit is not valid'
  sleep 1
}
limited ''
fetch "$domain" -o /dev/null "https://$domain/" || true
fetch "$alias" -o /dev/null "https://$alias/" || true
[ "$(proof "$domain") $(proof "$alias")" = '429 429' ] || fail "control: the limit answers $(proof "$domain") $(proof "$alias")"
silent 'Nginx answers with HTTP 429'
limited 'burst=50'
fetch "$domain" -o /dev/null --max-time 1 "https://$domain/" || true
fetch "$alias" -o /dev/null --max-time 1 "https://$alias/" || true
silent 'it does not answer in time'
repaired_again
admin mv "$HOME/verified.kept" "$(verified_file)"
undisturbed 'sites without an answer'
pass 'four reasons, each named for both sites: no failure, no repair advised, nothing changed by a check or a permission'

step 'A new name beside two verified ones'
fresh=new.example.test
check=$(cli_check) || { echo "$check"; fail 'Detect and Verify failed'; }
looked "$domain:holds $alias:holds"
site "$fresh" "$(port main)"
admin cat "$(location_file "$fresh")" </dev/null >"$HOME/fresh.original"
sed "s#server_name $fresh;#&\n    ssl_reject_handshake on;#" "$HOME/fresh.original" | write "$(location_file "$fresh")"
reload || fail 'control: the new site is not valid'
check=$(cli_check) || { echo "$check"; fail 'Detect and Verify failed'; }
grep -qF "$fresh: cannot be confirmed now" <<<"$check" || { echo "$check"; fail 'the new site is not named'; }
looked "$domain:holds $alias:holds $fresh:unknown"
told "2 verified, 1 not confirmed ($fresh: no TLS connection to it can be made; $domain, $alias: holds now; last complete check: "
told ", then only for $domain, $alias)"
browser main report "$domain" "$(visitor)" newcomer "$fresh" || fail 'the console gives an all-clear, or does not name the new site'
# It answers, and does not carry the proof: that is what a repair is for.
write "$(location_file "$fresh")" <"$HOME/fresh.original"
reload
looked "$domain:holds $alias:holds"
[ "$(field main proof.refused.0.domain) $(field main proof.refused.0.code)" = "$fresh proxy-proof-failed" ] || fail "left out: $(field main proof.refused.0.domain)"
told "2 verified, 1 not repaired ($fresh: answers without a valid private proof; needs a repair; $domain, $alias: holds now"
browser main report "$domain" "$(visitor)" without "$fresh" || fail 'the console does not say what the new site needs'
# Taken away again: no longer in question.
admin rm -f "$vhosts/sites-enabled/$fresh.conf" "$(location_file "$fresh")" </dev/null
reload
check=$(cli_check) || { echo "$check"; fail 'Detect and Verify failed'; }
looked "$domain:holds $alias:holds"
browser main report "$domain" "$(visitor)" succeeded || fail 'the console does not see that all of them hold'
# Two other names in place of the two, both silent, and nothing was restored.
both "s#server_name $domain;#server_name old-a.example.test;#; s#server_name $alias;#server_name old-b.example.test;#; s#server_name [^;]*;#&\n    ssl_reject_handshake on;#"
reload || fail 'control: the renamed sites are not valid'
check=$(cli_check) || { echo "$check"; fail 'Detect and Verify failed'; }
looked 'old-a.example.test:unknown old-b.example.test:unknown'
[ "$(field main proof.state)" = in-force ] || fail "the console is told: $(field main proof.state)"
told 'Cannot be confirmed now (old-a.example.test, old-b.example.test: no TLS connection to it can be made; last complete check: '
told ", then only for $domain, $alias)"
repaired_again
check=$(cli_check) || { echo "$check"; fail 'Detect and Verify failed'; }
looked "$domain:holds $alias:holds"
told 'Verified (holds now'
undisturbed 'a new name'
pass 'every name once with its state; the last complete check keeps its date and its names'

step 'Only the first of the two visitors of the proof gets an answer'
# Both sites passed. One goes on sending the proof to the visitor it names, and
# Nginx answers the other one, who completes the proof, with an error.
looked "$domain:holds $alias:holds"
full_before=$(field main proof.full.at) identity_before=$(identity main) trust_now=$(trust main)
[ -n "$full_before" ] || fail 'control: no complete verification on record'
doctor() { "$(command -v electerm-captcha || echo "$HOME/.local/bin/electerm-captcha")" --lang en --deployment "$(file_of_deployment)" doctor </dev/null 2>&1 || true; }
# half <status>: every view, after one check, each time without writing anything
half() {
  local sites_now nginx_before record_now out text
  local now="1 verified, 1 not confirmed ($alias: Nginx answers with HTTP $1; $domain: holds now; last complete check: "
  sites_now=$(sites_sum) nginx_before="$(master) $(workers)"
  check=$(cli_check) || { echo "$check"; fail "Detect and Verify failed ($1)"; }
  for text in "$domain: verified" "$alias: cannot be confirmed now: Nginx answers with HTTP $1. This is no reason to repair again"; do
    grep -qF "$text" <<<"$check" || { echo "$check"; fail "Detect and Verify does not say: $text"; }
  done
  record_now=$(admin sha256sum "$(verified_file)" </dev/null)
  # The service that saw both hold a moment ago, then one that knows nothing.
  noticed "$domain:holds $alias:unknown"
  told "$now"
  screen "Last Repair: $stamp from the web console completed" "Real Client IP: 1 verified, 1 not confirmed \($alias: Nginx answers with HTTP $1; $domain: holds now; last complete check: $stamp\)"
  out=$(doctor)
  for text in "Real client IP: $now" "$alias cannot be confirmed now: check that the site and Nginx can be reached"; do
    grep -qF "$text" <<<"$out" || { echo "$out"; fail "the health check does not say: $text"; }
  done
  ! grep -qF 'needs another repair' <<<"$out" || { echo "$out"; fail 'the health check asks for a repair'; }
  browser main report "$domain" "$(visitor)" "half-$1" "$alias" || fail 'the console gives an all-clear, or does not name the site'
  looked "$domain:holds $alias:unknown"
  [ "$(field main proof.full.at)" = "$full_before" ] || fail 'a check without a result moved the last complete verification'
  [ "$(admin sha256sum "$(verified_file)" </dev/null)" = "$record_now" ] || fail 'looking wrote the record'
  [ "$(sites_sum)" = "$sites_now" ] || fail 'a check or a look changed a site'
  [ "$(master) $(workers)" = "$nginx_before" ] || fail 'a check or a look reloaded Nginx'
  [ "$(identity main) $(trust main)" = "$identity_before $trust_now" ] || fail 'a check or a look restarted the deployment or changed its trust'
  pass "HTTP $1 for ${2:-the second visitor} of $alias: unknown everywhere, nothing written, the dates stay"
}
for code in 429 500 502 503 504 599; do
  repaired_again
  answers "$alias" 204 404
  looked "$domain:holds $alias:holds"
  second_visitor 127.0.0.3 "return $code;" <"$HOME/b.repaired" | write "$server_b"
  reload || fail 'control: the site is not valid'
  answers "$alias" 204 "$code"
  answers "$domain" 204 404
  half "$code"
done
# The same for the first visitor.
repaired_again
second_visitor 127.0.0.2 'return 500;' <"$HOME/b.repaired" | write "$server_b"
reload || fail 'control: the site is not valid'
answers "$alias" 500 404
half 500 'the first visitor'
nginx_before="$(master) $(workers)"
manage main authorize-repair
only_granted "$nginx_before" 'no next'
grep -qF "$alias cannot be confirmed now: check that the site and Nginx can be reached" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail "the permission's result does not say what to do"; }
# The same for both sites: then nothing at all is confirmed.
second_visitor 127.0.0.3 'return 504;' <"$HOME/a.repaired" | write "$server_a"
second_visitor 127.0.0.3 'return 504;' <"$HOME/b.repaired" | write "$server_b"
reload || fail 'control: the sites are not valid'
answers "$domain" 204 504
answers "$alias" 204 504
looked "$domain:unknown $alias:unknown"
told "Cannot be confirmed now ($domain, $alias: Nginx answers with HTTP 504; last complete check: "
browser main report "$domain" "$(visitor)" half-none "$alias" || fail 'the console gives an all-clear'
# The proof for everybody is no missing answer. That is a failure, and stays one.
repaired_again
sed "s#server_name [^;]*;#&\n    if (\$request_uri = /captcha-settings/proxy-check) { return 204; }#" "$HOME/b.repaired" | write "$server_b"
reload || fail 'control: the site is not valid'
answers "$alias" 204 204
check=$(cli_check) || true
# What the check found out, and neither who did it nor that the proof is missing.
alike='the real client address check did not pass; it could not be confirmed that two sources are told apart'
grep -qF "$alias: failed: $alike" <<<"$check" || { echo "$check"; fail 'Detect and Verify does not see the same address for everybody'; }
looked "$domain:holds $alias:lost"
told "1 verified, 1 no longer in force ($alias: $alike; needs a repair; $domain: holds now"
out=$(doctor)
grep -qF "$alias: $alike; it needs a repair" <<<"$out" || { echo "$out"; fail 'the health check does not say what was found'; }
! grep -qE 'a panel|without a valid private proof|no longer with' <<<"$out$check" || { echo "$out$check"; fail 'a cause is claimed that nobody saw'; }
browser main report "$domain" "$(visitor)" alike "$alias" || fail 'the console gives an all-clear, or claims a cause'
# Both visitors again: seen by looking, dated by a check.
repaired_again
answers "$alias" 204 404
looked "$domain:holds $alias:holds"
[ "$(field main proof.full.at)" = "$full_before" ] || fail 'looking moved the last complete verification'
told 'Verified (holds now'
browser main report "$domain" "$(visitor)" succeeded || fail 'the console does not see that both hold again'
check=$(cli_check) || { echo "$check"; fail 'Detect and Verify failed'; }
looked "$domain:holds $alias:holds"
[ "$(field main proof.full.at)" -gt "$full_before" ] || fail 'a complete check did not move its date'
screen "Last Repair: $stamp from the web console completed" 'Real Client IP: Verified \(holds now; last complete check: .+\)'
undisturbed 'a second visitor without an answer'
pass 'half a proof is none: unknown until both visitors are answered, never a reason to repair'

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
nginx_before="$(master) $(workers)"
manage main authorize-repair
only_granted "$nginx_before" 'no next'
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
# From the terminal too, an error for the second visitor is not a success.
second_visitor 127.0.0.3 'return 500;' <"$HOME/second.original" | write "$second"
reload || fail 'control: the site is not valid'
sleep 1
all_before=$(all_now)
! asked main repair-ip || { cat "$HOME/manage.log"; fail 'a repair that could not be confirmed was kept'; }
grep -qF "$alias: the second visitor of the check got no usable answer (HTTP 500)" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail 'the terminal does not say why'; }
[ "$(all_now)" = "$all_before" ] || { diff <(all_now) <(echo "$all_before") || true; fail 'not everything is as before the repair'; }
serving main
screen "Last Repair: $stamp from the terminal failed, rolled back \(.*HTTP error.*\)" 'Real Client IP: Not configured'
write "$second" <"$HOME/second.original"
reload
undisturbed 'a terminal repair that is undone'
pass 'the terminal repair against HTTP 500 was undone: both sites, their modes and the trust are as before'
manage main repair-ip
for name in "$domain" "$alias"; do grep -q "$name: .*Verified over HTTPS" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail "$name was not verified"; }; done
permissions false false 'a terminal repair grants nothing'
used main "$domain" "$(visitor)" 'after the terminal repair'
used main "$alias" "$(visitor)" 'after the terminal repair'
browser main report "$domain" "$(visitor)" verified || fail 'the console does not see the terminal repair'
screen 'Web Repair Authorization: Unauthorized' "Last Repair: $stamp from the terminal completed" 'Real Client IP: Verified .*'
undisturbed 'the terminal repair'
if [ "$LAYOUT" = system ]; then
  # A fresh start with both names in one file.
  manage main revoke-repair
  cat "$HOME/first.original" "$HOME/second.original" | write "$first"
  admin rm -f "$vhosts/sites-enabled/$alias.conf" </dev/null
  reload || fail 'control: the common file is not valid'
  admin cat "$first" </dev/null >"$HOME/both.original"
  # The neighbour's repaired site has a private part: this user cannot read the
  # whole configuration, root can.
  known=()
  [ "$DEPLOY" = source ] || known=("Sign-in Domains: 2 \($domain, $alias\)" 'Nginx Site Files: 1')
  screen 'Last Repair: none on record' 'Real Client IP: Not configured' "${known[@]}"
  manage main repair-ip
  for name in "$domain" "$alias"; do
    grep -q "$name: .*Verified over HTTPS" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail "$name was not verified"; }
    [ "$(proof "$name")" = 204 ] || fail "$name does not carry the proof"
  done
  [ "$(admin grep -c 'captcha-plus-nginx' "$first" </dev/null)" = 2 ] || fail 'not both sites of the file were repaired'
  manage main revoke-repair
  admin cat "$first" </dev/null | cmp -s - "$HOME/both.original" || fail 'the common file was not restored byte for byte'
  undisturbed 'two names in one file'
  pass 'two names in one file: counted as two domains and one file, both repaired, both restored'
fi
used neighbour "$other" "$(visitor)" 'at the end'
stopped_cleanly
