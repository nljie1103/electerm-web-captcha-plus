#!/usr/bin/env bash
# Real integration tests in disposable environments (Stage A and Stage B).
#
#   tools/ci/integration/run.sh <scenario>|all
#
# Container scenarios boot a privileged, throwaway container whose PID 1 is
# systemd, so sudoers rules, units and Nginx changes never touch the machine
# running the tests: Debian 12 (sudo.ws, Nginx 1.22) by default, Ubuntu 26.04
# (sudo-rs, Nginx 1.28) for the *-sudo-rs variants, the BT/aaPanel Nginx
# layout (Nginx 1.26 built with the panel's prefix) for *-panel, and that
# layout on Ubuntu 26.04 with sudo-rs for *-panel-sudo-rs. They need HOST_DIR: a
# prepared and built official Electerm Web checkout
# (tools/ci/prepare-host.sh <sha> <dir> --build).
# docker-compose uses the local Docker engine with a uniquely named project
# that is removed afterwards.
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo=$(cd -- "$here/../../.." && pwd -P)
scenario=${1:?usage: run.sh <scenario>|all}
SCENARIOS='source-lifecycle nginx-repair helper-upgrade terminal-migration authorization-reuse nginx-repair-sudo-rs authorization-reuse-sudo-rs nginx-repair-panel nginx-repair-panel-sudo-rs login-limiter docker-compose docker-host'
containers=()

cleanup() {
  for name in "${containers[@]}"; do
    if [ "${KEEP_CONTAINER:-0}" = 1 ]; then echo "kept container $name"; else docker rm -f "$name" >/dev/null 2>&1 || true; fi
  done
}
trap cleanup EXIT

# in_container <script> [debian-12|ubuntu-26.04|panel|panel-ubuntu-26.04]
in_container() {
  local system=${2:-debian-12} layout=system
  case $system in panel*) layout=panel;; esac
  local name="captcha-plus-it-$1-$system-$$" image="captcha-plus-integration:$system" dockerfile="$here/Dockerfile"
  [ "$system" = debian-12 ] || dockerfile="$here/Dockerfile.$system"
  : "${HOST_DIR:?set HOST_DIR to a prepared and built Electerm Web checkout}"
  [ -f "$HOST_DIR/dist/views/index.pug" ] || [ -d "$HOST_DIR/dist" ] || { echo "HOST_DIR has no dist/; prepare it with --build" >&2; exit 2; }
  docker build --quiet --tag "$image" --file "$dockerfile" "$here" >/dev/null
  containers+=("$name")
  docker run --detach --name "$name" --privileged --cgroupns=private \
    --tmpfs /run --tmpfs /run/lock \
    --volume "$repo:/src:ro" --volume "$(cd "$HOST_DIR" && pwd -P):/host-src:ro" --volume "$here:/it:ro" \
    "$image" >/dev/null
  local state=
  for _ in $(seq 60); do
    state=$(docker exec "$name" systemctl is-system-running 2>/dev/null || true)
    case $state in running|degraded) break;; esac
    sleep 1
  done
  case $state in running|degraded) ;; *) echo "systemd did not start: $state" >&2; exit 1;; esac
  docker exec --env CI_ADMIN_PASSWORD "$name" bash /it/container-setup.sh
  docker exec --user deployer --workdir /home/deployer --env CI_ADMIN_PASSWORD --env STEPS --env "LAYOUT=$layout" "$name" bash "/it/$1.sh"
}

# docker_host: the panel host image as a root-administered Docker host. It
# shares this machine's network and Docker engine, so the Compose project it
# manages runs as a sibling container; WORK has the same path on both sides.
# Nginx listens on loopback only, so nothing is exposed beyond this machine.
docker_host() {
  local name="captcha-plus-it-docker-host-$$" image="captcha-plus-integration:panel" work plugin state=
  plugin=$(docker info --format '{{range .ClientInfo.Plugins}}{{if eq .Name "compose"}}{{.Path}}{{end}}{{end}}')
  [ -x "$plugin" ] || { echo "docker compose plugin not found" >&2; exit 2; }
  work=$(mktemp -d /tmp/captcha-plus-dh-XXXXXX)
  docker build --quiet --tag "$image" --file "$here/Dockerfile.panel" "$here" >/dev/null
  # Root-owned, loopback-only copy of the panel's main configuration.
  docker run --rm --entrypoint sh --volume "$work:/w" "$image" -c \
    "sed 's/listen 888;/listen 127.0.0.1:888;/' /www/server/nginx/conf/nginx.conf > /w/nginx.conf && chmod 0644 /w/nginx.conf"
  containers+=("$name")
  docker run --detach --name "$name" --privileged --cgroupns=private --network host \
    --tmpfs /run --tmpfs /run/lock \
    --volume "$repo:/src:ro" --volume "$here:/it:ro" --volume "$work:$work" \
    --volume /var/run/docker.sock:/var/run/docker.sock \
    --volume "$(command -v docker):/usr/bin/docker:ro" \
    --volume "$plugin:/usr/libexec/docker/cli-plugins/docker-compose:ro" \
    --volume "$work/nginx.conf:/www/server/nginx/conf/nginx.conf:ro" \
    "$image" >/dev/null
  for _ in $(seq 60); do
    state=$(docker exec "$name" systemctl is-system-running 2>/dev/null || true)
    case $state in running|degraded) break;; esac
    sleep 1
  done
  case $state in running|degraded) ;; *) echo "systemd did not start: $state" >&2; exit 1;; esac
  local status=0
  docker exec --env "WORK=$work" --env ELECTERM_WEB_TAG "$name" bash /it/docker-host.sh || status=$?
  # Files the root container created; removed with the image's own root.
  docker run --rm --entrypoint find --volume "$work:/w" "$image" /w -mindepth 1 -delete 2>/dev/null || true
  rmdir "$work" 2>/dev/null || true
  return "$status"
}

export CI_ADMIN_PASSWORD
CI_ADMIN_PASSWORD=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)

run_one() {
  case $1 in
    docker-compose) bash "$here/docker-compose.sh" "$repo" ;;
    docker-host) docker_host ;;
    *-panel-sudo-rs) in_container "${1%-panel-sudo-rs}" panel-ubuntu-26.04 ;;
    *-sudo-rs) in_container "${1%-sudo-rs}" ubuntu-26.04 ;;
    *-panel) in_container "${1%-panel}" panel ;;
    source-lifecycle|nginx-repair|helper-upgrade|terminal-migration|authorization-reuse|login-limiter) in_container "$1" ;;
    *) echo "unknown scenario: $1" >&2; exit 2 ;;
  esac
  echo "PASS integration $1"
}

if [ "$scenario" = all ]; then
  for name in $SCENARIOS; do run_one "$name"; done
else
  run_one "$scenario"
fi
