#!/usr/bin/env bash
# Docker host components on a BT/aaPanel-style root host (run.sh docker-host):
# a privileged systemd container sharing the test machine's network and
# Docker engine (sibling containers; $WORK has the same path on both), with
# the panel's Nginx layout listening on loopback only.
#   migrate   v0.8.2 (the override file of releases before persistence) as
#             deployed on a panel host, upgraded as root with online update:
#             CAPTCHA Plus moves into the panel's own Compose file (backed
#             up, nothing else changed), the override is retired, the host
#             agent runs, the container gets only its private request folder
#             (no socket)
#   persist   a panel rebuild (docker compose up --force-recreate), an image
#             update, a container restart keep CAPTCHA Plus; an image that
#             would not enforce it does not serve sign-in
#   repair    console repair is refused until authorized; authorize-repair
#             grants one expiring repair; the console's own queue code
#             submits it; Nginx, proxy trust and the restart are verified end
#             to end; the grant cannot be replayed; forged headers sent
#             straight to the published port are not trusted
#   separate  terminal repair without a console grant; online update and the
#             console repair are withdrawn one at a time and leave the
#             repaired sites and the guard alone; restart; backup and restore
#   update    a genuine online update between two controlled releases from
#             a local release source (test-only agent setting), started
#             through the console's queue code
#   guard     the panel rewriting the Compose file without the CAPTCHA Plus
#             lines and recreating the container: the agent restores both
#   revoke    revoke restores Nginx and removes trust; uninstall removes the
#             agent and gives back the Compose file as it was
#   create    a new Docker deployment with its permissions in one plan, then
#             the complete uninstallation of only that deployment
set -euo pipefail
. /it/lib.sh
: "${WORK:?}" "${ELECTERM_WEB_TAG:?}"
domain=ci.example.test
# A second domain in front of the same deployment (handover §13).
alias=www.ci.example.test
project="captcha-plus-dh-$$"
compose_dir=$WORK/www/server/panel/data/compose/example-project
compose=$compose_dir/docker-compose.yaml
home=$compose_dir/.captcha-plus-electerm-web
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
release=$WORK/release.git
dc() { docker compose -f "$compose" -p "$project" "$@"; }
official=zxdong262/electerm-web:$ELECTERM_WEB_TAG
next_image=zxdong262/electerm-web:it-next-$$
broken_image=zxdong262/electerm-web:it-broken-$$
cleanup() {
  systemctl list-units --all --plain --no-legend 'captcha-plus-agent-*' 2>/dev/null | awk '{print $1}' | xargs -r systemctl disable --now >/dev/null 2>&1 || true
  dc down --volumes --remove-orphans >/dev/null 2>&1 || true
  [ ! -f "$WORK/fresh/compose.yml" ] || docker compose -f "$WORK/fresh/compose.yml" down --volumes --remove-orphans >/dev/null 2>&1 || true
  docker rmi "$next_image" "$broken_image" >/dev/null 2>&1 || true
}
trap cleanup EXIT
git config --global --add safe.directory '*'

step 'Two controlled releases in a local, root-owned release source'
src=$WORK/src
git clone -q /src "$src"
git -C "$src" -c user.name=CI -c user.email=ci@example.test checkout -q -b controlled
# Signed as releases are, with a throwaway key only this test source uses.
test_key=
make_release() {
  local version=$1
  node -e "const f='$src/package.json',p=require(f);p.version='$version';require('fs').writeFileSync(f,JSON.stringify(p,null,2)+'\n')"
  git -C "$src" -c user.name=CI -c user.email=ci@example.test commit -q -am "release $version"
  test_key=$(python3 "$src/test/release_signing.py" "$src" "v$version" "$(git -C "$src" rev-parse HEAD)" integration)
}
make_release 90.0.0
make_release 90.0.1
git init -q --bare "$release"
git -C "$src" push -q "$release" v90.0.0 v90.0.1
chmod -R go-w "$release"
git -C "$src" -c advice.detachedHead=false checkout -q v90.0.0
[ -n "$test_key" ] || fail 'no test release key'
pass 'v90.0.0 and v90.0.1 tagged and signed'

step "Official image $ELECTERM_WEB_TAG under Compose in the panel's compose directory"
mkdir -p "$compose_dir"
cat > "$compose" <<YAML
name: $project
services:
  electerm-web:
    image: zxdong262/electerm-web:$ELECTERM_WEB_TAG
    init: true
    restart: unless-stopped
    ports:
      - "127.0.0.1:$port:5577"
    environment:
      HOST: "0.0.0.0"
      ENABLE_AUTH: "1"
      SERVER_PASS: "$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')"
      DB_PATH: /home/electerm/data
    volumes:
      - data:/home/electerm/data
volumes:
  data:
YAML
cp "$compose" "$WORK/compose.before"
dc up -d --quiet-pull >/dev/null
wait_status 200 "http://127.0.0.1:$port/" 180

