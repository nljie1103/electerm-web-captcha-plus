#!/usr/bin/env bash
# The five commercial CAPTCHAs, on the sign-in page and in the console's test,
# with the ordinary build in a source installation (vendor-login) and in Docker
# (docker-vendor-login). The vendors are SIMULATED: vendor-server.js answers
# at their names inside this disposable environment only, vendor-widgets.js
# stands in for their widgets, and the credentials are made up here. So this
# shows how the extension and its pages behave, not that a genuine vendor
# accepts a site: that needs a person and real keys.
#
# For each vendor and surface: shown, a refused and an outdated answer
# explained, retried alone, verified; on the sign-in page also expired while the
# others still hold, and signed in after that. One "ROW" line each.
set -euo pipefail
[ -z "${TRACE:-}" ] || set -x
. /it/lib.sh
domain=ci.example.test
names='challenges.cloudflare.com api.hcaptcha.com recaptchaenterprise.googleapis.com gcaptcha4.geetest.com captcha.tencentcloudapi.com'
work=${WORK:-$HOME}/vendors
mkdir -p "$work"

step "Made-up credentials and certificates ($DEPLOY)"
node -e '
const { randomBytes, randomUUID } = require("node:crypto")
const hex = n => randomBytes(n).toString("hex"), hostname = process.argv[1]
console.log(JSON.stringify({
  CAPTCHA_TYPE: "turnstile,recaptcha,hcaptcha,tencent,geetest", CAPTCHA_VALIDITY_SECONDS: "60", RATE_LIMIT_ENABLED: "0",
  TURNSTILE_SITE_KEY: "0x4" + hex(10), TURNSTILE_SECRET_KEY: "0x4" + hex(16), TURNSTILE_HOSTNAME: hostname,
  HCAPTCHA_SITE_KEY: randomUUID(), HCAPTCHA_SECRET_KEY: "ES_" + hex(16), HCAPTCHA_HOSTNAME: hostname,
  RECAPTCHA_PROJECT_ID: "simulated-project", RECAPTCHA_SITE_KEY: "6L" + hex(19), RECAPTCHA_API_KEY: "AIza" + hex(17), RECAPTCHA_HOSTNAME: hostname,
  TENCENT_APP_ID: "190000001", TENCENT_APP_SECRET: hex(12), TENCENT_SECRET_ID: "AKID" + hex(16), TENCENT_SECRET_KEY: hex(16), TENCENT_HOSTNAME: hostname,
  GEETEST_ID: hex(16), GEETEST_KEY: hex(16), GEETEST_HOSTNAME: hostname
}))' "$domain" >"$work/settings.json"
(
  cd "$work"
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj '/CN=Simulated CA' -keyout ca.key -out ca.crt 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=$domain" -keyout site.key -out site.csr 2>/dev/null
  printf 'subjectAltName=DNS:%s' "$domain" >san.ext
  for name in $names; do printf ',DNS:%s' "$name" >>san.ext; done
  openssl x509 -req -in site.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 2 -extfile san.ext -out site.crt 2>/dev/null
)
cp /it/vendor-server.js "$work/vendor-server.js"
chmod -R a+rX "$work"

if [ "$DEPLOY" = source ]; then
  # The host resolves the vendors' names to itself; only its unit trusts the
  # throwaway authority.
  for name in $names; do echo "127.0.0.1 $name"; done | admin tee -a /etc/hosts >/dev/null
  admin systemd-run --quiet --unit=vendor-services "$(command -v node)" "$work/vendor-server.js" 443 "$work/site.crt" "$work/site.key" "$work/settings.json" 127.0.0.1 </dev/null
  setup_host
  admin mkdir -p /etc/systemd/system/electerm-web.service.d </dev/null
  printf '[Service]\nEnvironment=NODE_EXTRA_CA_CERTS=%s/ca.crt\n' "$work" | admin tee /etc/systemd/system/electerm-web.service.d/90-ci-vendors.conf >/dev/null
  admin systemctl daemon-reload </dev/null
  with_tty y bash "$EXT_SRC/install.sh" source install --host "$HOST_DIR" --systemd electerm-web.service >"$work/install.log" 2>&1 || { cat "$work/install.log"; fail 'install failed'; }
  save() { node --input-type=module -e "const s=(await import('$EXT_DIR/settings/store.js')).openSecurityStore('$HOME/electerm-data/captcha-plus');s.save(s.read().revision,JSON.parse(process.argv[1]));s.close()" "$(cat "$work/settings.json")"; }
  restart() { admin systemctl restart electerm-web.service </dev/null; }
  version() { installed_version "$EXT_DIR"; }
  port=5577 password=$(sed -n 's/^SERVER_PASS=//p' "$HOST_DIR/.env")
  # The simulator has 443 of the loopback address; the site has the others.
  listen=$(hostname -I | awk '{print $1}')
