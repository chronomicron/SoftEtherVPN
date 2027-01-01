#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PYTHON="$SCRIPT_DIR/.venv/bin/python"
SYSTEM_SENTRY="/usr/lib/softether-gui/sentry"

if [[ ! -x "$PYTHON" ]]; then
  printf 'Development environment not found at %s\n' "$PYTHON" >&2
  printf 'Create it with python3 -m venv .venv and install requirements.txt first.\n' >&2
  exit 1
fi

source_protocol="$(sed -n 's/^PROTOCOL_VERSION = \([0-9][0-9]*\)$/\1/p' "$SCRIPT_DIR/sentry/protocol.py" | head -n 1)"
installed_protocol=""
unit_found=false
for unit_path in \
  /etc/systemd/system/softether-sentry.service \
  /run/systemd/system/softether-sentry.service \
  /usr/local/lib/systemd/system/softether-sentry.service \
  /usr/lib/systemd/system/softether-sentry.service \
  /lib/systemd/system/softether-sentry.service; do
  if [[ -f "$unit_path" ]]; then
    unit_found=true
    break
  fi
done
if [[ "$unit_found" == true ]]; then
  control_gid="$(getent group softether-sentry | cut -d: -f3)"
  current_groups=" $(id -G) "
  if [[ -n "$control_gid" && "$current_groups" != *" $control_gid "* ]]; then
    if [[ "${SOFTETHER_GUI_GROUP_REFRESHED:-0}" == "1" ]]; then
      printf 'This session could not enter the softether-sentry group. Sign out of Linux and back in, then run this launcher again.\n' >&2
      exit 1
    fi
    if ! command -v sg >/dev/null 2>&1; then
      printf 'The sg command is unavailable. Sign out of Linux and back in to refresh softether-sentry group membership.\n' >&2
      exit 1
    fi
    printf 'Refreshing this launcher process with the softether-sentry group.\n'
    restart_command="$(printf '%q ' "$SCRIPT_DIR/run_gui.sh" "$@")"
    exec sg softether-sentry -c "SOFTETHER_GUI_GROUP_REFRESHED=1 exec $restart_command"
  fi
fi
if [[ -f "$SYSTEM_SENTRY/protocol.py" ]]; then
  installed_protocol="$(sed -n 's/^PROTOCOL_VERSION = \([0-9][0-9]*\)$/\1/p' "$SYSTEM_SENTRY/protocol.py" | head -n 1)"
fi
needs_sentry_update=false
if [[ "$unit_found" == true ]]; then
  # Protocol compatibility alone is not enough. Sentry fixes often change a
  # module without changing the wire protocol, and an old installed module can
  # otherwise keep refusing a firewall action after the GUI source is updated.
  for source_file in "$SCRIPT_DIR"/sentry/*.py; do
    installed_file="$SYSTEM_SENTRY/${source_file##*/}"
    if [[ ! -f "$installed_file" ]] || ! cmp -s -- "$source_file" "$installed_file"; then
      needs_sentry_update=true
      break
    fi
  done
fi
needs_sentry_restart=false
if [[ "$unit_found" == true ]] && ! systemctl is-active --quiet softether-sentry.service; then
  needs_sentry_restart=true
fi
installed_service_group=""
needs_sentry_unit_fix=false
if [[ "$unit_found" == true ]]; then
  installed_service_group="$(systemctl show --property=Group --value softether-sentry.service 2>/dev/null || true)"
  installed_start_limit_burst="$(systemctl show --property=StartLimitBurst --value softether-sentry.service 2>/dev/null || true)"
  if [[ "$installed_service_group" != "softether-sentry" || "$installed_start_limit_burst" != "3" ]]; then
    needs_sentry_unit_fix=true
  fi
  control_gid="$(getent group softether-sentry | cut -d: -f3)"
  runtime_gid="$(stat -c %g /run/softether-sentry 2>/dev/null || true)"
  if [[ -n "$control_gid" && -n "$runtime_gid" && "$runtime_gid" != "$control_gid" ]]; then
    needs_sentry_unit_fix=true
  fi
fi

mapfile -t GUI_PIDS < <(python3 - "$SCRIPT_DIR/main.py" <<'PY'
import os
import sys
from pathlib import Path

target = Path(sys.argv[1]).resolve()
for proc in Path("/proc").iterdir():
    if not proc.name.isdigit():
        continue
    if int(proc.name) == os.getpid():
        continue
    try:
        if proc.stat().st_uid != os.getuid():
            continue
        args = (proc / "cmdline").read_bytes().split(b"\0")
        paths = [Path(arg.decode()).resolve() for arg in args[1:] if arg]
    except (OSError, UnicodeDecodeError, ValueError):
        continue
    if target in paths:
        print(proc.name)
PY
)