step 'v0.8.2, the release before persistence, installed as root (override file)'
legacy=$WORK/v0.8.2
git -C /src rev-parse -q --verify 'refs/tags/v0.8.2^{commit}' >/dev/null || fail 'tag v0.8.2 missing from the checkout'
git clone -q --branch v0.8.2 /src "$legacy" 2>/dev/null
bash "$legacy/install.sh" docker install --compose-file "$compose" --yes >"$WORK/legacy.log" 2>&1 || { cat "$WORK/legacy.log"; fail 'v0.8.2 install failed'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
[ -f "$home/compose.override.json" ] || fail 'v0.8.2 wrote no override'
cmp -s "$compose" "$WORK/compose.before" || fail 'v0.8.2 changed the Compose file'
pass 'v0.8.2 registered through its override file'

step 'Upgrade as root with online update (one plan, accepted with --yes)'
bash "$src/install.sh" docker upgrade --compose-file "$compose" --online-update --yes >"$WORK/install.log" 2>&1 || { cat "$WORK/install.log"; fail 'upgrade failed'; }
grep -q 'compose.override.json' "$WORK/install.log" || { cat "$WORK/install.log"; fail 'override migration not in the plan'; }
grep -q 'Host agent: running' "$WORK/install.log" || { cat "$WORK/install.log"; journalctl -u 'captcha-plus-agent-*' --no-pager | tail -40; fail 'host agent not started'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
unit=$(systemctl list-units --plain --no-legend 'captcha-plus-agent-*' | awk '{print $1}')
[ -n "$unit" ] && systemctl is-active --quiet "$unit" || fail 'agent unit inactive'
grep -q '^User=root$' "/etc/systemd/system/$unit" && grep -q '^NoNewPrivileges=yes$' "/etc/systemd/system/$unit" || fail 'agent unit not hardened as expected'
grep -q '^      # BEGIN Electerm Web CAPTCHA Plus' "$compose" || fail 'not registered in the Compose file'
diff <(sed '/# BEGIN Electerm Web CAPTCHA Plus/,/# END Electerm Web CAPTCHA Plus/d' "$compose") "$WORK/compose.before" >/dev/null || fail 'the Compose file changed outside the CAPTCHA Plus lines'
cmp -s "$(find "$home/backups" -name 'docker-compose.yaml.*.before-registration' | head -1)" "$WORK/compose.before" || fail 'no backup of the Compose file'
[ ! -e "$home/compose.override.json" ] && [ -n "$(find "$home/backups" -name 'compose.override.json-backup-*')" ] || fail 'override not retired to backups/'
[ "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project.config_files"}}' "$(dc ps -q electerm-web)")" = "$compose" ] || fail 'container not created from the Compose file alone'
cid=$(dc ps -q electerm-web)
mounts=$(docker inspect --format '{{range .Mounts}}{{.Destination}}={{.RW}} {{end}}' "$cid")
grep -q '/home/electerm/data/captcha-plus/online-update=true' <<<"$mounts" || fail "request folder not mounted: $mounts"
! grep -q 'docker.sock' <<<"$mounts" || fail 'docker socket reached the container'
[ "$(docker inspect --format '{{.HostConfig.Privileged}}' "$cid")" = false ] || fail 'container privileged'
cuid=$(dc exec -T electerm-web node -e 'console.log(process.getuid())')
[ "$(stat -c %u:%a "$home/queue")" = "$cuid:700" ] && [ "$(stat -c %u:%a "$home/agent")" = 0:700 ] && [ "$(stat -c %u:%a "$home/host")" = 0:750 ] || fail 'host state ownership'
status() { node -e "const s=require('$home/queue/status.json');console.log(String(s[process.argv[1]]===undefined?'':typeof s[process.argv[1]]==='object'?JSON.stringify(s[process.argv[1]]):s[process.argv[1]]))" "$1"; }
[ "$(status deployment)" = docker ] && [ "$(status capabilities)" = '{"update":true,"repair":"none","guard":true}' ] || fail "status: $(cat "$home/queue/status.json")"
pass 'registered in the Compose file only; agent: root, hardened; container: request folder only, not privileged, no socket'

step 'Management command for root: /usr/local/bin/electerm-captcha, read-only commands change nothing'
cli=/usr/local/bin/electerm-captcha
[ "$(stat -c %U:%G:%a "$cli")" = root:root:755 ] && grep -q 'electerm-captcha-plus management command' <<<"$(sed -n 2p "$cli")" || fail 'management command not installed for root'
grep -q 'Open the management menu at any time: electerm-captcha' "$WORK/install.log" || { cat "$WORK/install.log"; fail 'success message missing'; }
[ -z "$(find "$home/extension/scripts" "$home/extension/install.sh" \( -perm -0020 -o -perm -0002 \) -print -quit)" ] || fail 'installed code writable by group or others'
before=$(sha256sum "$compose" "$home/deployment.json" 2>/dev/null; dc ps -q electerm-web)
out=$("$cli" --lang en status </dev/null 2>&1) || { echo "$out"; fail 'status failed'; }
grep -q "Docker Compose .*$compose" <<<"$out" && grep -q "CAPTCHA Plus: v$(node -p "require('$home/extension/package.json').version")" <<<"$out" && grep -q 'Nginx Web Repair Authorization: Unauthorized' <<<"$out" || { echo "$out"; fail 'status output'; }
grep -q '^electerm-captcha (Electerm Web CAPTCHA Plus) v' <<<"$("$cli" --lang en version </dev/null)" || fail 'version'
"$cli" --lang en doctor </dev/null >"$WORK/doctor.log" 2>&1 || { cat "$WORK/doctor.log"; fail 'doctor failed'; }
"$cli" --lang en logs service -n 5 </dev/null >/dev/null 2>&1 || fail 'logs failed'
[ "$before" = "$(sha256sum "$compose" "$home/deployment.json" 2>/dev/null; dc ps -q electerm-web)" ] || fail 'a read-only command changed the deployment'
status=0
"$cli" --lang en restart </dev/null >"$WORK/restart.log" 2>&1 || status=$?
[ "$status" = 1 ] && grep -q 'Confirmation needed' "$WORK/restart.log" || { cat "$WORK/restart.log"; fail 'restart without confirmation was not refused'; }
pass 'root command installed; status, version, doctor and logs read-only; restart needs confirmation'

has_extension() {
  local id
  id=$(dc ps -q electerm-web)
  [ -n "$id" ] && grep -q '/opt/electerm-captcha-plus ' <<<"$(docker inspect --format '{{range .Mounts}}{{.Destination}} {{end}}' "$id")"
}
loaded() { has_extension || fail "${1:-container} runs without CAPTCHA Plus"; }
# derive <tag> [shell command run in the image first]: a new image from the official one.
derive() {
  local tag=$1 script=${2:-true} entry cmd id
  entry=$(docker image inspect --format '{{json .Config.Entrypoint}}' "$official")
  cmd=$(docker image inspect --format '{{json .Config.Cmd}}' "$official")
  [ "$entry" = null ] && entry='[]'
  [ "$cmd" = null ] && cmd='[]'
  id=$(docker create --entrypoint sh "$official" -c "$script")
  docker start -a "$id" >/dev/null
  docker commit --change "ENTRYPOINT $entry" --change "CMD $cmd" --change "LABEL ci.derived=$tag" "$id" "$tag" >/dev/null
  docker rm "$id" >/dev/null
}

step 'Persistence: a panel rebuild (Compose file alone) keeps CAPTCHA Plus'
dc up -d --force-recreate --wait >/dev/null 2>&1
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
loaded 'the rebuilt container'
pass 'recreated from the Compose file: CAPTCHA Plus loaded'

step 'Persistence: an image update keeps CAPTCHA Plus'
derive "$next_image"
sed -i "s#image: $official#image: $next_image#" "$compose"
dc up -d --wait >/dev/null 2>&1
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
loaded 'the updated container'
[ "$(docker inspect --format '{{.Config.Image}}' "$(dc ps -q electerm-web)")" = "$next_image" ] || fail 'image not updated'
pass 'new image: CAPTCHA Plus loaded'

step 'Persistence: an image that would not enforce CAPTCHA Plus does not serve sign-in'
derive "$broken_image" "sed -i 's/loginExtension\\.beforePassword/loginExtension.removedHook/g' src/app/lib/browser-auth.js"
sed -i "s#image: $next_image#image: $broken_image#" "$compose"
dc up -d >/dev/null 2>&1 || true
sleep 20
for _ in $(seq 10); do
  code=$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --noproxy '*' "http://127.0.0.1:$port/" || true)
  [ "$code" = 000 ] || fail "the incompatible image serves HTTP $code"
  sleep 1
