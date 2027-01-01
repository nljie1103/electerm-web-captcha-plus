# proxy-login.sh for source installations of the deployment user: two official
# hosts with a systemd service each. Sourced, not executed.
# shellcheck shell=bash disable=SC2034,SC2154
LISTEN=
port() { [ "$1" = main ] && echo 5577 || echo 5578; }
host_dir() { [ "$1" = main ] && echo "$HOST_DIR" || echo "$HOME/second/electerm-web"; }
file_of_deployment() { host_dir main; }
service() { [ "$1" = main ] && echo electerm-web.service || echo electerm-second.service; }
data() { [ "$1" = main ] && echo "$HOME/electerm-data" || echo "$HOME/second/data"; }

deploy() {
  setup_host
  mkdir -p "$HOME/second/data" && chmod 700 "$HOME/second/data"
  # Hard links: the two hosts share their unchanged files, not .env.
  cp -al "$HOST_DIR" "$HOME/second/"
  sed -i "s/^PORT=.*/PORT=5578/; s#^DB_PATH=.*#DB_PATH=$HOME/second/data#; s/^SERVER_PASS=.*/SERVER_PASS=$(head -c 18 /dev/urandom | base64 | tr -dc 'A-Za-z0-9')/" "$HOME/second/electerm-web/.env"
  # A shell to talk to, in this throwaway container only.
  sed -i '/^DISABLE_LOCAL_TERMINAL=/d' "$HOST_DIR/.env" "$HOME/second/electerm-web/.env"
  sed "s#$HOME/electerm-web#$HOME/second/electerm-web#g" /etc/systemd/system/electerm-web.service | admin tee /etc/systemd/system/electerm-second.service >/dev/null
  host_alone electerm-second.service
  admin systemctl restart electerm-web.service </dev/null
  admin systemctl enable --now electerm-second.service >/dev/null 2>&1 </dev/null
  serving main
  serving neighbour
}
serving() { wait_status 200 "http://127.0.0.1:$(port "$1")/" 90 >/dev/null; }
asked() { with_tty y bash "$EXT_SRC/install.sh" source "$2" --host "$(host_dir "$1")" --systemd "$(service "$1")" >"$HOME/manage.log" 2>&1; }
cli_check() { with_tty '' env CAPTCHA_PLUS_LANG=en bash "$EXT_SRC/install.sh" source verify-proxy --host "$(host_dir main)" --systemd "$(service main)" 2>&1; }
manage() {
  local which=$1 action=$2
  asked "$which" "$action" || { cat "$HOME/manage.log"; host_log; fail "$which: $action failed"; }
  serving "$which"
  pass "$which: $action"
}
extension() { echo "$(host_dir "$1")-captcha-plus-installed"; }
require_altcha() {
  node --input-type=module -e "const s=(await import('$(extension "$1")/settings/store.js')).openSecurityStore('$(data "$1")/captcha-plus');s.save(s.read().revision,{CAPTCHA_TYPE:'altcha'});s.close()"
  admin systemctl restart "$(service "$1")" </dev/null
  serving "$1"
}
# What the host keeps of the last verification.
verified_file() { echo "$(data main)/captcha-plus/proxy-verification.json"; }
status_json() { node --input-type=module -e "const q=(await import('$(extension "$1")/settings/update-queue.js')).createUpdateQueue('$(data "$1")/captcha-plus');console.log(JSON.stringify(q.status()))" 2>/dev/null; }
field() { status_json "$1" | node -e "let t='';process.stdin.on('data',d=>t+=d).on('end',()=>{let v;try{v=process.argv[1].split('.').reduce((o,k)=>o?.[k],JSON.parse(t))}catch{};console.log(String(v??''))})" "$2"; }
# From here on both units are ordinary ones, and no stop may be forced.
ordinary() { ordinary_unit electerm-second.service; ordinary_unit electerm-web.service; }
stopped_cleanly() { clean_stops "$(service main)" 'the first deployment'; clean_stops "$(service neighbour)" 'the second deployment'; }
identity() { systemctl show -p MainPID,ExecMainStartTimestampMonotonic "$(service "$1")" | tr '\n' ' '; }
trust() { grep '^PLUS_' "$(host_dir "$1")/.env" | sha256sum || true; }
named_in_plan() {
  local file
  for file in "$@" "127.0.0.1:$(port main)" "$domain" "$alias"; do grep -qF "$file" "$HOME/manage.log" || { cat "$HOME/manage.log"; fail "the plan does not name $file"; }; done
}
host_log() { worker_journal; }
# Seen from Nginx in this container, the browser is the bridge's gateway.
address=$(hostname -I | awk '{print $1}')
visitor() {
  python3 -c '
import socket, struct
for line in open("/proc/net/route"):
    f = line.split()
    if f[1] == "00000000": print(socket.inet_ntoa(struct.pack("<L", int(f[2], 16)))); break'
}
browser() {
  BROWSER_ADDRESS=$address BROWSER_PASSWORD=$(sed -n 's/^SERVER_PASS=//p' "$(host_dir "$1")/.env") node /it/ask-browser.js "${@:2}"
}
