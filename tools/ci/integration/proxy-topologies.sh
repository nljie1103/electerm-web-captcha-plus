#!/usr/bin/env bash
# Reverse proxy repair in front of a source installation, in the Nginx
# arrangements that administrators really have (real systemd, sudo and Nginx;
# LAYOUT as in nginx-repair.sh). Each step repairs, proves the visitor's own
# address end to end, and gives the site back.
#   reported  the reported failure: conflicting server_name warnings of
#             unrelated sites, an ignored duplicate of the domain itself and
#             a certificate this host does not trust. v0.14.0 fails and rolls
#             back; this release repairs it, and WebSocket keeps working
#   shadowed  Nginx really serves the domain from another site: refused, with
#             both files and lines, and nothing changed
#   address   the site listens on one address while another site has 127.0.0.1
#   balancer  PROXY protocol from one trusted address, an upstream block and
#             included proxy headers: visitors are told apart, others cannot
#             name themselves
#   cloudflare  CF-Connecting-IP from the trusted source only, also for IPv6
#             visitors; the allowlist applies to the visitor's own address
#   domains   two domains, repaired twice, one removed later: the other still
#             repairs
#   unsupported  sites over HTTP only, under a regular expression name and with
#             a subpath: each named with its reason, alone and beside a good
#             one, and never changed. Afterwards the good site is written again
#             as a panel does and Nginx stops: status and doctor, as an
#             ordinary user without sudo and /usr/sbin, say what holds now
#   custom    (system) an Nginx of its own under /opt, run by another unit
# STEPS selects steps (default: all, in order).
set -euo pipefail
. /it/lib.sh
domain=ci.example.test
settings=$HOME/electerm-data/captcha-plus
site=$(site_path "$domain")
extra=$(dirname "$(untrusted_include_path)")
late=$extra
certs=/etc/nginx/ssl
default_steps='reported shadowed address balancer cloudflare domains unsupported'
if [ "${LAYOUT:-system}" = panel ]; then certs=/www/server/panel/vhost/cert/$domain
else late=/etc/nginx/sites-enabled; default_steps="$default_steps custom"; fi
STEPS=${STEPS:-$default_steps}
listen_file=$site
[ "${LAYOUT:-system}" = panel ] && listen_file=$(vhost_path "$domain")