done
grep -q 'would not enforce CAPTCHA Plus' <<<"$(docker logs "$(dc ps -a -q electerm-web)" 2>&1)" || fail 'refusal not logged'
sed -i "s#image: $broken_image#image: $official#" "$compose"
dc up -d --wait >/dev/null 2>&1
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
pass 'refused to start (fail closed); the official image serves CAPTCHA Plus again'

step 'Persistence: a container restart keeps CAPTCHA Plus'
docker restart "$(dc ps -q electerm-web)" >/dev/null
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
loaded 'the restarted container'
pass 'restarted: CAPTCHA Plus loaded'

console() { dc exec -T electerm-web node --input-type=module -e "const q=(await import('/opt/electerm-captcha-plus/settings/update-queue.js')).createUpdateQueue('/home/electerm/data/captcha-plus');$1"; }
wait_job() {
  local op=$1 out=
  for _ in $(seq 300); do
    out=$(console "const s=q.status();console.log(s.operation==='$op'&&['succeeded','failed'].includes(s.state)?s.state+' '+(s.errorCode||''):'pending')" 2>/dev/null || echo pending)
    case $out in succeeded*|failed*) echo "$out"; return 0;; esac
    sleep 2
  done
  echo timeout
}

step 'Nginx (panel layout, loopback listeners) proxies the domain'
certs=/www/server/panel/vhost/cert/$domain
mkdir -p "$certs" /www/server/panel/vhost/nginx/proxy/$domain /www/server/panel/vhost/nginx/proxy/$alias
(
  cd "$WORK"
  openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj '/CN=Integration Test CA' -keyout ca.key -out ca.crt 2>/dev/null
  openssl req -newkey rsa:2048 -nodes -subj "/CN=$domain" -keyout site.key -out site.csr 2>/dev/null
  printf 'subjectAltName=DNS:%s,DNS:%s\n' "$domain" "$alias" > san.ext
  openssl x509 -req -in site.csr -CA ca.crt -CAkey ca.key -CAcreateserial -days 2 -extfile san.ext -out site.crt 2>/dev/null
  install -m 0644 ca.crt /usr/local/share/ca-certificates/integration-test-ca.crt
  update-ca-certificates >/dev/null 2>&1
  install -m 0644 site.crt "$certs/fullchain.pem"
  install -m 0600 site.key "$certs/privkey.pem"
)
for name in "$domain" "$alias"; do
cat > "/www/server/panel/vhost/nginx/$name.conf" <<NGINX
server
{
    listen 127.0.0.1:80;
    listen 127.0.0.1:443 ssl;
    server_name $name;
    ssl_certificate $certs/fullchain.pem;
    ssl_certificate_key $certs/privkey.pem;
    include /www/server/panel/vhost/nginx/proxy/$name/*.conf;
}
NGINX
cat > "/www/server/panel/vhost/nginx/proxy/$name/electerm.conf" <<NGINX
location ^~ /
{
    proxy_pass http://127.0.0.1:$port;
    proxy_set_header Host \$host;
    proxy_set_header X-Real-IP \$remote_addr;
    proxy_set_header X-Forwarded-For \$proxy_add_x_forwarded_for;
    proxy_http_version 1.1;
    proxy_set_header Upgrade \$http_upgrade;
    proxy_set_header Connection "upgrade";
}
NGINX
done
nginx -t >/dev/null 2>&1 && systemctl reload nginx.service
probe=(--resolve "$domain:443:127.0.0.1" --interface 127.0.0.2)
probe_alias=(--resolve "$alias:443:127.0.0.1" --interface 127.0.0.2)
wait_site "https://$domain/" "${probe[@]}"
expect_status 404 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
expect_status 404 "https://$alias/captcha-settings/proxy-check" "${probe_alias[@]}"

step 'Console repair is refused before authorization'
out=$(console "try{q.enqueueRepair();console.log('queued')}catch{console.log('refused')}")
[ "$out" = refused ] || fail "unauthorized repair was queued: $out"
pass 'no grant: refused by the console queue'

step 'authorize-repair: one expiring, single-use grant for both domains of the deployment (BaoTa compose path)'
bash "$src/install.sh" docker authorize-repair --compose-file "$compose" --grant-hours 2 --yes >"$WORK/auth.log" 2>&1 || { cat "$WORK/auth.log"; fail 'authorize failed'; }
for _ in $(seq 20); do [ "$(status repairDomain)" = "$domain" ] && break; sleep 1; done
[ "$(status repairDomain)" = "$domain" ] || fail "grant not reported: $(cat "$home/queue/status.json")"
[ ! -e "$home/host/proxy-trust.env" ] || fail 'trust configured before repair'
grep -q 'the Nginx configuration was not changed' "$WORK/auth.log" || { cat "$WORK/auth.log"; fail 'the grant does not say that it is only that'; }
# Run out before it was used: nothing can be started with it, and nothing was.
cp -p "$home/agent/capabilities.json" "$WORK/capabilities.kept"
python3 - "$home/agent/capabilities.json" <<'PY'
import json, sys, time
data = json.load(open(sys.argv[1]))
data['repair'].update(issuedAt=int(time.time()) - 7200, expiresAt=int(time.time()) - 60)
with open(sys.argv[1], 'w') as out: json.dump(data, out)
PY
for _ in $(seq 30); do grep -q '"repair":"expired"' <<<"$(status capabilities)" && break; sleep 1; done
grep -q '"repair":"expired"' <<<"$(status capabilities)" || fail "the expired grant: $(status capabilities)"
[ "$(console "try{q.enqueueRepair();console.log('queued')}catch{console.log('refused')}")" = refused ] || fail 'an expired grant was accepted'
grep -q 'Nginx Web Repair Authorization: Expired' <<<"$(electerm-captcha --lang en --no-color --deployment "$compose" status 2>&1)" || fail 'the terminal does not say that it expired'
cp -p "$WORK/capabilities.kept" "$home/agent/capabilities.json"
for _ in $(seq 20); do [ "$(status repairDomain)" = "$domain" ] && break; sleep 1; done
pass 'grant usable; expired it is refused; nothing changed in Nginx or the container yet'

step 'Repair submitted through the console queue code'
console 'q.enqueueRepair()' >/dev/null
result=$(wait_job repair-ip)
[ "${result%% *}" = succeeded ] || { journalctl -u "$unit" --no-pager | tail -40; fail "repair: $result"; }
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
cid=$(dc ps -q electerm-web)
gw=$(docker inspect --format '{{range .NetworkSettings.Networks}}{{.Gateway}}{{end}}' "$cid")
grep -qx "PLUS_TRUSTED_PROXY_IPS=$gw" "$home/host/proxy-trust.env" || fail 'gateway trust missing'
[ "$(stat -c %u:%a "$home/host/proxy-trust.env")" = 0:640 ] || fail 'proxy trust not root-owned read-only'
grep -q 'captcha-plus-nginx' "/www/server/panel/vhost/nginx/proxy/$domain/electerm.conf" || fail 'include missing'
expect_status 204 "https://$alias/captcha-settings/proxy-check" "${probe_alias[@]}"
grep -q 'captcha-plus-nginx' "/www/server/panel/vhost/nginx/proxy/$alias/electerm.conf" || fail 'include missing for the second domain'
grep -q "https://$domain, https://$alias" "$WORK/auth.log" || { cat "$WORK/auth.log"; fail 'the plan did not name both domains'; }
! grep -q 'Several HTTPS sites' "$WORK/auth.log" || fail 'a domain was offered as a separate deployment'
pass "end-to-end on both domains: client verified through Nginx; trusted proxy = $gw + token"

step 'The grant cannot be replayed'
[ "$(status capabilities)" = '{"update":true,"repair":"consumed","guard":true}' ] || fail "grant not consumed: $(status capabilities)"
out=$(console "try{q.enqueueRepair();console.log('queued')}catch{console.log('refused')}")
[ "$out" = refused ] || fail 'consumed grant accepted again'
pass 'consumed: refused'

step 'Forged headers straight to the published port are not trusted'
token=$(sed -n 's/^PLUS_TRUSTED_PROXY_TOKEN=//p' "$home/host/proxy-trust.env")
expect_status 404 "http://127.0.0.1:$port/captcha-settings/proxy-check" -H 'X-Electerm-Client-IP: 127.0.0.2' -H "X-Electerm-Proxy-Token: $(printf 'f%.0s' $(seq 64))"
expect_status 404 "http://127.0.0.1:$port/captcha-settings/proxy-check" -H 'X-Forwarded-For: 127.0.0.2'
[ -n "$token" ] && pass 'without the private proof the gateway peer proves nothing'

journal() { journalctl -u "$unit" --no-pager; }
step 'Separate permissions: terminal repair, console repair and online update'
action() { bash "$src/install.sh" docker "$1" --compose-file "$compose" --yes "${@:2}" >"$WORK/$1.log" 2>&1 || { cat "$WORK/$1.log"; journal | tail -30; fail "$1 failed"; }; }
expect_capabilities() {
  for _ in $(seq 20); do [ "$(status capabilities)" = "$1" ] && return 0; sleep 1; done
  fail "$2: $(status capabilities)"
}
proved() {
  expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
  expect_status 204 "https://$alias/captcha-settings/proxy-check" "${probe_alias[@]}"
}
action repair-ip
grep -q "$domain: .*Verified over HTTPS" "$WORK/repair-ip.log" && grep -q "$alias: .*Verified over HTTPS" "$WORK/repair-ip.log" || { cat "$WORK/repair-ip.log"; fail 'terminal repair did not verify each domain'; }
expect_capabilities '{"update":true,"repair":"consumed","guard":true}' 'a terminal repair changed the console grant'
action authorize-repair
expect_capabilities '{"update":true,"repair":"usable","guard":true}' 'console repair not granted'
sites=$(cat /www/server/panel/vhost/nginx/proxy/*/electerm.conf "$home/host/proxy-trust.env" | sha256sum)
action revoke-web-repair
expect_capabilities '{"update":true,"repair":"none","guard":true}' 'console repair not withdrawn alone'
out=$(console "try{q.enqueueRepair();console.log('queued')}catch{console.log('refused')}")
[ "$out" = refused ] || fail 'a withdrawn grant was used'
action authorize-repair
action disable-update
expect_capabilities '{"update":false,"repair":"usable","guard":true}' 'online update not withdrawn alone'
out=$(console "try{q.enqueue('v90.0.1');console.log('queued')}catch{console.log('refused')}")
[ "$out" = refused ] || fail 'a withdrawn update permission was used'
systemctl is-active --quiet "$unit" || fail 'the persistence guard stopped with the update permission'
action revoke-web-repair
expect_capabilities '{"update":false,"repair":"none","guard":true}' 'both withdrawn'
[ "$(cat /www/server/panel/vhost/nginx/proxy/*/electerm.conf "$home/host/proxy-trust.env" | sha256sum)" = "$sites" ] || fail 'withdrawing a permission changed the repaired sites or the trust'
proved
action verify-proxy
grep -q "$domain: .*verified" "$WORK/verify-proxy.log" && grep -q "$alias: .*verified" "$WORK/verify-proxy.log" || { cat "$WORK/verify-proxy.log"; fail 'Detect and Verify did not cover both domains'; }
[ "$(cat /www/server/panel/vhost/nginx/proxy/*/electerm.conf "$home/host/proxy-trust.env" | sha256sum)" = "$sites" ] || fail 'Detect and Verify changed something'
action authorize-update
expect_capabilities '{"update":true,"repair":"none","guard":true}' 'online update granted alone'
pass 'each permission alone; repaired sites, trust and the guard kept'