if ((${#GUI_PIDS[@]} > 0)) || [[ "$needs_sentry_update" == true ]] || [[ "$needs_sentry_unit_fix" == true ]]; then
  if ((${#GUI_PIDS[@]} > 0)); then
    printf 'A previous GUI process was found.\n'
    printf 'GUI process IDs: %s\n' "${GUI_PIDS[*]}"
    printf 'The old GUI will be stopped. Unsaved edits may be lost.\n'
  else
    printf 'No previous GUI process was found.\n'
  fi
  if [[ "$needs_sentry_update" == true ]]; then
    printf 'The installed Sentry service differs from this checkout and needs updating.\n'
    printf 'Installed Sentry files differ from this checkout. Checkout protocol: %s. Installed protocol: %s.\n' \
      "${source_protocol:-unknown}" "${installed_protocol:-missing}"
    printf 'The launcher will install the complete Sentry source and restart the service. This can interrupt an active VPN. Sentry will attempt a full orderly cleanup first and report any state it could not safely remove.\n'
  elif [[ "$needs_sentry_restart" == true ]]; then
    printf 'The installed Sentry service is inactive and will be started. This is expected after using Shutdown VPN & Sentry.\n'
  elif [[ "$needs_sentry_unit_fix" == true ]]; then
    printf 'The installed Sentry service settings need repair before startup.\n'
  else
    printf 'The installed Sentry service is ready.\n'
  fi
  if [[ "$needs_sentry_unit_fix" == true ]]; then
    printf 'Sentry service settings need repair. The systemd override will correct socket group access and stop rapid restart loops.\n'
    printf 'Installed service group: %s. Installed restart limit: %s. Required group: softether-sentry. Required restart burst: 3 per 60 seconds.\n' \
      "${installed_service_group:-unknown}" "${installed_start_limit_burst:-unknown}"
  fi
  if ((${#GUI_PIDS[@]} > 0)) && { [[ "$needs_sentry_update" == true ]] || [[ "$needs_sentry_restart" == true ]] || [[ "$needs_sentry_unit_fix" == true ]]; }; then
    prompt='Stop old GUI instance(s) and start/update Sentry if needed? [y/N] '
  elif ((${#GUI_PIDS[@]} > 0)); then
    prompt='Stop the old GUI instance and continue? [y/N] '
  else
    prompt='Start/update Sentry and continue launching the GUI? [y/N] '
  fi
  read -r -p "$prompt" answer </dev/tty || answer=""
  if [[ "$answer" != "y" && "$answer" != "Y" ]]; then
    printf 'Startup cleanup cancelled. No processes or service files were changed.\n' >&2
    exit 1
  fi
fi

if ((${#GUI_PIDS[@]} > 0)); then
  python3 - "$SCRIPT_DIR/main.py" "${GUI_PIDS[@]}" <<'PY'
import os
import signal
import sys
import time
from pathlib import Path

target = Path(sys.argv[1]).resolve()
pids = [int(value) for value in sys.argv[2:]]

def is_target(pid: int) -> bool:
    if pid == os.getpid():
        return False
    try:
        proc = Path(f"/proc/{pid}")
        if proc.stat().st_uid != os.getuid():
            return False
        args = (proc / "cmdline").read_bytes().split(b"\0")
        return target in [Path(arg.decode()).resolve() for arg in args[1:] if arg]
    except (OSError, UnicodeDecodeError, ValueError):
        return False

for pid in pids:
    if is_target(pid):
        os.kill(pid, signal.SIGTERM)

deadline = time.monotonic() + 1.5
while time.monotonic() < deadline and any(is_target(pid) for pid in pids):
    time.sleep(0.05)

for pid in pids:
    if is_target(pid):
        os.kill(pid, signal.SIGKILL)
PY
fi

if [[ "$needs_sentry_update" == true ]]; then
  sudo -v
  sudo install -d -o root -g root -m 0755 "$SYSTEM_SENTRY"
  sudo install -o root -g root -m 0644 "$SCRIPT_DIR"/sentry/*.py "$SYSTEM_SENTRY/"
fi

if [[ "$needs_sentry_unit_fix" == true ]]; then
  sudo install -d -o root -g root -m 0755 /etc/systemd/system/softether-sentry.service.d
  sudo install -o root -g root -m 0644 \
    "$SCRIPT_DIR/systemd/softether-sentry.service.d/10-control-group.conf" \
    /etc/systemd/system/softether-sentry.service.d/10-control-group.conf
  sudo systemctl daemon-reload
fi

if [[ "$needs_sentry_update" == true || "$needs_sentry_restart" == true || "$needs_sentry_unit_fix" == true ]]; then
  if [[ "$needs_sentry_restart" == true && "$needs_sentry_update" != true && "$needs_sentry_unit_fix" != true ]]; then
    printf 'Starting the managed Sentry service as part of GUI startup.\n'
  fi
  sudo systemctl reset-failed softether-sentry.service
  sudo systemctl restart softether-sentry.service
  if [[ "$needs_sentry_update" == true ]]; then
    installed_protocol="$(sed -n 's/^PROTOCOL_VERSION = \([0-9][0-9]*\)$/\1/p' "$SYSTEM_SENTRY/protocol.py" | head -n 1)"
    if [[ "$installed_protocol" != "$source_protocol" ]]; then
      printf 'Sentry update verification failed. Expected protocol %s, found %s.\n' \
        "$source_protocol" "${installed_protocol:-unknown}" >&2
      exit 1
    fi
  fi
  if ! sudo systemctl is-active --quiet softether-sentry.service; then
    printf 'The updated Sentry service did not become active. Check: sudo systemctl status softether-sentry.service\n' >&2
    exit 1
  fi
  if [[ "$needs_sentry_unit_fix" == true ]] && \
    [[ "$(systemctl show --property=Group --value softether-sentry.service)" != "softether-sentry" ]]; then
    printf 'Sentry service access repair failed. The systemd group override was not applied.\n' >&2
    exit 1
  fi
  if [[ "$needs_sentry_unit_fix" == true ]] && \
    [[ "$(systemctl show --property=StartLimitBurst --value softether-sentry.service)" != "3" ]]; then
    printf 'Sentry service restart-limit repair failed. The systemd override was not applied.\n' >&2
    exit 1
  fi
fi

if [[ "$unit_found" == true ]]; then
  "$PYTHON" - "$SYSTEM_SENTRY" <<'PY'
import os
import stat
import subprocess
import sys
import time
from pathlib import Path

from sentry.client import exchange
from sentry.protocol import SYSTEM_SOCKET_PATH

status = None
last_error = None
for _attempt in range(20):
    try:
        status = exchange(SYSTEM_SOCKET_PATH, "get_status", timeout=0.25)
        break
    except Exception as error:
        last_error = error
        time.sleep(0.25)

if status is None:
    error = last_error or RuntimeError("Sentry did not return a status response.")
    print(f"Managed Sentry API check failed: {type(error).__name__}: {error}", file=sys.stderr)
    print(
        f"GUI process credentials: uid={os.geteuid()} gid={os.getegid()} groups={os.getgroups()}",
        file=sys.stderr,
    )
    print("Recent managed Sentry service diagnostics:", file=sys.stderr, flush=True)
    for command in (
        ["sudo", "systemctl", "status", "softether-sentry.service", "--no-pager", "-l"],
        ["sudo", "journalctl", "-u", "softether-sentry.service", "-b", "-n", "40", "--no-pager"],
    ):
        subprocess.run(command, check=False)
    for path in (SYSTEM_SOCKET_PATH.parent, SYSTEM_SOCKET_PATH):
        try:
            info = path.stat()
        except OSError as stat_error:
            print(f"Cannot inspect {path}: {stat_error}", file=sys.stderr)
            continue
        kind = "socket" if stat.S_ISSOCK(info.st_mode) else "directory" if stat.S_ISDIR(info.st_mode) else "other"
        print(
            f"{kind} {path}: mode={stat.S_IMODE(info.st_mode):04o} uid={info.st_uid} gid={info.st_gid} writable={os.access(path, os.W_OK)}",
            file=sys.stderr,
        )
    raise SystemExit(1)

print(
    "Managed Sentry API is responding with the checkout protocol. "
    f"Client={status.get('softether_client', 'unknown')} "
    f"firewall={status.get('firewall_status', 'unknown')}"
)
PY
fi

export PATH="$SCRIPT_DIR/.venv/bin:$PATH"
"$SCRIPT_DIR/translations/build_translations.sh"
exec "$PYTHON" "$SCRIPT_DIR/main.py" "$@"
