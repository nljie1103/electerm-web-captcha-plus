#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd -P)"
command -v python3 >/dev/null || { echo 'Python 3 is required.' >&2; exit 1; }
# No arguments, or only menu options: the interactive menu.
case "${1:-}" in
  ''|--lang|--lang=*|--no-color|--verbose|--debug) exec python3 "$ROOT/scripts/tui.py" "$@" ;;
esac
exec python3 "$ROOT/scripts/install.py" "$@"