step 'Restart, backup and restore'
action restart
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 60
proved
setting() { dc exec -T electerm-web node --input-type=module -e "const s=(await import('/opt/electerm-captcha-plus/settings/store.js')).openSecurityStore('/home/electerm/data/captcha-plus');if(process.argv[1])s.save(s.read().revision,{CAPTCHA_TYPE:process.argv[1]});console.log(s.read().value.CAPTCHA_TYPE);s.close()" ${1:+"$1"}; }
[ "$(setting image)" = image ] || fail 'policy not saved'
action backup
saved=$(sed -n 's/.*Backup ID: //p' "$WORK/backup.log")
[ "$(stat -c %U:%a "$home/backups/saved/$saved")" = root:700 ] || { cat "$WORK/backup.log"; fail 'backup missing or not private'; }
[ "$(setting altcha)" = altcha ] || fail 'control: policy not changed'
action restore --backup "$saved"
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 60
[ "$(setting)" = image ] || { cat "$WORK/restore.log"; fail 'settings not restored'; }
[ "$(dc exec -T electerm-web sh -c 'stat -c %u:%a /home/electerm/data/captcha-plus/settings.key')" = "$cuid:600" ] || fail 'the restored key has another owner or mode'
proved
expect_capabilities '{"update":true,"repair":"none","guard":true}' 'a restore changed the permissions'
pass 'restarted; a backup brings back extension, settings and key; permissions and proxy trust as they were'

