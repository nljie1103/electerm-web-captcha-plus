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
# (tools/ci/prepare-host.sh <sha> <dir> --build). The proxy-login scenarios use
# a site as a visitor does, with a browser on this machine (proxy-browser.js);
# two of them also run vendor-login, the commercial CAPTCHAs with simulated
# vendors, which can be started alone (vendor-login, docker-vendor-login).
# docker-standalone also runs deployments, two of them on one host, which can
# be started alone as well; source-lifecycle in the same way source-deployments,
# login-limiter workers (two processes of one site) and authorization-reuse
# mixed-deployments (a source installation beside a Compose one).
# docker-compose uses the local Docker engine with a uniquely named project
# that is removed afterwards. CI_SCRATCH_DIR, a directory on a disk with more
# space than Docker's own, takes the deployment user's files of a container
# scenario.
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo=$(cd -- "$here/../../.." && pwd -P)
scenario=${1:?usage: run.sh <scenario>|all}
SCENARIOS='source-lifecycle nginx-repair helper-upgrade terminal-migration authorization-reuse nginx-repair-sudo-rs authorization-reuse-sudo-rs nginx-repair-panel nginx-repair-panel-sudo-rs proxy-topologies proxy-topologies-panel proxy-login proxy-login-panel login-limiter docker-compose docker-host docker-standalone docker-proxy-login docker-proxy-login-panel'
containers=() browser='' shared='' scratch=''
# The newest official image tested, by digest (docs/compatibility.md).
NEWEST_TAG=6.8.6
NEWEST_DIGEST=sha256:60c3ec0436accf0c7fb8997761f9df63396e8843c81a6540864bc82866ac45fd

cleanup() {
  [ -z "$browser" ] || kill "$browser" 2>/dev/null || true
  [ -z "$shared" ] || rm -rf "$shared"
  for name in "${containers[@]}"; do
    if [ "${KEEP_CONTAINER:-0}" = 1 ]; then echo "kept container $name"; else docker rm -f "$name" >/dev/null 2>&1 || true; fi
  done
  [ -z "$scratch" ] || drop_scratch
}
trap cleanup EXIT
# between two scenarios of one job
next_one() { cleanup; containers=() browser='' shared=''; }

# The files belong to the container's users: removed with the image's own root.
drop_scratch() {
  docker run --rm --entrypoint find --volume "$scratch:/w" "$scratch_image" /w -mindepth 1 -delete 2>/dev/null || true
  docker volume rm "$(basename "$scratch")" >/dev/null 2>&1 || true
  rmdir "$scratch" 2>/dev/null || true
  scratch=''
}

# visitor_browser: a real browser on this machine for the proxy-login
# scenarios, asked through $shared (Chromium at CHROMIUM_PATH or PLAYWRIGHT_CHANNEL).
visitor_browser() {
  shared=$(mktemp -d /tmp/captcha-plus-browser-XXXXXX)
  chmod 0777 "$shared"
  node "$here/proxy-browser.js" "$shared" &
  browser=$!
}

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
  local mounts=()
  case $1 in proxy-login|vendor-login) visitor_browser; mounts=(--volume "$shared:/browser");; esac
  if [ -n "${CI_SCRATCH_DIR:-}" ]; then
    # A named volume: Docker fills it with the image's own /home first.
    scratch_image=$image
    scratch=$(mktemp -d "$CI_SCRATCH_DIR/captcha-plus-home-XXXXXX")
    docker volume create --opt type=none --opt o=bind --opt "device=$scratch" "$(basename "$scratch")" >/dev/null
    mounts+=(--volume "$(basename "$scratch"):/home")
  fi
  docker run --detach --name "$name" --privileged --cgroupns=private "${mounts[@]}" \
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
  docker exec --user deployer --workdir /home/deployer --env CI_ADMIN_PASSWORD --env STEPS --env "LAYOUT=$layout" --env DEPLOY=source --env TRACE "$name" bash "/it/$1.sh"
}

