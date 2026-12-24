#!/usr/bin/env python3
"""The `docker compose` counterpart for a container started with `docker run`
(manager/standalone.py): standalone-container.py RECORD config|up|ps|exec|restart ..."""

import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from manager import common, standalone  # noqa: E402

try:
    standalone.main(sys.argv[1:])
except subprocess.CalledProcessError as exc:
    sys.exit(exc.returncode or 1)
except (common.InstallError, OSError, ValueError, KeyError) as exc:
    print('Standalone container:', exc, file=sys.stderr)
    sys.exit(1)