step 'Online update between two controlled releases'
mkdir -p "/etc/systemd/system/$unit.d"
# release_source <tag> <key>: the agent's newest release and the key it trusts.
release_source() {
  printf '[Service]\nEnvironment=CAPTCHA_PLUS_TEST_RELEASE_REPO=%s\nEnvironment=CAPTCHA_PLUS_TEST_RELEASE_LATEST=%s\nEnvironment=CAPTCHA_PLUS_TEST_RELEASE_KEY=%s\n' "$release" "$1" "$2" > "/etc/systemd/system/$unit.d/test-release.conf"
  systemctl daemon-reload && systemctl restart "$unit"
  sleep 5
}
installed_release() { dc exec -T electerm-web node -e "console.log(require('/opt/electerm-captcha-plus/package.json').version)"; }
before_refusal=$(dc ps -q)
release_source v90.0.1 "$(python3 - <<'PY'
import sys
sys.path.insert(0, '/src/test')
import release_signing
print(release_signing.public_key(b'somebody else'))
PY
)"
console "q.enqueue('v90.0.1')" >/dev/null
result=$(wait_job update)
[ "$result" = 'failed release-signature' ] || { journalctl -u "$unit" --no-pager | tail -60; fail "release signed with an unknown key: $result"; }
[ "$(installed_release)" = 90.0.0 ] && [ "$before_refusal" = "$(dc ps -q)" ] || fail 'a refused release changed the deployment'
pass 'a release signed with another key is refused; nothing changed'
release_source v90.0.1 "$test_key"
console "q.enqueue('v90.0.1')" >/dev/null
result=$(wait_job update)
[ "${result%% *}" = succeeded ] || { journalctl -u "$unit" --no-pager | tail -60; fail "update: $result"; }
[ "$(dc exec -T electerm-web node -e "console.log(require('/opt/electerm-captcha-plus/package.json').version)")" = 90.0.1 ] || fail 'running version'
dc exec -T electerm-web sh -c 'ls -d /home/electerm/data/captcha-plus/update-backups/before-*' >/dev/null || fail 'no settings backup'
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 60
pass 'v90.0.0 -> v90.0.1 through the console queue; backup taken; repair kept; auth enforced'

git -C "$src" -c advice.detachedHead=false checkout -q v90.0.1
# settle: until the Compose file is registered and the container serves CAPTCHA Plus.
settle() {
  for _ in $(seq 90); do
    grep -q '# BEGIN Electerm Web CAPTCHA Plus' "$compose" && has_extension \
      && [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --noproxy '*' "http://127.0.0.1:$port/captcha-settings/" || true)" = 401 ] && return 0
    sleep 2
  done
  journal | tail -30
  fail "$1"
}

# watch_exposure <file>: every 0.2 s, whether the published port serves sign-in
# without CAPTCHA Plus (the host answers but /captcha-settings/ is 404): the
# password-only window of an external recreation. exposure <file> sums it.
watch_exposure() {
  local root settings
  while :; do
    root=$(curl -s -o /dev/null -w '%{http_code}' --max-time 1 --noproxy '*' "http://127.0.0.1:$port/" || true)
    settings=$(curl -s -o /dev/null -w '%{http_code}' --max-time 1 --noproxy '*' "http://127.0.0.1:$port/captcha-settings/" || true)
    echo "$(date +%s.%N) $root $settings"
    sleep 0.2
  done >"$1"
}
exposure() {
  awk 'BEGIN{t=0} {if (prev != "" && open) t += $1 - prev; open = ($2 == 200 && $3 == 404); prev = $1} END{printf "%.1f", t}' "$1"
}

step 'Guard: the panel rewrites the Compose file without CAPTCHA Plus and recreates the container'
cp "$WORK/compose.before" "$WORK/compose.panel"
cp "$WORK/compose.panel" "$compose"
watch_exposure "$WORK/exposure-1.log" & watcher=$!
dc up -d --force-recreate >/dev/null 2>&1 || true
settle 'not restored after the Compose file was rewritten'
kill "$watcher"; wait "$watcher" 2>/dev/null || true
window=$(exposure "$WORK/exposure-1.log")
echo "Measured password-only window (rewritten Compose file, recreated): $window s"
# Release gate: no sampled moment of sign-in with the host password alone.
[ "$window" = 0.0 ] || { journal | tail -30; fail "sign-in served without CAPTCHA Plus for $window s"; }
grep -q 'Persistence guard: restored' <<<"$(journal)" || { journal | tail -30; fail 'restoration not logged'; }
# The start-event watcher must run (Docker 29 rejected its old format and
# left only the periodic check).
! grep -q 'docker events is not running' <<<"$(journal)" || { journal | tail -30; fail 'the start-event watcher does not run'; }
pass 'the agent put the CAPTCHA Plus lines back; the container serves CAPTCHA Plus'

step "Guard: a container created from another copy of the Compose file is ended, never pulled back"
# v0.11.0: a container created from another Compose file is not this
# deployment's (a copy elsewhere, a relocated or a second deployment). The
# guard never recreates it from the registered file (that pulled a relocated
# deployment back to its old directory), but a container without CAPTCHA Plus
# still ends, so sign-in is refused rather than served with the password alone.
kills=$(journal | grep -c 'Persistence guard: killed' || true)
watch_exposure "$WORK/exposure-2.log" & watcher=$!
docker compose -f "$WORK/compose.panel" -p "$project" up -d --force-recreate >/dev/null 2>&1 || true
stopped=
for _ in $(seq 30); do
  [ "$(journal | grep -c 'Persistence guard: killed' || true)" -gt "$kills" ] && [ "$(docker inspect -f '{{.State.Running}}' "$(dc ps -aq electerm-web)" 2>/dev/null)" = false ] && { stopped=1; break; }
  sleep 1