visitor() { python3 /it/visitor.py "$@"; }
probe() { visitor "$1" "${2:-127.0.0.1}" 443 GET /captcha-settings/proxy-check --from 127.0.0.2 "${@:3}"; }
# run <what> <expected exit: ok|refused> <answers> <install.sh arguments...>; the output is in $log
run() {
  local what=$1 want=$2 answers=$3 status=0
  shift 3
  log=$(with_tty "$answers" bash "${INSTALLER:-$EXT_SRC}/install.sh" source "$1" --host "$HOST_DIR" --systemd electerm-web.service "${@:2}" 2>&1) || status=$?
  if [ "$want" = ok ]; then [ "$status" = 0 ] || { echo "$log"; fail "$what failed"; }
  else [ "$status" != 0 ] || { echo "$log"; fail "$what was not refused"; }; fi
}
# Restarted, not reloaded: some steps change the addresses Nginx listens on.
reload() { admin nginx -t -q 2>/dev/null || { admin nginx -t; fail 'fixture configuration invalid'; }; admin systemctl restart nginx.service; sleep 1; }
save() { admin rm -rf /root/nginx.saved; admin cp -a "$1" /root/nginx.saved; saved=$1; }
restore() { admin sh -c "rm -rf '$saved' && cp -a /root/nginx.saved '$saved'"; reload; }
revoke() { run revoke ok y revoke-repair; }
# policy <JSON settings>: the saved login policy, active after a restart
policy() {
  node --input-type=module -e "
const { openSecurityStore } = await import('$EXT_DIR/settings/store.js')
const store = openSecurityStore('$settings')
try { store.save(store.read().revision, JSON.parse(process.argv[1])) } finally { store.close() }" "$1"
  restart_host
}
restart_host() { admin systemctl restart electerm-web.service; wait_status 200 http://127.0.0.1:5577/ 60; }
# told_apart <address> <first visitor's arguments> -- <second visitor's>: two
# failed sign-ins ban the first visitor and only that one.
told_apart() {
  local address=$1 first=() got
  shift
  while [ "$1" != -- ]; do first+=("$1"); shift; done
  shift
  policy '{"ENABLE_LOGIN_IP_BAN":"1","LOGIN_IP_FAILURE_LIMIT":"2"}'
  attempt() { sleep 0.7; visitor "$domain" "$address" 443 POST /api/login --data '{"password":"wrong"}' "$@"; }
  for _ in 1 2; do got=$(attempt "${first[@]}"); [ "$got" = 401 ] || fail "failed sign-in answered $got"; done
  got=$(attempt "${first[@]}"); [ "$got" = 429 ] || fail "the banned visitor got $got"
  got=$(attempt "$@"); [ "$got" = 401 ] || fail "another visitor got $got"
}
nginx_root=/etc/nginx
[ "${LAYOUT:-system}" = panel ] && nginx_root=/www/server/panel/vhost/nginx

step 'Host behind Nginx; v0.14.0 installed'
setup_host
setup_tls_site "$domain"
password=$(sed -n 's/^SERVER_PASS=//p' "$HOST_DIR/.env")
old=$HOME/captcha-plus-v0.14.0
git -C "$EXT_SRC" rev-parse -q --verify 'refs/tags/v0.14.0^{commit}' >/dev/null || fail 'tag v0.14.0 missing from the checkout'
git clone -q --branch v0.14.0 "$EXT_SRC" "$old" 2>/dev/null
INSTALLER=$old run 'v0.14.0 install' ok y install
save "$nginx_root"

for current in $STEPS; do
case $current in
reported)
step 'The reported configuration'
admin tee "$extra/00-unrelated.conf" >/dev/null <<NGINX
server { listen 443 ssl; server_name shop.example.test; ssl_certificate $certs/ci.crt; ssl_certificate_key $certs/ci.key; return 204; }
server { listen 443 ssl; server_name shop.example.test; ssl_certificate $certs/ci.crt; ssl_certificate_key $certs/ci.key; return 204; }
NGINX
admin tee "$late/zz-duplicate.conf" >/dev/null <<NGINX
server { listen 443 ssl; server_name $domain; ssl_certificate $certs/ci.crt; ssl_certificate_key $certs/ci.key; return 404; }
NGINX
# As a CDN's origin certificate: valid, from an authority this host does not know.
admin openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=$domain" -keyout "$certs/ci.key" -out "$certs/ci.crt" 2>/dev/null
reload
grep -q "conflicting server name \"$domain\"" <<<"$(admin nginx -t 2>&1)" || fail 'control: Nginx does not warn'
before=$(admin sha256sum "$site")
INSTALLER=$old run 'v0.14.0 repair' refused y repair-ip
grep -q 'conflicting server name' <<<"$log" || { echo "$log"; fail 'control: v0.14.0 did not show the warnings'; }
[ "$(admin sha256sum "$site")" = "$before" ] || fail 'v0.14.0 left the site changed'
[ "$(probe "$domain")" = 404 ] || fail 'control: proof present'
pass 'v0.14.0: the warnings are shown, the end-to-end check fails, everything is rolled back'
run upgrade ok y upgrade
run repair ok y repair-ip
! grep -q 'conflicting server name "shop' <<<"$log" || { echo "$log"; fail 'unrelated warnings still shown'; }
grep -q "zz-duplicate.conf:1" <<<"$log" || { echo "$log"; fail 'the ignored duplicate is not named'; }
grep -q "$domain: .*Verified over HTTPS" <<<"$log" || { echo "$log"; fail 'no end-to-end result'; }
grep -q 'not one this host trusts' <<<"$log" || { echo "$log"; fail 'the untrusted certificate is not mentioned'; }
[ "$(probe "$domain")" = 204 ] || fail 'no proof after the repair'
[ "$(visitor "$domain" 127.0.0.1 443 GET /captcha-settings/proxy-check --from 127.0.0.5 --header 'X-Forwarded-For: 127.0.0.2' --header 'X-Electerm-Client-IP: 127.0.0.2')" = 404 ] || fail 'a forged address was accepted'
pass 'repaired, with only the warning that concerns this site'
told_apart 127.0.0.1 --from 127.0.0.21 -- --from 127.0.0.22 --header 'X-Forwarded-For: 127.0.0.21' --header 'X-Real-IP: 127.0.0.21'
pass 'visitors are banned one by one, whatever headers they send'
restart_host
(cd "$HOST_DIR" && node --input-type=module -e "
import https from 'node:https'
import { createRequire } from 'node:module'
const WebSocket = createRequire('$HOST_DIR/package.json')('ws')
const origin = 'https://$domain', net = { host: '127.0.0.1', servername: '$domain', rejectUnauthorized: false }
const cookie = await new Promise((resolve, reject) => {
  const req = https.request({ ...net, method: 'POST', path: '/api/login', headers: { 'Host': '$domain', origin, 'content-type': 'application/json' } }, res => res.statusCode === 200 ? resolve(res.headers['set-cookie'].map(c => c.split(';')[0]).join('; ')) : reject(new Error('login ' + res.statusCode)))
  req.on('error', reject).end(JSON.stringify({ password: process.argv[1] }))
})
const open = headers => new Promise(resolve => new WebSocket('wss://$domain/common/s', { ...net, origin, headers, lookup: (h, o, cb) => cb(null, o.all ? [{ address: '127.0.0.1', family: 4 }] : '127.0.0.1', 4) }).on('open', function () { this.terminate(); resolve('open') }).on('error', () => resolve('refused')))
if (await open({ cookie }) !== 'open') throw new Error('WebSocket with a session refused')
if (await open({}) !== 'refused') throw new Error('WebSocket without a session accepted')
process.exit(0)" "$password") || fail 'WebSocket through the repaired site'
pass 'WebSocket: open with a session, refused without'
revoke
[ "$(admin sha256sum "$site")" = "$before" ] || fail 'revoke did not restore the site'
admin rm -f "$extra/00-unrelated.conf" "$late/zz-duplicate.conf"
restore
;;

shadowed)
step 'The domain belongs to another site'
admin tee "$extra/00-first.conf" >/dev/null <<NGINX
# another application
server { listen 443 ssl; server_name other.example.test $domain; ssl_certificate $certs/ci.crt; ssl_certificate_key $certs/ci.key; return 418; }
NGINX
reload
before=$(admin sha256sum "$site" "$extra/00-first.conf")
run 'repair of a shadowed site' refused '' repair-ip
for part in "$extra/00-first.conf:2" "$(basename "$listen_file"):" 'same server_name' "$domain"; do
  grep -qF -- "$part" <<<"$log" || { echo "$log"; fail "refusal does not mention $part"; }
