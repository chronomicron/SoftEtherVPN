#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$SCRIPT_DIR/.venv/bin/python"

if [[ ! -x "$PYTHON" ]]; then
  printf 'Development environment not found at %s\n' "$PYTHON" >&2
  printf 'Create it with python3 -m venv .venv and install requirements.txt first.\n' >&2
  exit 1
fi

export PATH="$SCRIPT_DIR/.venv/bin:$PATH"
"$SCRIPT_DIR/translations/build_translations.sh"
exec "$PYTHON" "$SCRIPT_DIR/main.py" "$@"