done
sleep 12
kill "$watcher"; wait "$watcher" 2>/dev/null || true
[ -n "$stopped" ] || { journal | tail -30; fail 'the container from another Compose file was not ended'; }
window=$(exposure "$WORK/exposure-2.log")
echo "Measured password-only window (container from another copy of the Compose file): $window s"
[ "$window" = 0.0 ] || { journal | tail -30; fail "sign-in served without CAPTCHA Plus for $window s"; }
[ "$(docker inspect -f '{{.State.Running}}' "$(dc ps -aq electerm-web)")" = false ] || fail 'the guard recreated a container it does not own'
grep -q "was created from $WORK/compose.panel" <<<"$(journal)" || { journal | tail -30; fail 'the foreign container was not reported'; }
grep -q '"kind": "foreign-container"' "$home/host/environment.json" || { cat "$home/host/environment.json"; fail 'the conflict was not recorded'; }
out=$(bash "$src/install.sh" docker status --compose-file "$compose" 2>&1)
grep -q 'it was not recreated from' <<<"$out" || { echo "$out"; fail 'status does not name the other Compose file'; }
pass 'ended at once and left stopped; the conflict is recorded for the console'
dc up -d --force-recreate >/dev/null 2>&1 || true
settle 'not served again after a recreation from the registered Compose file'
out=$(bash "$src/install.sh" docker status --compose-file "$compose" 2>&1)
grep -q 'CAPTCHA Plus 已加载 / loaded' <<<"$out" && grep -q 'Last guard action' <<<"$out" || { echo "$out"; fail 'status does not show the guard'; }
pass 'a recreation from the registered Compose file serves CAPTCHA Plus again'

step 'Guard: a container without CAPTCHA Plus is ended even while an installer holds the lock'
# The guard used to skip its check while install.lock was held and look again
# 5 seconds later; during that time the host served sign-in with its password
# alone. Hold the lock as an installer would and recreate from the Compose
# file after removing the CAPTCHA Plus lines (as a panel would).
cp "$compose" "$WORK/compose.registered"
flock "$home/install.lock" sleep 12 &
holder=$!
sleep 1
watch_exposure "$WORK/exposure-3.log" & watcher=$!
cp "$WORK/compose.panel" "$compose"
dc up -d --force-recreate >/dev/null 2>&1 || true
wait "$holder"
settle 'not recreated after the installer lock was released'
kill "$watcher"; wait "$watcher" 2>/dev/null || true
window=$(exposure "$WORK/exposure-3.log")
echo "Measured password-only window (recreated while an installer holds the lock): $window s"
[ "$window" = 0.0 ] || { journal | tail -30; fail "sign-in served without CAPTCHA Plus for $window s"; }
grep -q 'Persistence guard: killed' <<<"$(journal)" || { journal | tail -30; fail 'kill not logged'; }
pass 'killed at once while the lock was held, recreated with CAPTCHA Plus once it was free'

step 'Tianai support follows the BaoTa assessment of the canonical path, rechecked without a reinstall'
# A synthetic BaoTa marker: jobs.py lists the panel data tree, which holds this
# deployment's Compose directory (the synthetic panel lives under $WORK, so the
# root is written as that real path). Tianai must become restricted (never
# merely warned about), and eligible again once the tree is no longer protected.
assess() { dc exec -T -e PLUS_DEPLOYMENT=docker electerm-web node --input-type=module -e "const e=await import('/opt/electerm-captcha-plus/runtime/environment.js');const r=e.currentEnvironment();console.log(r.state+' '+(e.environmentBlock(r)||'none'))"; }
# A new container starts about a second before the host has recorded it. That
# moment is not a restriction: nothing is logged or audited as one.
store() { dc exec -T electerm-web node --input-type=module -e "const s=(await import('/opt/electerm-captcha-plus/settings/store.js')).openSecurityStore('/home/electerm/data/captcha-plus');$1;s.close()"; }
restrictions() { store "console.log(s.listAudit(undefined,100).filter(e=>e.event==='captcha-provider-restricted:tianai').length)"; }
recreated() { # and serving, with its record written and looked at
  dc up -d --force-recreate --quiet-pull >/dev/null 2>&1
  wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
  sleep 25
}
store "s.save(s.read().revision,{CAPTCHA_TYPE:'image,tianai'})"
recreated
! grep -q 'tianai-not-supported-here' <<<"$(dc logs electerm-web 2>&1)" || { dc logs --tail 20 electerm-web; fail 'a new container calls Tianai unsupported before it was recorded'; }
[ "$(restrictions)" = 0 ] || fail 'a new container left an audit entry about a restriction'
[ "$(assess)" = 'supported none' ] || fail "the new container was not recorded: $(assess)"
pass 'a recreated container waits for its record: no false restriction in the log or the audit'
mkdir -p /www/server/panel/class
panel_data=$(realpath "$(dirname "$compose")/../..")
printf '%s\n' 'def files_set_mode():' "    data = [[\"$panel_data\",\"\",\"root\",600,True]]" >/www/server/panel/class/jobs.py
state=
for _ in $(seq 45); do
  state=$(assess 2>/dev/null || true)
  [ "$state" = 'protected_environment environment-protected' ] && break
  sleep 2
done
[ "$state" = 'protected_environment environment-protected' ] || { cat "$home/host/environment.json"; fail "expected a protected environment, got: $state"; }
grep -q "\"root\": \"$panel_data\"" "$home/host/environment.json" || { cat "$home/host/environment.json"; fail 'the protected root is not recorded'; }
pass 'inside the BaoTa tree: protected_environment, Tianai blocked'
recreated
for _ in $(seq 40); do [ "$(restrictions)" != 0 ] && break; sleep 2; done
before=$(restrictions)
[ "$before" = 1 ] || fail "a genuine restriction left $before audit entries, expected 1"
grep -q 'tianai-not-supported-here' <<<"$(dc logs electerm-web 2>&1)" || { dc logs --tail 20 electerm-web; fail 'a genuine restriction is not logged'; }
audit=$(store "console.log(JSON.stringify(s.listAudit(undefined,100)))")
grep -q 'captcha-provider-restricted' <<<"$audit" || fail 'control: the audit log was not read'
! grep -qE '[0-9]+\.[0-9]+\.[0-9]+\.[0-9]+' <<<"$audit" || fail 'an address in the audit log'
pass 'a genuine restriction: logged, and one audit entry without an address'
# As a release that skipped Tianai here has left it: the choice, and no Java.
mkdir -p "$home/extension/.runtime"
touch "$home/extension/.runtime/tianai-enabled"
unmoved() { # the container, the files, the backups, the settings, the agent and its permissions
  docker inspect --format '{{.Id}} {{.State.StartedAt}} {{.RestartCount}}' "$(dc ps -q electerm-web)"
  sha256sum "$compose" "$home/agent/capabilities.json"
  find "$home/extension" "$home/backups" "$compose_dir" -maxdepth 2 -not -path '*/queue*' -not -path '*/host*' -printf '%p %m %u:%g %i\n' | sort
  systemctl show -p MainPID,ExecMainStartTimestampMonotonic "$unit" | tr '\n' ' '
  store "const {revision,value}=s.read();console.log(revision,JSON.stringify(value).length)"
}
impossible_tianai 'Docker in a directory the panel resets' "$home/extension" unmoved "$src/install.sh" docker --compose-file "$compose"
screen=$(ANSWER_MENU='2,1,1,0,0,0' with_tty '' electerm-captcha --lang en --no-color --deployment "$compose" 2>&1 | tr -d '\r') || { echo "$screen"; fail 'the menu failed'; }
for text in 'The built-in Tianai is not supported in this deployment directory; it is skipped and needs no repair.' 'The other CAPTCHAs are not affected.'; do
  grep -qF "$text" <<<"$screen" || { echo "$screen"; fail "the menu does not say: $text"; }
