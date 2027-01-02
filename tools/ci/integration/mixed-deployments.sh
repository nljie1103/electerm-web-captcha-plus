#!/usr/bin/env bash
# One machine, one Nginx: a source installation and a Compose deployment of
# Electerm Web, on the same port of 127.0.0.1 and 127.0.0.2, each with CAPTCHA
# Plus and a domain of its own. Runs like docker-host.sh.
#   choose    both managed by root: one list; a command without a choice is
#             refused
#   change    the CAPTCHAs for a time and back, a restart, an upgrade and the
#             uninstallation of one of them: each time the other one keeps its
#             process, files, settings, permissions, host service, monitoring
#             state and site; then the other way round
#   repair    a container that is not on 127.0.0.1 gets no permission, and is
#             told why; it moves to a port of its own there. The source
#             installation now belongs to an ordinary user, as its repair
#             requires: permission, repair, withdrawal and restored proxy
#             of either one, again with the other one as before
set -euo pipefail
. /it/lib.sh
: "${WORK:?}" "${ELECTERM_WEB_TAG:?}"
cli=/usr/local/bin/electerm-captcha
source_host=/opt/it-electerm-web
source_data=/var/lib/it-electerm-data
source_unit=it-electerm-web.service
source_user=root
compose=$WORK/docker/compose.yaml
project=captcha-plus-mixed-$$
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
# The real path: systemd of this container, Docker of the machine around it.
dc() { docker compose -f "$compose" -p "$project" "$@"; }
docker_at=127.0.0.2:$port
address() { [ "$1" = source ] && echo "127.0.0.1:$port" || echo "$docker_at"; }
domain() { echo "$1.example.test"; }
url() { echo "http://$(address "$1")"; }
path() { [ "$1" = source ] && echo "$source_host" || echo "$compose"; }
kind() { [ "$1" = source ] && echo 'source --host' || echo 'docker --compose-file'; }
other() { [ "$1" = source ] && echo docker || echo source; }
extension() { [ "$1" = source ] && echo "$(dirname "$source_host")/electerm-web-captcha-plus-installed" || echo "$WORK/docker/.captcha-plus-electerm-web/extension"; }
settings() {
  if [ "$1" = source ]; then echo "$source_data/captcha-plus"
  else echo "$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/home/electerm/data"}}{{.Source}}{{end}}{{end}}' "$(dc ps -a -q electerm-web)")/captcha-plus"; fi
}
store() { # <deployment> <code with s>
  local open="const s=(await import('%s/settings/store.js')).openSecurityStore('%s');$2;s.close()"
  # shellcheck disable=SC2059
  if [ "$1" = source ]; then node --input-type=module -e "$(printf "$open" "$(extension source)" "$(settings source)")"
  else dc exec -T electerm-web node --input-type=module -e "$(printf "$open" /opt/electerm-captcha-plus /home/electerm/data/captcha-plus)"; fi
}
cleanup() {
  systemctl list-units --all --plain --no-legend 'captcha-plus-*' 2>/dev/null | awk '{print $1}' | xargs -r systemctl disable --now >/dev/null 2>&1 || true
  dc down --volumes --remove-orphans >/dev/null 2>&1 || true
}
trap cleanup EXIT
install() { # <source|docker> <action> <options...>
  local method=$1 action=$2
  shift 2
  if [ "$method" = source ] && [ "$source_user" != root ]; then
    # With a terminal and the user's own sudo, as an administrator does it: the
    # question is answered there, so without --yes.
    local option options=''
    for option in "$@"; do [ "$option" = --yes ] || options+=" $(printf %q "$option")"; done
    su "$source_user" -s /bin/bash -c ". /it/lib.sh; cd; with_tty y bash captcha-plus-src/install.sh source $action --host '$source_host' --systemd '$source_unit'$options"
  elif [ "$method" = source ]; then bash "${SRC:-/src}/install.sh" source "$action" --host "$source_host" --systemd "$source_unit" "$@"
  else bash "${SRC:-/src}/install.sh" docker "$action" --compose-file "$compose" "$@"; fi
}
run() { # <log name> <command...>
  local log=$WORK/$1.log
  shift
  "$@" >"$log" 2>&1 </dev/null || { cat "$log"; fail "${log##*/}: ended with an error"; }
}
git config --global --add safe.directory '*'