else
  : "${WORK:?}" "${ELECTERM_WEB_TAG:?}"
  admin() { "$@"; } # root already
  listen=127.0.0.1
  project=captcha-plus-vendors-$(head -c 4 /dev/urandom | od -An -tx1 | tr -d ' \n')
  compose=$WORK/main/docker-compose.yaml
  image=zxdong262/electerm-web:$ELECTERM_WEB_TAG
  password=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')
  port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
  dc() { docker compose -f "$compose" -p "$project" "$@"; }
  cleanup() {
    systemctl list-units --all --plain --no-legend 'captcha-plus-agent-*' 2>/dev/null | awk '{print $1}' | xargs -r systemctl disable --now >/dev/null 2>&1 || true
    dc down --volumes --remove-orphans >/dev/null 2>&1 || true
  }
  trap cleanup EXIT
  git config --global --add safe.directory '*'
  mkdir -p "$(dirname "$compose")"
  aliases=$(for name in $names; do printf '%s, ' "$name"; done)
  cat >"$compose" <<YAML
name: $project
services:
  electerm-web:
    image: $image
    init: true
    restart: unless-stopped
    ports:
      - "127.0.0.1:$port:5577"
    environment:
      HOST: "0.0.0.0"
      ENABLE_AUTH: "1"
      SERVER_PASS: "$password"
      DB_PATH: /home/electerm/data
      NODE_EXTRA_CA_CERTS: /ci/ca.crt
    volumes:
      - data:/home/electerm/data
      - $work/ca.crt:/ci/ca.crt:ro
  vendors:
    image: $image
    user: "0"
    entrypoint: [node, /ci/vendor-server.js, "443", /ci/site.crt, /ci/site.key, /ci/settings.json]
    volumes:
      - $work:/ci:ro
    networks:
      default:
        aliases: [${aliases%, }]
volumes:
  data:
YAML
  dc up -d --quiet-pull >/dev/null 2>&1
  wait_status 200 "http://127.0.0.1:$port/" 180
  bash /src/install.sh docker install --compose-file "$compose" --service electerm-web --yes >"$work/install.log" 2>&1 || { cat "$work/install.log"; fail 'install failed'; }
  save() { dc exec -T electerm-web node --input-type=module -e "const s=(await import('/opt/electerm-captcha-plus/settings/store.js')).openSecurityStore('/home/electerm/data/captcha-plus');s.save(s.read().revision,JSON.parse(process.argv[1]));s.close()" "$(cat "$work/settings.json")"; }
  restart() { dc restart electerm-web >/dev/null 2>&1; }
  version() { dc exec -T electerm-web node -p 'require("/opt/electerm-captcha-plus/package.json").version'; }
fi
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
save
restart
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120

admin mkdir -p /etc/nginx/ssl </dev/null
admin cp "$work/site.crt" "$work/site.key" /etc/nginx/ssl/ </dev/null
admin tee /etc/nginx/conf.d/vendors.conf >/dev/null <<NGINX
server {
    listen $listen:443 ssl;
    server_name $domain;
    ssl_certificate /etc/nginx/ssl/site.crt;
    ssl_certificate_key /etc/nginx/ssl/site.key;
    location / {
        proxy_pass http://127.0.0.1:$port;
        proxy_http_version 1.1;
        proxy_set_header Host \$host;
        proxy_set_header Upgrade \$http_upgrade;
        proxy_set_header Connection "upgrade";
    }
}
NGINX
admin nginx -t -q </dev/null && admin systemctl reload nginx.service </dev/null
wait_site "https://$domain/" -k --resolve "$domain:443:$listen"
grep -qi unauthorized <<<"$(curl -sk --max-time 10 --noproxy '*' --resolve "$domain:443:$listen" "https://$domain/captcha-settings/")" || fail 'control: Nginx does not lead to the deployment'
pass "CAPTCHA Plus v$(version) with all five vendors required, simulated"

browser() { BROWSER_ADDRESS=$listen BROWSER_PASSWORD=$password node /it/ask-browser.js "$@"; }
for surface in vendor-login vendor-console; do
  step "SIMULATED vendors: $surface ($DEPLOY)"
  browser "$surface" "$domain" "$DEPLOY" 60 >"$work/$surface.log" 2>&1 || { cat "$work/$surface.log"; fail "$surface failed"; }
  cat "$work/$surface.log"
  [ "$(grep -c "ROW $DEPLOY ${surface#vendor-} " "$work/$surface.log")" = 5 ] || fail "$surface: not five results"
done
pass "ten simulated vendor cases for the $DEPLOY deployment"