done
! grep -qE 'Install or Repair|Damaged|Idle Sleep' <<<"$screen" || { echo "$screen"; fail 'the menu offers a repair or shows a fault'; }
doctor=$(electerm-captcha --lang en --deployment "$compose" doctor 2>&1 || true)
grep -qF 'Tianai runtime: The built-in Tianai is not supported in this deployment directory' <<<"$doctor" || { echo "$doctor"; fail 'doctor says something else'; }
! grep -q 'Install or Repair' <<<"$doctor" || { echo "$doctor"; fail 'doctor suggests a repair'; }
grep -qF 'so sign-in may not be possible' <<<"$doctor" || { echo "$doctor"; fail 'doctor hides that sign-in requires it'; }
pass 'menu and doctor: one state, no repair; the real risk of a sign-in that requires it is named'
# An ordinary upgrade does its work and skips Tianai without calling that a failure.
log=$(CAPTCHA_PLUS_LANG=en bash "$src/install.sh" docker upgrade --compose-file "$compose" --yes 2>&1) || { echo "$log"; fail 'an ordinary upgrade failed'; }
grep -qF '[Success] All requested operations completed' <<<"$log" && grep -qE '\[Not done\] Tianai CAPTCHA runtime: The built-in Tianai is not supported' <<<"$log" || { echo "$log"; fail 'the result of an ordinary upgrade'; }
[ -e "$home/extension/.runtime/tianai-enabled" ] && [ ! -e "$home/extension/.runtime/jre" ] || fail 'the choice was removed, or Java installed'
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
pass 'an ordinary upgrade succeeds, skips Tianai and keeps the choice'
rm -f /www/server/panel/class/jobs.py
for _ in $(seq 45); do
  state=$(assess 2>/dev/null || true)
  [ "$state" = 'supported none' ] && break
  sleep 2
done
[ "$state" = 'supported none' ] || { cat "$home/host/environment.json"; fail "expected a supported environment, got: $state"; }
pass 'no BaoTa marker: supported again after the next check, without a reinstall'
# The runtime alone, for real: installed, then damaged and repaired. The
# extension, the container and the backups have no part in it.
alone() { unmoved | grep -v '/.runtime'; }
before=$(alone)
log=$(CAPTCHA_PLUS_LANG=en bash "$src/install.sh" docker install-tianai --compose-file "$compose" --yes 2>&1) || { echo "$log"; fail 'the runtime could not be installed'; }
grep -q '\[Done\] Tianai CAPTCHA runtime: installed, self-test passed' <<<"$log" || { echo "$log"; fail 'the result of the installation'; }
[ "$(alone)" = "$before" ] || { diff <(echo "$before") <(alone); fail 'more than the runtime changed'; }
expect_asked image,tianai "http://127.0.0.1:$port" 'the running service uses the new runtime'
echo damaged >>"$home/extension/.runtime/jre/release"
doctor=$(electerm-captcha --lang en --deployment "$compose" doctor 2>&1 || true)
grep -q 'files missing or changed; use Install or Repair' <<<"$doctor" || { echo "$doctor"; fail 'control: real damage is not found'; }
log=$(CAPTCHA_PLUS_LANG=en bash "$src/install.sh" docker install-tianai --compose-file "$compose" --yes 2>&1) || { echo "$log"; fail 'the runtime could not be repaired'; }
[ "$(alone)" = "$before" ] || { diff <(echo "$before") <(alone); fail 'a repair changed more than the runtime'; }
log=$(CAPTCHA_PLUS_LANG=en bash "$src/install.sh" docker install-tianai --compose-file "$compose" --yes 2>&1) || { echo "$log"; fail 'looking at a whole runtime failed'; }
grep -q 'its files are intact; no repair needed, nothing was changed' <<<"$log" || { echo "$log"; fail 'a whole runtime was installed again'; }
# A record of the Java files that proves nothing is damage of the runtime.
echo '{"version":1,"files":null}' >"$home/extension/.runtime/jre.manifest.json"
doctor=$(electerm-captcha --lang en --deployment "$compose" doctor 2>&1 || true)
grep -q 'the integrity record of the Java files is missing or damaged' <<<"$doctor" && ! grep -q Traceback <<<"$doctor" || { echo "$doctor"; fail 'an unusable record is not named'; }
log=$(CAPTCHA_PLUS_LANG=en bash "$src/install.sh" docker install-tianai --compose-file "$compose" --yes 2>&1) || { echo "$log"; fail 'the runtime with an unusable record could not be repaired'; }
[ "$(alone)" = "$before" ] || { diff <(echo "$before") <(alone); fail 'that repair changed more than the runtime'; }
pass 'where it is supported: installed and repaired alone, the container never restarted'
damaged_service 'Docker' "$home/extension" unmoved "$src/install.sh" docker --compose-file "$compose"
doctor=$(electerm-captcha --lang en --deployment "$compose" doctor 2>&1 || true)
grep -qi 'the checksum of the Tianai service file is empty or malformed' <<<"$doctor" && grep -q 'electerm-captcha repair' <<<"$doctor" && ! grep -q Traceback <<<"$doctor" || { echo "$doctor"; fail 'the health check does not name the damaged part'; }
log=$(CAPTCHA_PLUS_LANG=en bash "$src/install.sh" docker upgrade --compose-file "$compose" --yes 2>&1) || { echo "$log"; fail 'the same release could not be installed again'; }
grep -q '\[Kept\] Tianai CAPTCHA runtime: installed, self-test passed' <<<"$log" || { echo "$log"; fail 'the Java runtime was not kept'; }
recovered_service 'Docker' "$home/extension"
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
expect_asked image,tianai "http://127.0.0.1:$port" 'the service after the recovery'
store "s.save(s.read().revision,{CAPTCHA_TYPE:'none'})"
dc restart electerm-web >/dev/null 2>&1
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120

