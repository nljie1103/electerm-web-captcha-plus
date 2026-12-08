#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
command -v python3 >/dev/null || { echo 'Python 3 is required.' >&2; exit 1; }
if [ "$#" -eq 0 ]; then
  exec python3 "$ROOT/scripts/quick_install.py"
fi
exec python3 "$ROOT/scripts/install.py" "$@"
