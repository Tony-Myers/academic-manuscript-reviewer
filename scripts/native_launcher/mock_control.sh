#!/bin/bash
# Mock control script for interface testing only; see mock_control.py.
HERE="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PY="$HERE/../../.venv/bin/python"
[ -x "$PY" ] || PY=python3
exec "$PY" -B "$HERE/mock_control.py" "$@"
