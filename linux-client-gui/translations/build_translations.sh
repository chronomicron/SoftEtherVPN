#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
GUI_DIR="$(dirname -- "$SCRIPT_DIR")"
LUPDATE="${LUPDATE:-pyside6-lupdate}"
LRELEASE="${LRELEASE:-pyside6-lrelease}"

if ! command -v "$LUPDATE" >/dev/null 2>&1 || ! command -v "$LRELEASE" >/dev/null 2>&1; then
  printf 'Qt Linguist tools are required. Install the project PySide6 runtime first.\n' >&2
  exit 1
fi

cd "$GUI_DIR"
"$LUPDATE" -extensions py -no-obsolete -locations relative \
  -tr-function-alias tr+=_tr \
  main.py i18n.py formatters.py widgets/*.py \
  -ts translations/softether_gui_fr_FR.ts translations/softether_gui_ja_JP.ts

for catalog in translations/softether_gui_fr_FR.ts translations/softether_gui_ja_JP.ts; do
  "$LRELEASE" "$catalog" -qm "${catalog%.ts}.qm"
done