done
[ "$(admin sha256sum "$site" "$extra/00-first.conf")" = "$before" ] || fail 'a refused repair changed a file'
pass 'refused before any plan: both files, lines and the correction are named'
admin rm -f "$extra/00-first.conf"
restore
;;

address)
step 'The site has an address of its own; another site has 127.0.0.1'
admin sed -i 's/listen 443 ssl;/listen 127.0.0.9:443 ssl;/' "$listen_file"
admin tee "$extra/00-local.conf" >/dev/null <<NGINX
server { listen 127.0.0.1:443 ssl; server_name local.example.test; ssl_certificate $certs/ci.crt; ssl_certificate_key $certs/ci.key; return 418; }
NGINX
reload
[ "$(visitor "$domain" 127.0.0.1 443 GET /)" = 418 ] || fail 'control: 127.0.0.1 reaches the site'
run repair ok y repair-ip
[ "$(probe "$domain" 127.0.0.9)" = 204 ] || fail 'no proof at the address of the site'
pass 'verified where Nginx listens for the domain'
revoke
admin rm -f "$extra/00-local.conf"
restore
;;

balancer)
step 'Behind a load balancer that speaks PROXY protocol'
admin tee "$nginx_root/cp-proxy-headers" >/dev/null <<'NGINX'
proxy_set_header Host $host;
proxy_set_header Upgrade $http_upgrade;
proxy_set_header Connection "upgrade";
NGINX
admin tee "$listen_file" >/dev/null <<NGINX
upstream electerm_backend { server 127.0.0.1:5577; keepalive 4; }
server {
    listen 443 ssl proxy_protocol;
    server_name $domain;
    ssl_certificate $certs/ci.crt;
    ssl_certificate_key $certs/ci.key;
    set_real_ip_from 127.0.0.10;
    real_ip_header proxy_protocol;
    location / { proxy_http_version 1.1; proxy_pass http://electerm_backend; include $nginx_root/cp-proxy-headers; }
}
NGINX
reload
run repair ok y repair-ip
grep -q 'proxy_protocol' <<<"$log" || { echo "$log"; fail 'the plan does not show the trusted source'; }
told_apart 127.0.0.1 --from 127.0.0.10 --proxy 198.51.100.7 -- --from 127.0.0.10 --proxy 198.51.100.8
# Not the balancer: what it claims about itself is ignored.
told_apart 127.0.0.1 --from 127.0.0.31 --proxy 198.51.100.7 -- --from 127.0.0.32 --proxy 198.51.100.7
pass 'visitors behind the balancer are told apart; others cannot name themselves'
revoke
admin rm -f "$nginx_root/cp-proxy-headers"
restore
;;

cloudflare)
step 'Behind Cloudflare (127.0.0.10 stands in for its edge)'
admin sed -i 's|^\( *\)server_name .*|&\n\1set_real_ip_from 173.245.48.0/20;\n\1set_real_ip_from 2400:cb00::/32;\n\1set_real_ip_from 127.0.0.10;\n\1real_ip_header CF-Connecting-IP;|' "$listen_file"
reload
run repair ok y repair-ip
edge=(--from 127.0.0.10 --header)
told_apart 127.0.0.1 "${edge[@]}" 'CF-Connecting-IP: 198.51.100.7' -- "${edge[@]}" 'CF-Connecting-IP: 198.51.100.8'
told_apart 127.0.0.1 "${edge[@]}" 'CF-Connecting-IP: 2001:db8:1::7' -- "${edge[@]}" 'CF-Connecting-IP: 2001:db8:2::7'
# Not from Cloudflare: the header is ignored, the address of the connection counts.
told_apart 127.0.0.1 --from 127.0.0.31 --header 'CF-Connecting-IP: 198.51.100.7' -- --from 127.0.0.32 --header 'CF-Connecting-IP: 198.51.100.7'
pass 'IPv4 and IPv6 visitors are told apart; the header counts only from the trusted source'
policy '{"CAPTCHA_TYPE":"image","ENABLE_IP_WHITELIST":"1","IP_WHITELIST":"2001:db8:9::1"}'
sign_in() { visitor "$domain" 127.0.0.1 443 POST /api/login --data "{\"password\":\"$password\"}" "$@"; }
[ "$(sign_in "${edge[@]}" 'CF-Connecting-IP: 2001:db8:9::1')" = 200 ] || fail 'the allowlisted visitor needs a CAPTCHA'
for other in "${edge[*]} CF-Connecting-IP:2001:db8:9::2" "--from 127.0.0.31 --header CF-Connecting-IP:2001:db8:9::1"; do
  read -r from address header value <<<"$other"
  got=$(sign_in "$from" "$address" "$header" "${value/:/: }")
  [ "$got" != 200 ] || fail "signed in without a CAPTCHA: $other"