secret=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')
source_service() {
  mkdir -p "$source_data" && chmod 700 "$source_data"
  rm -f "$source_host/config.js" "$source_host/.env"
  (umask 077; printf '%s\n' ENABLE_AUTH=1 "SERVER_PASS=$secret" HOST=127.0.0.1 "PORT=$port" "DB_PATH=$source_data" DISABLE_LOCAL_TERMINAL=1 "PUBLIC_ORIGIN=https://$(domain source)" >"$source_host/.env")
  chown -R "$source_user:" "$source_data" "$source_host/.env"
  cat >"/etc/systemd/system/$source_unit" <<UNIT
[Unit]
Description=Electerm Web from source
[Service]
User=$source_user
WorkingDirectory=$source_host
Environment=NODE_ENV=production
ExecStart=$(command -v node) $source_host/src/app/app.js
Restart=on-failure
TimeoutStopSec=10
[Install]
WantedBy=multi-user.target
UNIT
  systemctl daemon-reload
  systemctl enable --now "$source_unit" >/dev/null 2>&1
}

step 'A source installation and a Compose deployment on one port of two addresses'
cp -a /host-src "$source_host" && chown -R root: "$source_host"
source_service
mkdir -p "$WORK/docker"
cat >"$compose" <<YAML
name: $project
services:
  electerm-web:
    image: zxdong262/electerm-web:$ELECTERM_WEB_TAG
    init: true
    restart: unless-stopped
    ports:
      - "$docker_at:5577"
    environment:
      HOST: "0.0.0.0"
      ENABLE_AUTH: "1"
      SERVER_PASS: "$secret"
      DB_PATH: /home/electerm/data
      PUBLIC_ORIGIN: "https://$(domain docker)"
    volumes:
      - data:/home/electerm/data
volumes:
  data:
YAML
dc up -d --quiet-pull >/dev/null 2>&1
wait_status 200 "$(url source)/"
wait_status 200 "$(url docker)/" 120
certs=/etc/nginx/ssl work=$(mktemp -d)
mkdir -p "$certs"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj '/CN=Integration Test CA' -keyout "$work/ca.key" -out "$work/ca.crt" 2>/dev/null
openssl req -newkey rsa:2048 -nodes -subj "/CN=$(domain source)" -keyout "$certs/it.key" -out "$work/it.csr" 2>/dev/null
printf 'subjectAltName=DNS:%s,DNS:%s\n' "$(domain source)" "$(domain docker)" >"$work/san"
openssl x509 -req -in "$work/it.csr" -CA "$work/ca.crt" -CAkey "$work/ca.key" -CAcreateserial -days 2 -extfile "$work/san" -out "$certs/it.crt" 2>/dev/null
cp "$work/ca.crt" /usr/local/share/ca-certificates/it-mixed.crt && update-ca-certificates >/dev/null 2>&1
for x in source docker; do
  cat >"/etc/nginx/conf.d/$x.conf" <<NGINX
server {
  listen 127.0.0.1:443 ssl;
  server_name $(domain "$x");
  ssl_certificate $certs/it.crt;
  ssl_certificate_key $certs/it.key;
  location / {
    proxy_pass $(url "$x");
    proxy_set_header Host \$host;
    proxy_set_header Upgrade \$http_upgrade;
    proxy_set_header Connection "upgrade";
  }
}
NGINX
done
nginx -t -q && systemctl restart nginx.service
site() { expect_status 200 "https://$(domain "$1")/" --resolve "$(domain "$1"):443:127.0.0.1"; }
site source; site docker
# A source installation run by root gets no host service for updates: that
# needs an ordinary user. Everything else works.
run install-source install source install --yes
run install-docker install docker install --online-update --yes
for x in source docker; do wait_status 401 "$(url $x)/captcha-settings/" 120; done
pass 'both run with CAPTCHA Plus and a host service of their own'