step 'revoke-repair restores Nginx; uninstall removes the agent'
bash "$src/install.sh" docker revoke-repair --compose-file "$compose" --yes >"$WORK/revoke.log" 2>&1 || { cat "$WORK/revoke.log"; fail 'revoke failed'; }
! grep -q 'captcha-plus-nginx' "/www/server/panel/vhost/nginx/proxy/$domain/electerm.conf" || fail 'include left behind'
! grep -q 'captcha-plus-nginx' "/www/server/panel/vhost/nginx/proxy/$alias/electerm.conf" || fail 'include left behind for the second domain'
expect_status 404 "https://$alias/captcha-settings/proxy-check" "${probe_alias[@]}"
[ ! -e "$home/host/proxy-trust.env" ] || fail 'trust left behind'
expect_status 404 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
bash "$src/install.sh" docker uninstall --compose-file "$compose" --yes >"$WORK/uninstall.log" 2>&1 || { cat "$WORK/uninstall.log"; fail 'uninstall failed'; }
[ -z "$(systemctl list-units --all --plain --no-legend 'captcha-plus-agent-*')" ] || fail 'agent unit left behind'
cmp -s "$compose" "$WORK/compose.panel" || { diff "$compose" "$WORK/compose.panel"; fail 'the Compose file was not given back as it was'; }
wait_status 200 "http://127.0.0.1:$port/" 120
expect_status 404 "http://127.0.0.1:$port/captcha-settings/"
sleep 12
grep -q '# BEGIN Electerm Web CAPTCHA Plus' "$compose" && fail 'registration came back after uninstall'
[ ! -e /usr/local/bin/electerm-captcha ] || fail 'management command left behind after the last uninstall'
pass 'revoked and uninstalled; the Compose file is as the panel wrote it'

step 'A new Docker deployment: components and permissions in one plan'
fresh=$WORK/fresh
fresh_domain=fresh.ci.example.test
fresh_port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
printf 'server { listen 127.0.0.1:443 ssl; server_name %s; ssl_certificate %s; ssl_certificate_key %s; location / { proxy_pass http://127.0.0.1:%s; proxy_set_header Host $host; } }\n' \
  "$fresh_domain" "$certs/fullchain.pem" "$certs/privkey.pem" "$fresh_port" >/www/server/panel/vhost/nginx/$fresh_domain.conf
cp /www/server/panel/vhost/nginx/$fresh_domain.conf "$WORK/fresh.site"
nginx -t >/dev/null 2>&1 && systemctl reload nginx.service
log=$(ANSWER_PY=/it/answer.py with_tty y bash "$src/install.sh" docker create --directory "$fresh" --port "$fresh_port" --origin "https://$fresh_domain" --online-update --web-repair 2>&1) || { echo "$log"; fail 'create failed'; }
expect_confirmations 1 "$log" 'new Docker deployment with both permissions'
grep -q "$fresh_domain" <<<"$log" || { echo "$log"; fail 'the plan does not name the site'; }
[ "$(stat -c %a "$fresh/.env")" = 600 ] || fail 'the password file is not private'
wait_status 401 "http://127.0.0.1:$fresh_port/captcha-settings/" 120
fresh_home=$fresh/.captcha-plus-electerm-web
home=$fresh_home
for _ in $(seq 20); do [ "$(status capabilities)" = '{"update":true,"repair":"usable","guard":true}' ] && break; sleep 1; done
[ "$(status capabilities)" = '{"update":true,"repair":"usable","guard":true}' ] || { echo "$log"; fail "permissions of the new deployment: $(cat "$fresh_home/queue/status.json")"; }
cmp -s /www/server/panel/vhost/nginx/$fresh_domain.conf "$WORK/fresh.site" || fail 'authorization alone changed Nginx'
bash "$src/install.sh" docker repair-ip --compose-file "$fresh/compose.yml" --yes >"$WORK/fresh-repair.log" 2>&1 || { cat "$WORK/fresh-repair.log"; fail 'repair of the new deployment failed'; }
expect_status 204 "https://$fresh_domain/captcha-settings/proxy-check" -k --resolve "$fresh_domain:443:127.0.0.1" --interface 127.0.0.2
[ "$(status capabilities)" = '{"update":true,"repair":"usable","guard":true}' ] || fail 'a terminal repair used the console grant'
pass 'created, protected, authorized with one confirmation; repaired from the terminal'

step 'Complete uninstallation of the new deployment only'
fresh_cid=$(docker compose -f "$fresh/compose.yml" ps -q electerm-web)
docker exec "$fresh_cid" sh -c 'echo kept > /home/electerm/data/marker'
password=$(sha256sum "$fresh/.env")
log=$(with_tty PURGE bash "$src/install.sh" docker uninstall --purge --compose-file "$fresh/compose.yml" 2>&1) || { echo "$log"; fail 'complete uninstallation failed'; }
expect_confirmations 1 "$log" 'complete uninstallation'
wait_status 200 "http://127.0.0.1:$fresh_port/" 120
expect_status 404 "http://127.0.0.1:$fresh_port/captcha-settings/"
[ ! -e "$fresh_home" ] || { echo "$log"; fail 'the extension directory was left behind'; }
! grep -q 'CAPTCHA Plus' "$fresh/compose.yml" || fail 'still registered'
cmp -s /www/server/panel/vhost/nginx/$fresh_domain.conf "$WORK/fresh.site" || fail 'the site was not restored'
[ -z "$(systemctl list-units --all --plain --no-legend 'captcha-plus-agent-*')" ] || fail 'agent left behind'
fresh_cid=$(docker compose -f "$fresh/compose.yml" ps -q electerm-web)
[ "$(docker exec "$fresh_cid" cat /home/electerm/data/marker)" = kept ] && ! docker exec "$fresh_cid" test -e /home/electerm/data/captcha-plus || fail 'Electerm data lost, or extension data left'
[ "$(sha256sum "$fresh/.env")" = "$password" ] || fail 'the administrator password changed'
[ -d "$compose_dir/.captcha-plus-electerm-web/extension" ] || fail 'files kept for another deployment were deleted'
pass 'only this deployment: extension, settings, key, permissions and backups are gone; Electerm data and password kept'