done
pass 'the allowlist applies to exactly the listed visitor, not to one who claims its address'
policy '{"CAPTCHA_TYPE":"none","ENABLE_IP_WHITELIST":"0","ENABLE_LOGIN_IP_BAN":"0"}'
revoke
restore
;;

domains)
step 'Two domains, one of them removed later'
second=second.example.test
second_file=$extra/$second.conf
admin tee "$second_file" >/dev/null <<NGINX
server { listen 443 ssl; server_name $second; ssl_certificate $certs/ci.crt; ssl_certificate_key $certs/ci.key; location / { proxy_pass http://127.0.0.1:5577; proxy_set_header Host \$host; } }
NGINX
reload
run 'authorization of both domains' ok y upgrade --web-repair
grep -q "$domain, $second" <<<"$log" || { echo "$log"; fail 'the plan does not name both domains'; }
wait_capability
enqueue_repair
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "repair: $result"; }
[ "$(probe "$domain")$(probe "$second")" = 204204 ] || fail 'one of the domains has no proof'
node -e "const s=require('$settings/online-update/status.json');if(s.repairDomains.join()!=='$domain,$second'||s.helper!=='current')process.exit(1)" || fail 'the console does not learn both domains and the helper'
pass 'one authorization, both domains proved'
run 'repair of repaired sites' ok y repair-ip
grep -q "$second: .*Verified over HTTPS" <<<"$log" || { echo "$log"; fail 'the second repair did not verify both domains'; }
pass 'sites that already carry the proof can be repaired and verified again'
admin rm -f "$second_file"
reload
run 'a check after a site was removed' ok '' verify-proxy
grep -q "$second: .*verified before, but no site of this Nginx leads to this deployment" <<<"$log" && grep -q "$domain: .*verified: two sources" <<<"$log" || { echo "$log"; fail 'the check drops the removed domain without a word'; }
run 'the check after that one' ok '' verify-proxy
! grep -q "$second" <<<"$log" || { echo "$log"; fail 'a domain that is no longer counted is named again'; }
pass 'a removed site is named once, then no longer counted'
if [ "${LAYOUT:-system}" = panel ]; then admin cp /root/nginx.saved/proxy/$domain/5d1b1b3c.conf "$site"
else admin cp /root/nginx.saved/sites-available/electerm "$site"; fi
reload
[ "$(probe "$domain")" = 404 ] || fail 'control: a regenerated site keeps the proof'
sudo -K
helper=$(echo /usr/local/lib/captcha-plus-proxy/*/helper)
grep -q '"proof": "missing"' <<<"$(sudo -n "$helper" inspect)" || fail "inspect: $(sudo -n "$helper" inspect)"
wait_capability  # the host service may have looked while Nginx was restarting
enqueue_repair
sleep 3
result=$(wait_repair)
[ "${result%% *}" = succeeded ] || { worker_journal; fail "repair after a removal: $result"; }
[ "$(probe "$domain")" = 204 ] || fail 'no proof after the second repair'
pass 'a removed domain does not keep the other one from its repair'
revoke
restore
;;

unsupported)
step 'Sites the repair cannot handle; a site changed after its repair'
cli=$HOME/.local/bin/electerm-captcha
said() { local text; for text in "${@:2}"; do grep -qF "$text" <<<"$1" || { echo "$1"; fail "not said: $text"; }; done; }
ordinary() { sudo -K; env PATH=/usr/local/bin:/usr/bin:/bin "$cli" --lang en "$@" </dev/null 2>&1 || true; }
reasons=('HTTP only; it has no HTTPS listener' 'names its hosts only by a regular expression' 'proxies only a subpath to the service')
run upgrade ok y upgrade
admin tee "$extra/kinds.conf" >/dev/null <<NGINX
server { listen 80; server_name plain.example.test; location / { proxy_pass http://127.0.0.1:5577; } }
server { listen 443 ssl; server_name ~^ci[0-9]+\.example\.test\$; ssl_certificate $certs/ci.crt; ssl_certificate_key $certs/ci.key; location / { proxy_pass http://127.0.0.1:5577; } }
server { listen 443 ssl; server_name sub.example.test; ssl_certificate $certs/ci.crt; ssl_certificate_key $certs/ci.key; location /ssh/ { proxy_pass http://127.0.0.1:5577/; } }
NGINX
kinds=$(admin sha256sum "$extra/kinds.conf")
original=$(admin cat "$site")
admin truncate -s 0 "$site"
reload
run 'a repair with only such sites' refused y repair-ip
said "$log" 'none the repair can handle; nothing was changed' "${reasons[@]}" plain.example.test sub.example.test
expect_confirmations 0 "$log" 'a repair with only such sites'
admin tee "$site" >/dev/null <<<"$original"
reload
run 'a repair beside them' ok y repair-ip
said "$log" "${reasons[@]}"
[ "$(probe "$domain")" = 204 ] || fail 'the good site was not repaired'
[ "$(admin sha256sum "$extra/kinds.conf")" = "$kinds" ] || fail 'a site that cannot be repaired was changed'
pass 'three kinds named with their reasons, alone and beside a good site, and left alone'
out=$(ordinary status)
sed 's/^/    | /' <<<"$out"
said "$out" 'Verified (holds now' "$domain"
out=$(ordinary doctor)
sed 's/^/    | /' <<<"$out"
said "$out" 'Nginx: running'
admin tee "$site" >/dev/null <<<"$original"
reload
said "$(ordinary status)" 'No longer valid' 'answers, but no longer with a valid private proof'
said "$(ordinary doctor)" 'answers, but no longer with a valid private proof'
admin systemctl stop nginx.service
said "$(ordinary status)" 'Cannot be confirmed now'
out=$(ordinary doctor)
said "$out" 'installed but not running' "$domain: it cannot be reached over HTTPS on this host" 'check that the site and Nginx can be reached' 'no reason to repair again'
admin systemctl start nginx.service
pass 'without sudo: verified while it holds, no longer valid after a rewrite, not confirmed while Nginx stands'
revoke
restore
;;

custom)
step 'An Nginx of its own under /opt, run by another unit'
admin systemctl disable --now nginx.service >/dev/null 2>&1
admin sh -c "mkdir -p /opt/edge/sbin /opt/edge/conf/sites /opt/edge/logs && cp /usr/sbin/nginx /opt/edge/sbin/nginx && cp $site /opt/edge/conf/sites/electerm.conf"
admin tee /opt/edge/conf/nginx.conf >/dev/null <<'NGINX'
pid logs/nginx.pid;
error_log logs/error.log;
events { worker_connections 256; }
http { access_log off; include sites/*.conf; }
NGINX
admin tee /etc/systemd/system/edge-proxy.service >/dev/null <<'UNIT'
[Service]
Type=forking
ExecStart=/opt/edge/sbin/nginx -p /opt/edge/ -c conf/nginx.conf
[Install]
WantedBy=multi-user.target
UNIT
admin systemctl daemon-reload
admin systemctl start edge-proxy.service
master=$(pgrep -f '^nginx: master process /opt/edge')
run repair ok y repair-ip
grep -q '/opt/edge/conf/sites/electerm.conf (custom)' <<<"$log" || { echo "$log"; fail 'the plan does not name the custom site'; }
[ "$(probe "$domain")" = 204 ] || fail 'no proof through the custom Nginx'
[ "$(pgrep -f '^nginx: master process /opt/edge')" = "$master" ] || fail 'the custom Nginx was replaced instead of reloaded'
told_apart 127.0.0.1 --from 127.0.0.21 -- --from 127.0.0.22
revoke
[ "$(admin cat /opt/edge/conf/sites/electerm.conf)" = "$(admin cat "$site")" ] || fail 'revoke did not restore the custom site'
admin systemctl stop edge-proxy.service
pass 'repaired, reloaded in place and given back without nginx.service'
;;

*) fail "unknown step $current" ;;
esac
done