# Everything of a deployment that work on the other one must leave alone. The
# monitor's file changes every 30 s by itself: its policy counts, not its time.
# The management command is shared and runs from one of the two: Python keeps its
# compiled copies (__pycache__) there, which are no files of the deployment.
unit_of() { systemctl list-units --all --plain --no-legend 'captcha-plus-*' | awk '{print $1}' | while read -r u; do ! grep -qF "$(path "$1")" "/etc/systemd/system/$u" 2>/dev/null || echo "$u"; done; }
seen() {
  if [ "$1" = source ]; then
    systemctl show -p MainPID,ExecMainStartTimestampMonotonic,NRestarts "$source_unit"
    sha256sum "$source_host/config.js" "$source_host/.env" "/etc/systemd/system/$source_unit"
    stat -c '%a %U:%G %n' "$source_host/config.js" "$source_host/.env" "$source_data" "$source_data/captcha-plus"/settings.*
  else
    docker inspect --format '{{.Id}} {{.State.StartedAt}} {{.RestartCount}}' "$(dc ps -q electerm-web)"
    sha256sum "$compose"
    stat -c '%a %U:%G %n' "$compose" "$WORK/docker/.captcha-plus-electerm-web" "$(settings docker)"/settings.*
  fi
  store "$1" 'const {revision,value}=s.read();console.log(revision,(await import("node:crypto")).createHash("sha256").update(JSON.stringify(value)).digest("hex"),JSON.stringify(s.captchaChange()))'
  (cd "$(extension "$1")" && find . -path ./node_modules -prune -o -path ./.runtime -prune -o -name __pycache__ -prune -o -type f -print0 | sort -z | xargs -0 sha256sum)
  sha256sum "$(settings "$1")/settings.key" "/etc/nginx/conf.d/$1.conf"
  node -p "const s=require('$(settings "$1")/limits-status.json');JSON.stringify([s.enabled,s.signIn,Object.keys(s.providers)])"
  for u in $(unit_of "$1"); do
    echo "$u $(systemctl show -p MainPID,ExecMainStartTimestampMonotonic "$u" | tr '\n' ' ')$(sha256sum <"/etc/systemd/system/$u")"
  done
}
# alone <deployment> <what> <command...>: the other one is as before and works.
alone() {
  local y what=$2 before after
  y=$(other "$1")
  shift 2
  sleep 1
  before=$(seen "$y")
  "$@"
  after=$(seen "$y")
  [ "$before" = "$after" ] || { diff <(echo "$before") <(echo "$after"); fail "$what: $y was changed"; }
  curl -s -o /dev/null --fail --max-time 10 --noproxy '*' "$(url "$y")/" || fail "$what: $y does not answer"
  pass "$what: $y unchanged (process, files, settings, permissions, service, site)"
}

step 'One list; nothing is done without a choice'
log=$("$cli" --lang zh status </dev/null 2>&1)
sed 's/^/    | /' <<<"$log"
for x in source docker; do
  part=$(awk -v path="$(path $x)" '/^== /{keep=index($0, path)>0} keep' <<<"$log")
  grep -q "^  当前域名 *$(domain $x)\$" <<<"$part" && grep -qE "^  后端地址 *$(address $x)(（|\$)" <<<"$part" || fail "$x: domain or address"
done
grep -qE '^== [12]\. .*(源码|Source).*'"$source_host" <<<"$log" && grep -qE "^== [12]\\. Docker Compose $compose" <<<"$log" || fail 'the methods are not named'
for command in 'restart --yes' 'uninstall --yes' '--disable-captcha image --yes' 'repair --yes'; do
  # shellcheck disable=SC2086
  ! "$cli" --lang en $command </dev/null >"$WORK/refused.log" 2>&1 || { cat "$WORK/refused.log"; fail "$command chose by itself"; }
  grep -q 'name one with --deployment' "$WORK/refused.log" || { cat "$WORK/refused.log"; fail "$command does not say what is missing"; }
done
pass 'domain, method, address and port of each; no command guesses'

