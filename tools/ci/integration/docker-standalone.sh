#!/usr/bin/env bash
# A root-administered Docker host whose Electerm Web was started with
# `docker run`: no Compose file, no Compose project. Runs like docker-host.sh.
#   install   a first installation on a new data volume; the container keeps
#             its image, environment, volumes, networks, ports, limits, labels
#             and restart policy, and stays outside Compose
#   stop      docker stop waits for a slow component of the host
#   repair    the console's one-click repair through Nginx; the proxy trust
#             follows the container to another network gateway; authorizing
#             again upgrades an earlier helper
#   rerun     the administrator runs the container again (another image and
#             setting) without CAPTCHA Plus: never served with the password
#             alone, adopted as it now is
#   recover   a recreation interrupted halfway is undone; backup, restore
#             and restart keep the container as it is
#   remove    revoke and uninstall give the container back as it was
set -euo pipefail
. /it/lib.sh
: "${WORK:?}" "${ELECTERM_WEB_TAG:?}"
domain=ci.example.test
name="cp-alone-$$"
record=$WORK/standalone/$name/container.json
home=$WORK/standalone/$name/.captcha-plus-electerm-web
port=$(python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])')
official=zxdong262/electerm-web:$ELECTERM_WEB_TAG
next_image=zxdong262/electerm-web:it-next-$$
cleanup() {
  systemctl list-units --all --plain --no-legend 'captcha-plus-agent-*' 2>/dev/null | awk '{print $1}' | xargs -r systemctl disable --now >/dev/null 2>&1 || true
  docker rm -f -v "$name" "$name.captcha-plus-previous" >/dev/null 2>&1 || true
  docker volume rm "$name-data" >/dev/null 2>&1 || true
  docker network rm "$name-front" "$name-extra" >/dev/null 2>&1 || true
  docker rmi "$next_image" >/dev/null 2>&1 || true
}
trap cleanup EXIT
git config --global --add safe.directory '*'
install() { bash /src/install.sh docker "$1" --compose-file "$record" --yes "${@:2}"; }
secret=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')
start() {
  docker run -d --name "$name" --init --restart unless-stopped --memory 900m --pids-limit 400 \
    --network "$name-front" --network-alias terminal --add-host db.example.test:192.0.2.9 \
    --label ci.owner=administrator -p "127.0.0.1:$port:5577" \
    -e HOST=0.0.0.0 -e ENABLE_AUTH=1 -e "SERVER_PASS=$secret" -e DB_PATH=/home/electerm/data "$@"
}
# What must survive a recreation: everything but the identity Docker assigns
# and the CAPTCHA Plus mounts and label.
facts() {
  docker inspect "$name" | python3 -c '
import json, sys
i = json.load(sys.stdin)[0]
ours = ("/opt/electerm-captcha-plus", "/app/electerm-web/config.js", "/opt/electerm-captcha-plus-host", "/home/electerm/data/captcha-plus/online-update")
c, h = i["Config"], i["HostConfig"]
print(json.dumps({
    "image": [i["Image"], c["Image"]], "env": sorted(c["Env"]), "cmd": c["Cmd"], "entry": c["Entrypoint"],
    "labels": {k: v for k, v in (c["Labels"] or {}).items() if "captcha-plus" not in k},
    "volumes": sorted([m["Type"], m.get("Name") or m["Source"], m["Destination"]] for m in i["Mounts"] if m["Destination"] not in ours),
    "host": {k: v for k, v in h.items() if k not in ("Binds", "Mounts", "ContainerIDFile")},
    "networks": {n: sorted(a for a in v["Aliases"] or [] if a != i["Id"][:12]) for n, v in i["NetworkSettings"]["Networks"].items()},
}, sort_keys=True, indent=1))'
}
unit() { systemctl list-units --plain --no-legend 'captcha-plus-agent-*' | awk '{print $1}'; }
journal() { journalctl -u "$(unit)" --no-pager; }
console() { docker exec "$name" node --input-type=module -e "const q=(await import('/opt/electerm-captcha-plus/settings/update-queue.js')).createUpdateQueue('/home/electerm/data/captcha-plus');$1"; }

