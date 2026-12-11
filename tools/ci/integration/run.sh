#!/usr/bin/env bash
# Real integration tests in disposable environments (Stage A and Stage B).
#
#   tools/ci/integration/run.sh source-lifecycle|nginx-repair|helper-upgrade|docker-compose|all
#
# source-lifecycle and nginx-repair boot a privileged, throwaway container
# whose PID 1 is systemd, so sudoers rules, units and Nginx changes never touch
# the machine running the tests. They need HOST_DIR: a prepared and built
# official Electerm Web checkout (tools/ci/prepare-host.sh <sha> <dir> --build).
# docker-compose uses the local Docker engine with a uniquely named project
# that is removed afterwards.
set -euo pipefail

here=$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)
repo=$(cd -- "$here/../../.." && pwd -P)
scenario=${1:?usage: run.sh source-lifecycle|nginx-repair|helper-upgrade|docker-compose|all}
image=captcha-plus-integration:local
containers=()

cleanup() {
  for name in "${containers[@]}"; do
    if [ "${KEEP_CONTAINER:-0}" = 1 ]; then echo "kept container $name"; else docker rm -f "$name" >/dev/null 2>&1 || true; fi
  done
}
trap cleanup EXIT

in_container() {
  local name="captcha-plus-it-$1-$$"
  : "${HOST_DIR:?set HOST_DIR to a prepared and built Electerm Web checkout}"
  [ -f "$HOST_DIR/dist/views/index.pug" ] || [ -d "$HOST_DIR/dist" ] || { echo "HOST_DIR has no dist/; prepare it with --build" >&2; exit 2; }
  docker build --quiet --tag "$image" "$here" >/dev/null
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
  docker exec --user deployer --workdir /home/deployer --env CI_ADMIN_PASSWORD --env STEPS "$name" bash "/it/$1.sh"
}

export CI_ADMIN_PASSWORD
CI_ADMIN_PASSWORD=$(head -c 24 /dev/urandom | base64 | tr -dc 'A-Za-z0-9' | head -c 24)

run_one() {
  case $1 in
    source-lifecycle|nginx-repair|helper-upgrade) in_container "$1" ;;
    docker-compose) bash "$here/docker-compose.sh" "$repo" ;;
    *) echo "unknown scenario: $1" >&2; exit 2 ;;
  esac
  echo "PASS integration $1"
}

if [ "$scenario" = all ]; then
  for name in source-lifecycle nginx-repair helper-upgrade docker-compose; do run_one "$name"; done
else
  run_one "$scenario"
fi