# The same work on both, each one first once.
every_operation() {
  local x=$1
  step "$x: a CAPTCHA for a limited time, and back"
  alone "$x" 'switch one on' run "enable-$x" "$cli" --deployment "$(path "$x")" --enable-captcha altcha --yes
  alone "$x" 'and another' run "both-$x" "$cli" --deployment "$(path "$x")" --enable-captcha image --yes
  alone "$x" 'one of them off for a time' run "minutes-$x" "$cli" --deployment "$(path "$x")" --disable-captcha altcha --temporary 30 --yes
  store "$x" "if(s.read().value.CAPTCHA_TYPE!=='image')throw new Error(s.read().value.CAPTCHA_TYPE)"
  alone "$x" 'take it back' run "back-$x" "$cli" --deployment "$(path "$x")" --restore-captcha --yes
  store "$x" "if(s.read().value.CAPTCHA_TYPE.split(',').sort().join()!=='altcha,image')throw new Error(s.read().value.CAPTCHA_TYPE)"
  # The store is the other one's own: nothing was asked for there.
  alone "$x" 'restart' run "restart-$x" "$cli" --deployment "$(path "$x")" restart --yes
  wait_status 401 "$(url "$x")/captcha-settings/" 120

  step "$x: a newer release"
  SRC=$WORK/newer alone "$x" 'upgrade' run "upgrade-$x" install "$x" upgrade --yes
  wait_status 401 "$(url "$x")/captcha-settings/" 120
  [ "$(installed_version "$(extension "$x")")" = "$newer" ] && [ "$(installed_version "$(extension "$(other "$x")")")" != "$newer" ] || [ -n "${upgraded:-}" ] || fail "$x: not the one that was upgraded"
  upgraded=$x
}
newer=$(node -p "const v=require('/src/package.json').version.split('.'); v[2]=+v[2]+90; v.join('.')")
git -c advice.detachedHead=false clone -q /src "$WORK/newer"
old=$(node -p "require('/src/package.json').version")
sed -i "s/\"version\": \"$old\"/\"version\": \"$newer\"/" "$WORK/newer/package.json"
sed -i "1,12s/\"version\": \"$old\"/\"version\": \"$newer\"/" "$WORK/newer/package-lock.json"
git -C "$WORK/newer" -c advice.detachedHead=false -c user.name=ci -c user.email=ci@example.test commit -qam newer
every_operation source
every_operation docker

step 'Uninstalled one after the other, in both orders'
remove() {
  local gone=$1
  alone "$gone" 'uninstall' run "uninstall-$gone" env ANSWER_PY=/it/answer.py bash -c ". /it/lib.sh; with_tty UNINSTALL '$cli' --deployment '$(path "$gone")' uninstall"
  wait_status 200 "$(url "$gone")/" 120
  [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 5 --noproxy '*' "$(url "$gone")/captcha-settings/")" != 401 ] || fail "$gone still has CAPTCHA Plus"
  [ -z "$(unit_of "$gone")" ] || fail "$gone: a host service is left: $(unit_of "$gone")"
  "$cli" --lang en restart --yes >"$WORK/single.log" 2>&1 </dev/null || { cat "$WORK/single.log"; fail 'the one that is left needs a choice'; }
  wait_status 401 "$(url "$(other "$gone")")/captcha-settings/" 120
}
remove source
run again-source install source install --yes
wait_status 401 "$(url source)/captcha-settings/" 120
remove docker
pass 'whichever goes first, the other one keeps everything'
run uninstall-last env ANSWER_PY=/it/answer.py bash -c ". /it/lib.sh; with_tty UNINSTALL '$cli' --deployment '$(path source)' uninstall"
wait_status 200 "$(url source)/" 120
[ ! -e "/etc/systemd/system/$source_unit.d/50-captcha-plus.conf" ] && [ -z "$(unit_of source)" ] || fail 'the last one left something in systemd'
pass 'and the last one leaves nothing in systemd'

