#!/bin/bash
# CLI counterpart of the macOS control window; no services start implicitly.
set -eu
PROJECT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
export PYTHONDONTWRITEBYTECODE=1
exec "$PROJECT_DIR/.venv/bin/python" -B "$PROJECT_DIR/app/reviewer_lifecycle.py" "$@"
