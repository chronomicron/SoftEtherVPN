#!/usr/bin/env bash
set -Eeuo pipefail

GUI_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
OUT_DIR="$GUI_DIR/dist"
STAGE="$OUT_DIR/softether-gui-prototype"
ARCHIVE="$OUT_DIR/softether-gui-prototype-linux-amd64.tar.gz"

rm -rf -- "$STAGE"
mkdir -p "$STAGE/app/widgets" "$STAGE/app/sentry" "$STAGE/app/assets" \
  "$STAGE/app/translations" "$STAGE/app/systemd" "$OUT_DIR"
cp "$GUI_DIR"/*.py "$GUI_DIR"/settings.ini.example "$STAGE/app/"
printf 'PySide6==6.11.2\n' > "$STAGE/app/bundle-requirements.txt"
cp "$GUI_DIR"/widgets/*.py "$STAGE/app/widgets/"
cp "$GUI_DIR"/sentry/*.py "$STAGE/app/sentry/"
cp "$GUI_DIR"/assets/softether-gui-icon.png "$STAGE/app/assets/"
cp "$GUI_DIR"/translations/*.ts "$GUI_DIR"/translations/*.qm "$STAGE/app/translations/"
cp "$GUI_DIR"/systemd/softether-sentry.service "$STAGE/app/systemd/"
cp "$GUI_DIR"/systemd/softether-sentry.service.d/10-control-group.conf "$STAGE/app/systemd/"
cp "$GUI_DIR"/bundle/install.sh "$GUI_DIR"/bundle/uninstall.sh "$GUI_DIR"/bundle/README.md "$STAGE/"
cp "$GUI_DIR/../LICENSE" "$STAGE/LICENSE"
chmod 0755 "$STAGE/install.sh" "$STAGE/uninstall.sh"
tar -C "$OUT_DIR" -czf "$ARCHIVE" softether-gui-prototype
rm -rf -- "$STAGE"
printf 'Bundle created: %s\n' "$ARCHIVE"
du -h "$ARCHIVE"
