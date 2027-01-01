# proxy-login.sh for a Docker host administered as root (run.sh docker_host):
# the deployment under test is a Compose project, the second one a container
# started with `docker run`. Sourced, not executed.
# shellcheck shell=bash disable=SC2034,SC2154
: "${WORK:?}" "${ELECTERM_WEB_TAG:?}"
LISTEN=127.0.0.1:
HOME=$WORK/home
mkdir -p "$HOME"
project=captcha-plus-login-$LAYOUT-$(head -c 4 /dev/urandom | od -An -tx1 | tr -d " \n")
compose=$WORK/main/docker-compose.yaml
record=$WORK/second/$project-second/container.json
image=zxdong262/electerm-web:$ELECTERM_WEB_TAG
free_port() { python3 -c 'import socket; s=socket.socket(); s.bind(("127.0.0.1", 0)); print(s.getsockname()[1])'; }
main_port=$(free_port) second_port=$(free_port)
random() { head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9'; }
main_secret=$(random) second_secret=$(random)
admin() { "$@"; } # this host is administered as root
port() { [ "$1" = main ] && echo "$main_port" || echo "$second_port"; }
file_of() { [ "$1" = main ] && echo "$compose" || echo "$record"; }
file_of_deployment() { file_of main; }
container() { if [ "$1" = main ]; then docker compose -f "$compose" -p "$project" ps -q electerm-web; else echo "$project-second"; fi; }
cleanup() {
  systemctl list-units --all --plain --no-legend 'captcha-plus-agent-*' 2>/dev/null | awk '{print $1}' | xargs -r systemctl disable --now >/dev/null 2>&1 || true
  docker compose -f "$compose" -p "$project" down --volumes --remove-orphans >/dev/null 2>&1 || true
  docker rm -f -v "$project-second" "$project-second.captcha-plus-previous" >/dev/null 2>&1 || true
  docker volume rm "$project-second" >/dev/null 2>&1 || true
}
trap cleanup EXIT
git config --global --add safe.directory '*'

deploy() {
  mkdir -p "$(dirname "$compose")"
  cat >"$compose" <<YAML
name: $project
services:
  electerm-web:
    image: $image
    init: true
    restart: unless-stopped
    ports:
      - "127.0.0.1:$main_port:5577"
    environment:
      HOST: "0.0.0.0"
      ENABLE_AUTH: "1"
      SERVER_PASS: "$main_secret"
      DB_PATH: /home/electerm/data
    volumes:
      - data:/home/electerm/data
volumes:
  data:
YAML
  docker compose -f "$compose" -p "$project" up -d --quiet-pull >/dev/null 2>&1
  docker run -d --name "$project-second" --init --restart unless-stopped -p "127.0.0.1:$second_port:5577" -v "$project-second:/home/electerm/data" \
    -e HOST=0.0.0.0 -e ENABLE_AUTH=1 -e "SERVER_PASS=$second_secret" -e DB_PATH=/home/electerm/data "$image" >/dev/null
  serving main
  serving neighbour
}
serving() { wait_status 200 "http://127.0.0.1:$(port "$1")/" 180 >/dev/null; }
asked() { bash /src/install.sh docker "$2" --compose-file "$(file_of "$1")" --yes >"$HOME/manage.log" 2>&1; }
cli_check() { CAPTCHA_PLUS_LANG=en bash /src/install.sh docker verify-proxy --compose-file "$(file_of main)" 2>&1; }
manage() {
  local which=$1 action=$2
  asked "$which" "$action" || { cat "$HOME/manage.log"; host_log; fail "$which: $action failed"; }
  serving "$which"
  pass "$which: $action"
}
module() { docker exec "$(container "$1")" node --input-type=module -e "$2"; }
require_altcha() {
  module "$1" "const s=(await import('/opt/electerm-captcha-plus/settings/store.js')).openSecurityStore('/home/electerm/data/captcha-plus');s.save(s.read().revision,{CAPTCHA_TYPE:'altcha'});s.close()"
  docker restart "$(container "$1")" >/dev/null
  serving "$1"
}
# What the host keeps of the last verification.
verified_file() { echo "$(dirname "$compose")/.captcha-plus-electerm-web/agent/proxy-verification.json"; }
status_json() { module "$1" "const q=(await import('/opt/electerm-captcha-plus/settings/update-queue.js')).createUpdateQueue('/home/electerm/data/captcha-plus');console.log(JSON.stringify(q.status()))"; }
# While the container restarts there is no answer, whatever Docker prints.
field() { { status_json "$1" 2>/dev/null || true; } | node -e "let t='';process.stdin.on('data',d=>t+=d).on('end',()=>{let v;try{v=process.argv[1].split('.').reduce((o,k)=>o?.[k],JSON.parse(t))}catch{};console.log(String(v??''))})" "$2"; }
# Docker stops a container itself; outage() measures how long that takes.
ordinary() { :; }
stopped_cleanly() { :; }
identity() { docker inspect --format '{{.Id}} {{.State.StartedAt}}' "$(container "$1")"; }
trust() { { cat "$(dirname "$(file_of "$1")")"/.captcha-plus-electerm-web/host/proxy-trust.env 2>/dev/null || true; } | sha256sum; }
named_in_plan() {
  local file
  for file in "$@" "$(port main)" "$domain" "$alias"; do grep -qF "$file" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail "the plan does not name $file"; }; done
}
host_log() { journalctl -u 'captcha-plus-agent-*' --no-pager | tail -40; }
visitor() { echo 127.0.0.1; }
browser() {
  local secret=$main_secret
  [ "$1" = main ] || secret=$second_secret
  BROWSER_ADDRESS=127.0.0.1 BROWSER_PASSWORD=$secret node /it/ask-browser.js "${@:2}"
}
