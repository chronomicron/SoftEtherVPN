"""Small, versioned local protocol used by the Sentry development preview."""

from __future__ import annotations

import os
import tempfile
from pathlib import Path

PROTOCOL_VERSION = 16
SOCKET_NAME = "monitor-v16.sock"
SYSTEM_SOCKET_PATH = Path("/run/softether-sentry/control.sock")
SYSTEM_SERVICE_UNIT = "softether-sentry.service"


def runtime_directory() -> Path:
    uid = os.getuid()
    xdg_runtime = os.environ.get("XDG_RUNTIME_DIR")
    if xdg_runtime:
        candidate = Path(xdg_runtime)
        try:
            info = candidate.stat()
            if candidate.is_dir() and info.st_uid == uid and os.access(candidate, os.W_OK):
                runtime = candidate / "softether-sentry"
                runtime.mkdir(mode=0o700, exist_ok=True)
                os.chmod(runtime, 0o700)
                return runtime
        except OSError:
            pass

    runtime = Path(tempfile.gettempdir()) / f"softether-sentry-{uid}"
    runtime.mkdir(mode=0o700, exist_ok=True)
    info = runtime.stat()
    if info.st_uid != uid:
        raise PermissionError(f"Sentry runtime directory is not owned by uid {uid}: {runtime}")
    os.chmod(runtime, 0o700)
    return runtime


def socket_path() -> Path:
    return runtime_directory() / SOCKET_NAME


def system_service_installed() -> bool:
    """Check standard systemd unit locations to avoid preview fallback."""
    return any(
        (Path(directory) / SYSTEM_SERVICE_UNIT).is_file()
        for directory in (
            "/etc/systemd/system",
            "/run/systemd/system",
            "/usr/local/lib/systemd/system",
            "/usr/lib/systemd/system",
            "/lib/systemd/system",
        )
    )