step 'The source installation of an ordinary user beside the container of root'
systemctl disable --now "$source_unit" >/dev/null 2>&1
CI_ADMIN_PASSWORD=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')
export CI_ADMIN_PASSWORD
bash /it/container-setup.sh
source_user=deployer source_host=/home/deployer/electerm-web source_data=/home/deployer/electerm-data
source_service
wait_status 200 "$(url source)/"
run user-source install source install --online-update
run again-docker install docker install --online-update --yes
for x in source docker; do wait_status 401 "$(url $x)/captcha-settings/" 120; done
pass 'both installed again, each by its own administrator'
# The record of the last complete verification says that the repair holds.
proved() { # <deployment>
  local seen
  seen=$(status_of "$1" | awk -v path="$(path "$1")" '/^== /{keep=index($0, path)>0} keep')
  grep -qiE 'Real client IP.*(verified|Verified)' <<<"$seen" || { echo "$seen"; return 1; }
}
status_of() {
  if [ "$1" = source ]; then su deployer -s /bin/bash -c '/home/deployer/.local/bin/electerm-captcha --lang en status' </dev/null 2>&1; else "$cli" --lang en status </dev/null 2>&1; fi
}
# The proof is in a file of root's own, included in the site.
private_header() { grep -c 'include /etc/captcha-plus-nginx/' "/etc/nginx/conf.d/$1.conf" || true; }
repair_operations() {
  local x=$1
  step "$x: permission, repair and its undoing"
  alone "$x" 'authorize' run "authorize-$x" install "$x" authorize-repair --yes
  [ "$(private_header "$x")" = 0 ] || fail 'the permission alone changed the site'
  alone "$x" 'repair from the terminal' run "repair-$x" install "$x" repair-ip --yes
  [ "$(private_header "$x")" != 0 ] && [ "$(private_header "$(other "$x")")" = "${proof[$(other "$x")]}" ] || fail 'the proof is not at the chosen site only'
  proof[$x]=$(private_header "$x")
  proved "$x" || fail "$x: not shown as verified"
  site "$x"
  alone "$x" 'revoke the permission' run "revoke-$x" install "$x" revoke-web-repair --yes
  alone "$x" 'restore the proxy' run "restore-$x" install "$x" revoke-repair --yes
  [ "$(private_header "$x")" = 0 ] || fail 'the proof is still in the site'
  proof[$x]=0
  site "$x"
}
# A repair is for a service on 127.0.0.1: the other address is refused before
# anything is written, also by way of the one port both have.
refuse() {
  ! install docker authorize-repair --yes >"$WORK/address.log" 2>&1 </dev/null || { cat "$WORK/address.log"; fail 'a container on 127.0.0.2 got the permission'; }
  grep -q 'Publish the container only on 127.0.0.1' "$WORK/address.log" || { cat "$WORK/address.log"; fail 'the refusal does not say what to change'; }
}
before=$(seen docker)
alone docker 'authorize at the other address' refuse
[ "$(seen docker)" = "$before" ] && [ "$(private_header docker)" = 0 ] || fail 'the refusal changed something'
old=$docker_at docker_at=127.0.0.1:$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
sed -i "s/$old:/$docker_at:/" "$compose"
sed -i "s/$old;/$docker_at;/" /etc/nginx/conf.d/docker.conf
move() { dc up -d electerm-web >/dev/null 2>&1; }
alone docker 'a port of its own on 127.0.0.1' move
wait_status 401 "$(url docker)/captcha-settings/" 120
nginx -t -q && systemctl reload nginx.service
wait_site "https://$(domain docker)/" --resolve "$(domain docker):443:127.0.0.1"
declare -A proof=([source]=0 [docker]=0)
repair_operations source
repair_operations docker
# Both repaired at the same time, and only one of them withdrawn.
run both-source install source repair-ip --yes
run both-docker install docker repair-ip --yes
[ "$(private_header source)" != 0 ] && [ "$(private_header docker)" != 0 ] || fail 'not both are repaired'
alone docker 'restore the proxy of one of two repaired' run both-restore install docker revoke-repair --yes
[ "$(private_header source)" != 0 ] && [ "$(private_header docker)" = 0 ] || fail 'the wrong site was restored'
proved source || fail 'source: no longer verified'
pass 'each repair belongs to its own deployment'
