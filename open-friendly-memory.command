#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

if command -v uv >/dev/null 2>&1; then
  exec uv run friendly-memory --open --auto-stop
elif [ -x ".venv/bin/friendly-memory" ]; then
  exec .venv/bin/friendly-memory --open --auto-stop
else
  exec python3 -m friendly_memory --open --auto-stop
fi