step "Official image $ELECTERM_WEB_TAG started with docker run"
docker network create "$name-front" >/dev/null
docker network create "$name-extra" >/dev/null
start -v "$name-data:/home/electerm/data" -v /home/electerm/anonymous "$official" >/dev/null
docker network connect "$name-extra" "$name"
wait_status 200 "http://127.0.0.1:$port/" 180
[ "$(docker exec "$name" node -p 'require("/app/electerm-web/package.json").version')" = "${ELECTERM_WEB_TAG%%@*}" ] || fail 'the image holds another version than its tag'
docker exec "$name" sh -c 'echo kept > /home/electerm/anonymous/file; echo kept > /home/electerm/data/file'
facts >"$WORK/facts.before"
pass 'running without CAPTCHA Plus and without Compose'

step 'First installation on the new data volume'
install install --online-update >"$WORK/install.log" 2>&1 || { cat "$WORK/install.log"; docker logs --tail 20 "$name"; fail 'install failed'; }
grep -q "Standalone container: $name" "$WORK/install.log" || { cat "$WORK/install.log"; fail 'the plan does not name the container'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
facts | diff "$WORK/facts.before" - || fail 'the container changed beyond CAPTCHA Plus'
[ -z "$(docker inspect --format '{{index .Config.Labels "com.docker.compose.project"}}' "$name")" ] || fail 'the container became a Compose project'
[ "$(docker exec "$name" cat /home/electerm/anonymous/file /home/electerm/data/file)" = $'kept\nkept' ] || fail 'data lost'
[ -z "$(docker ps -aq --filter "name=captcha-plus-previous")" ] || fail 'the previous container was left behind'
[ "$(stat -c %U:%a "$record")" = root:600 ] || fail 'the record is not private'
systemctl is-active --quiet "$(unit)" || fail 'host agent not running'
pass 'same container as before, with CAPTCHA Plus; data, networks and limits kept'

step 'Stopped by Docker while a component of the host needs four seconds and a shell is open'
data=/home/electerm/data
slow_component "$WORK/component"
owner=$(docker exec "$name" stat -c %u:%g "$data")
docker exec "$name" mkdir -p "$data/widgets"
docker cp -q "$WORK/component/slow-stop" "$name:$data/widgets/slow-stop"
docker exec --user 0 "$name" chown -R "$owner" "$data/widgets"
work_at_stop "http://127.0.0.1:$port" "$secret" "$data/slow-stop.txt" 4000
begin=$(date +%s%3N)
docker stop "$name" >/dev/null
took=$(( $(date +%s%3N) - begin ))
[ "$(docker inspect --format '{{.State.ExitCode}}' "$name")" = 0 ] || { docker logs --tail 20 "$name"; fail 'not a clean end'; }
docker logs "$name" 2>&1 | confirmed_stops 'docker stop'
docker start "$name" >/dev/null
wait_status 200 "http://127.0.0.1:$port/" 120
[ "$(docker exec "$name" cat "$data/slow-stop.txt")" = 'began finished' ] || fail 'the component was cut off'
[ "$took" -ge 4000 ] && [ "$took" -lt 9000 ] || fail "docker stop took $took ms"
docker exec --user 0 "$name" rm -r "$data/widgets" "$data/slow-stop.txt"
pass "docker stop: exit code 0 after $took ms, of ten seconds; the component finished"

step 'One-click repair through Nginx'
certs=/www/server/panel/vhost/cert/$domain
mkdir -p "$certs"
openssl req -x509 -newkey rsa:2048 -nodes -days 2 -subj "/CN=$domain" -keyout "$certs/site.key" -out "$certs/site.crt" 2>/dev/null
cat > "/www/server/panel/vhost/nginx/$domain.conf" <<NGINX
server {
    listen 127.0.0.1:443 ssl;
    server_name $domain;
    ssl_certificate $certs/site.crt;
    ssl_certificate_key $certs/site.key;
    location / { proxy_pass http://127.0.0.1:$port; proxy_set_header Host \$host; proxy_set_header Upgrade \$http_upgrade; proxy_set_header Connection "upgrade"; }
}
NGINX
cp "/www/server/panel/vhost/nginx/$domain.conf" "$WORK/site.before"
nginx -t >/dev/null 2>&1 && systemctl reload nginx.service
probe=(-k --resolve "$domain:443:127.0.0.1" --interface 127.0.0.2)
wait_site "https://$domain/" "${probe[@]}"
expect_status 404 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
install authorize-repair >"$WORK/auth.log" 2>&1 || { cat "$WORK/auth.log"; fail 'authorize failed'; }
sleep 6
console 'q.enqueueRepair()' >/dev/null
result=
for _ in $(seq 150); do
  result=$(console "const s=q.status();console.log(s.operation==='repair-ip'&&['succeeded','failed'].includes(s.state)?s.state+' '+(s.errorCode||''):'')" 2>/dev/null || true)
  # While the container restarts there is no answer, whatever Docker prints.
  case $result in succeeded*|failed*) break;; esac
  sleep 2
done
[ "${result%% *}" = succeeded ] || { journal | tail -40; fail "repair: $result"; }
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
expect_status 404 "http://127.0.0.1:$port/captcha-settings/proxy-check" -H 'X-Electerm-Client-IP: 127.0.0.2' -H "X-Electerm-Proxy-Token: $(printf 'f%.0s' $(seq 64))"
gateway() { sed -n 's/^PLUS_TRUSTED_PROXY_IPS=//p' "$home/host/proxy-trust.env"; }
first=$(gateway)
pass "repaired with a certificate this host does not trust; trusted proxy = $first + token"

step 'Authorized again after the repair: an earlier helper is upgraded, the sites are proved again'
helper=$(echo /usr/local/lib/captcha-plus-proxy/*/helper)
git -C /src show v0.14.0:scripts/proxy-root.py >"$WORK/helper.old" && cat "$WORK/helper.old" >"$helper"
git -C /src show v0.14.0:scripts/proxy_config.py >"$WORK/config.old" && cat "$WORK/config.old" >"${helper%/*}/proxy_config.py"
install authorize-repair >"$WORK/again.log" 2>&1 || { cat "$WORK/again.log"; fail 'authorizing a repaired deployment again failed'; }
cmp -s "$helper" /src/scripts/proxy-root.py && cmp -s "${helper%/*}/proxy_config.py" /src/scripts/proxy_config.py || fail 'the helper was not upgraded'
install repair-ip >"$WORK/again.log" 2>&1 || { cat "$WORK/again.log"; fail 'terminal repair of a repaired deployment failed'; }
grep -q "$domain: .*Verified over HTTPS" "$WORK/again.log" || { cat "$WORK/again.log"; fail 'no end-to-end result'; }
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
pass 'helper upgraded in place; repaired and verified again from the terminal'

step 'The container moves to another network: the trust follows its gateway'
docker network disconnect "$name-front" "$name"
docker restart "$name" >/dev/null
for _ in $(seq 60); do [ "$(gateway)" != "$first" ] && break; sleep 1; done
[ "$(gateway)" = "$(docker network inspect --format '{{(index .IPAM.Config 0).Gateway}}' "$name-extra")" ] || { journal | tail -20; fail "trust still names $(gateway)"; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 90
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
pass 'repaired route works again without another repair'

step 'The administrator runs the container again: another image, another setting, no CAPTCHA Plus'
entry=$(docker image inspect --format '{{json .Config.Entrypoint}}' "$official")
cmd=$(docker image inspect --format '{{json .Config.Cmd}}' "$official")
id=$(docker create "$official")
docker commit --change "ENTRYPOINT ${entry/null/[]}" --change "CMD ${cmd/null/[]}" --change 'LABEL ci.derived=1' "$id" "$next_image" >/dev/null
docker rm "$id" >/dev/null
docker rm -f "$name" >/dev/null
( while :; do
    a=$(curl -s -o /dev/null -w '%{http_code}' --max-time 1 --noproxy '*' "http://127.0.0.1:$port/" || true)
    b=$(curl -s -o /dev/null -w '%{http_code}' --max-time 1 --noproxy '*' "http://127.0.0.1:$port/captcha-settings/" || true)
    [ "$a$b" = 200404 ] && echo exposed
    sleep 0.2
  done ) >"$WORK/exposure.log" & watcher=$!
start -e CI_SETTING=new -v "$name-data:/home/electerm/data" "$next_image" >/dev/null
settled=
for _ in $(seq 90); do
  [ "$(curl -s -o /dev/null -w '%{http_code}' --max-time 3 --noproxy '*' "http://127.0.0.1:$port/captcha-settings/" || true)" = 401 ] && { settled=1; break; }
  sleep 1
done
kill "$watcher"; wait "$watcher" 2>/dev/null || true
[ -n "$settled" ] || { journal | tail -30; fail 'CAPTCHA Plus did not come back'; }
[ ! -s "$WORK/exposure.log" ] || fail 'sign-in was served with the password alone'
[ "$(docker inspect --format '{{.Config.Image}}' "$name")" = "$next_image" ] || fail 'the new image was replaced by the old one'
grep -q CI_SETTING=new <<<"$(docker inspect --format '{{json .Config.Env}}' "$name")" || fail 'the new setting was lost'
[ "$(docker inspect --format '{{.HostConfig.RestartPolicy.Name}} {{.HostConfig.Memory}}' "$name")" = 'unless-stopped 943718400' ] || fail 'limits or restart policy lost'
pass 'ended at once, then started as the administrator defined it, with CAPTCHA Plus'

step 'A recreation interrupted halfway is undone'
systemctl stop "$(systemctl list-units --all --plain --no-legend 'captcha-plus-agent-*' | awk '{print $1}')"
docker rename "$name" "$name.captcha-plus-previous"
docker stop "$name.captcha-plus-previous" >/dev/null
docker create --name "$name" "$official" >/dev/null
install upgrade --online-update >"$WORK/recover.log" 2>&1 || { cat "$WORK/recover.log"; fail 'upgrade after an interruption failed'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
grep -q CI_SETTING=new <<<"$(docker inspect --format '{{json .Config.Env}}' "$name")" || fail 'recovered the wrong container'
[ -z "$(docker ps -aq --filter "name=captcha-plus-previous")" ] || fail 'the previous container was left behind'
pass 'the container that was in use is back, upgraded'

step 'Backup, restore and restart of a standalone container'
key() { docker exec "$name" sha256sum /home/electerm/data/captcha-plus/settings.key; }
before=$(key)
install backup >"$WORK/backup.log" 2>&1 || { cat "$WORK/backup.log"; fail 'backup failed'; }
saved=$(sed -n 's/.*Backup ID: //p' "$WORK/backup.log")
install restore --backup "$saved" >"$WORK/restore.log" 2>&1 || { cat "$WORK/restore.log"; fail 'restore failed'; }
install restart >"$WORK/restart.log" 2>&1 || { cat "$WORK/restart.log"; fail 'restart failed'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
[ "$(key)" = "$before" ] || fail 'the settings key changed'
grep -q CI_SETTING=new <<<"$(docker inspect --format '{{json .Config.Env}}' "$name")" || fail 'the container lost a setting'
expect_status 204 "https://$domain/captcha-settings/proxy-check" "${probe[@]}"
pass 'restored and restarted as it was, proxy trust included'

step 'No usable sign-in CAPTCHA: replaced from the host'
module() { docker exec "$name" node --input-type=module -e "const s=(await import('/opt/electerm-captcha-plus/settings/store.js')).openSecurityStore('/home/electerm/data/captcha-plus');$1;s.close()"; }
policy() { module 'console.log(s.read().value.CAPTCHA_TYPE)'; }
module "s.save(s.read().revision,{CAPTCHA_TYPE:'turnstile',TURNSTILE_SITE_KEY:'unusable-fixture-key',TURNSTILE_SECRET_KEY:'unusable-fixture-key',TURNSTILE_HOSTNAME:'localhost'})"
docker restart "$name" >/dev/null
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
install recover-captcha >"$WORK/captcha.log" 2>&1 || { cat "$WORK/captcha.log"; fail 'the recovery failed'; }
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
[ "$(policy)" = altcha ] || fail "the sign-in CAPTCHA is $(policy)"
! grep -q 'unusable-fixture-key' "$WORK/captcha.log" || fail 'a saved key is shown'
altcha_sign_in "http://127.0.0.1:$port" "$secret" "$home/extension" || fail 'the new CAPTCHA does not let the administrator in'
pass 'ALTCHA instead of the unusable one; the administrator signs in with it'

step 'CAPTCHA parameters on a container without a Compose file'
settings=$(docker inspect --format '{{range .Mounts}}{{if eq .Destination "/home/electerm/data"}}{{.Source}}{{end}}{{end}}' "$name")/captcha-plus
install enable-captcha --provider image >"$WORK/on.log" 2>&1 || { cat "$WORK/on.log"; fail 'switching on failed'; }
expect_asked altcha,image "http://127.0.0.1:$port" 'image on'
install disable-captcha --provider altcha --temporary 5 >"$WORK/off.log" 2>&1 || { cat "$WORK/off.log"; fail 'the temporary change failed'; }
expect_asked image "http://127.0.0.1:$port" 'ALTCHA off for a limited time'
change_ends "$settings" -1
docker restart "$name" >/dev/null
wait_status 401 "http://127.0.0.1:$port/captcha-settings/" 120
expect_asked altcha,image "http://127.0.0.1:$port" 'started after its end'
pass 'on, off for a limited time and back'

step 'Revoke and uninstall give the container back'
install revoke-repair >"$WORK/revoke.log" 2>&1 || { cat "$WORK/revoke.log"; fail 'revoke failed'; }
cmp -s "/www/server/panel/vhost/nginx/$domain.conf" "$WORK/site.before" || fail 'site not restored'
install uninstall >"$WORK/uninstall.log" 2>&1 || { cat "$WORK/uninstall.log"; fail 'uninstall failed'; }
wait_status 200 "http://127.0.0.1:$port/" 120
expect_status 404 "http://127.0.0.1:$port/captcha-settings/"
[ -z "$(systemctl list-units --all --plain --no-legend 'captcha-plus-agent-*')" ] || fail 'agent left behind'
mounts=$(docker inspect --format '{{range .Mounts}}{{.Destination}} {{end}}' "$name")
[ "$mounts" = '/home/electerm/data ' ] || fail "mounts left: $mounts"
[ "$(docker exec "$name" cat /home/electerm/data/file)" = kept ] || fail 'data lost'
sleep 8
expect_status 404 "http://127.0.0.1:$port/captcha-settings/"
# How the manager names it now: a container of its own, no Compose project and
# no file that is not there.
label=$(python3 - "$record" <<'PY'
import os, sys
sys.path.insert(0, '/src/scripts')
os.environ['CAPTCHA_PLUS_LANG'] = 'en'
import tui
from manager import overview
print(tui.deployment_label(overview.Plain(), 'docker', sys.argv[1], None, 'electerm-web'))
PY
)
grep -q 'Deployment *Standalone Docker container' <<<"$label" && grep -q "Container *$name (" <<<"$label" || { echo "$label"; fail 'not named as a docker run container'; }
grep -q "Backend *127.0.0.1:$port\$" <<<"$label" || { echo "$label"; fail 'the address on the host is not shown'; }
! grep -q 'Compose\|standalone-' <<<"$label" || { echo "$label"; fail 'a Compose project is invented'; }
[ -e "$record" ] || grep -q 'Record *none' <<<"$label" || { echo "$label"; fail 'a missing record is named'; }
pass 'the container runs as before the installation and is listed as what it is'

step 'What the administrator read'
for log in install auth again recover backup restart captcha on off revoke uninstall; do clean_transcript "$(cat "$WORK/$log.log")" "$log"; done