# docker_host <script> [panel|debian-12]: a root-administered Docker host with
# the BT/aaPanel Nginx layout or the distribution's Nginx. It
# shares this machine's network and Docker engine, so the Compose project it
# manages runs as a sibling container; WORK has the same path on both sides.
# Nginx listens on loopback only, so nothing is exposed beyond this machine.
docker_host() {
  local system=${2:-panel} work plugin state=''
  local name="captcha-plus-it-$1-docker-$system-$$" image="captcha-plus-integration:$system" dockerfile="$here/Dockerfile" layout=system main=()
  [ "$system" != panel ] || { dockerfile="$here/Dockerfile.panel"; layout=panel; }
  plugin=$(docker info --format '{{range .ClientInfo.Plugins}}{{if eq .Name "compose"}}{{.Path}}{{end}}{{end}}')
  [ -x "$plugin" ] || { echo "docker compose plugin not found" >&2; exit 2; }
  # v0.8.2, installed first in docker-host, knows no digest in an image name:
  # there the tag is made to mean the pinned image.
  local official=zxdong262/electerm-web tag=$NEWEST_TAG
  docker image inspect "$official@$NEWEST_DIGEST" >/dev/null 2>&1 || docker pull -q "$official@$NEWEST_DIGEST"
  docker tag "$official@$NEWEST_DIGEST" "$official:$NEWEST_TAG"
  [ "$1" = docker-host ] || tag=$NEWEST_TAG@$NEWEST_DIGEST
  work=$(mktemp -d /tmp/captcha-plus-dh-XXXXXX)
  docker build --quiet --tag "$image" --file "$dockerfile" "$here" >/dev/null
  if [ "$system" = panel ]; then
    # Root-owned, loopback-only copy of the panel's main configuration.
    docker run --rm --entrypoint sh --volume "$work:/w" "$image" -c \
      "sed 's/listen 888;/listen 127.0.0.1:888;/' /www/server/nginx/conf/nginx.conf > /w/nginx.conf && chmod 0644 /w/nginx.conf"
    main=(--volume "$work/nginx.conf:/www/server/nginx/conf/nginx.conf:ro")
  fi
  # As on any Docker host, root reads the volumes where the engine keeps them.
  local volumes
  volumes=$(docker info --format '{{.DockerRootDir}}')/volumes
  containers+=("$name")
  local mounts=()
  case $1 in
    proxy-login|vendor-login) visitor_browser; mounts=(--volume "$shared:/browser");;
    mixed-deployments) mounts=(--volume "$(cd "${HOST_DIR:?set HOST_DIR for the source installation}" && pwd -P):/host-src:ro");;
  esac
  docker run --detach --name "$name" --privileged --cgroupns=private --network host "${mounts[@]}" \
    --tmpfs /run --tmpfs /run/lock \
    --volume "$volumes:$volumes" \
    --volume "$repo:/src:ro" --volume "$here:/it:ro" --volume "$work:$work" \
    --volume /var/run/docker.sock:/var/run/docker.sock \
    --volume "$(command -v docker):/usr/bin/docker:ro" \
    --volume "$plugin:/usr/libexec/docker/cli-plugins/docker-compose:ro" \
    "${main[@]}" \
    "$image" >/dev/null
  for _ in $(seq 60); do
    state=$(docker exec "$name" systemctl is-system-running 2>/dev/null || true)
    case $state in running|degraded) break;; esac
    sleep 1
  done
  case $state in running|degraded) ;; *) echo "systemd did not start: $state" >&2; exit 1;; esac
  local status=0
  docker exec --env "WORK=$work" --env "ELECTERM_WEB_TAG=$tag" --env "LAYOUT=$layout" --env DEPLOY=docker --env TRACE "$name" bash "/it/$1.sh" || status=$?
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
    # Two deployments on one host: no job of its own either.
    docker-standalone) docker_host "$1"; next_one; docker_host deployments ;;
    docker-host|deployments) docker_host "$1" ;;
    # The commercial vendors (simulated) belong to these two: no job of their own.
    docker-proxy-login) docker_host proxy-login debian-12; next_one; docker_host vendor-login debian-12 ;;
    # Two source deployments that share a port: no job of its own.
    source-lifecycle) in_container "$1"; next_one; in_container source-deployments ;;
    proxy-login) in_container proxy-login; next_one; in_container vendor-login ;;
    # Two processes of one site; a source and a Compose deployment on one
    # machine: no jobs of their own.
    login-limiter) in_container "$1"; next_one; in_container workers ;;
    authorization-reuse) in_container "$1"; next_one; docker_host mixed-deployments debian-12 ;;
    mixed-deployments) docker_host "$1" debian-12 ;;
    docker-vendor-login) docker_host vendor-login debian-12 ;;
    docker-proxy-login-panel) docker_host proxy-login panel ;;
    *-panel-sudo-rs) in_container "${1%-panel-sudo-rs}" panel-ubuntu-26.04 ;;
    *-sudo-rs) in_container "${1%-sudo-rs}" ubuntu-26.04 ;;
    *-panel) in_container "${1%-panel}" panel ;;
    source-deployments|nginx-repair|helper-upgrade|terminal-migration|proxy-topologies|vendor-login|workers) in_container "$1" ;;
    *) echo "unknown scenario: $1" >&2; exit 2 ;;
  esac
  echo "PASS integration $1"
}

if [ "$scenario" = all ]; then
  for name in $SCENARIOS; do run_one "$name"; done
else
  run_one "$scenario"
fi
