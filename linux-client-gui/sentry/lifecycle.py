"""Conservative cleanup of obsolete per-user Sentry preview monitors."""

from __future__ import annotations

import json
import os
import re
import signal
import socket
import stat
import time
from pathlib import Path
from collections.abc import Callable

_SOCKET_NAME = re.compile(r"^monitor-v([0-9]+)\.sock$")
_MAX_RESPONSE_BYTES = 32768


def _probe_socket(path: Path, version: int, timeout: float = 0.5) -> dict[str, object] | None:
    request = json.dumps({"version": version, "type": "get_status"}).encode() + b"\n"
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(timeout)
        try:
            connection.connect(str(path))
        except (FileNotFoundError, ConnectionRefusedError):
            return None
        except OSError:
            return {"type": "unrecognized"}
        try:
            connection.sendall(request)
            response = bytearray()
            while len(response) <= _MAX_RESPONSE_BYTES:
                chunk = connection.recv(min(4096, _MAX_RESPONSE_BYTES + 1 - len(response)))
                if not chunk:
                    break
                response.extend(chunk)
                if b"\n" in chunk:
                    break
        except OSError:
            return {"type": "unrecognized"}
    if len(response) > _MAX_RESPONSE_BYTES or not response.endswith(b"\n"):
        return {"type": "unrecognized"}
    try:
        result = json.loads(response.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {"type": "unrecognized"}
    return result if isinstance(result, dict) else {"type": "unrecognized"}


def _matching_monitor_pids(
    script_path: Path,
    socket_path: Path,
    *,
    proc_root: Path = Path("/proc"),
    uid: int | None = None,
) -> list[int]:
    """Find only same-user Python processes running this exact monitor/socket."""
    expected_uid = os.getuid() if uid is None else uid
    try:
        expected_script = script_path.resolve()
        expected_socket = socket_path.resolve()
    except (OSError, RuntimeError):
        return []
    matches: list[int] = []
    try:
        entries = list(proc_root.iterdir())
    except OSError:
        return matches
    for entry in entries:
        if not entry.name.isdecimal():
            continue
        if _process_matches(
            int(entry.name),
            expected_script,
            expected_socket,
            proc_root=proc_root,
            uid=expected_uid,
        ):
            matches.append(int(entry.name))
    return matches


def _process_matches(
    pid: int,
    script_path: Path,
    socket_path: Path,
    *,
    proc_root: Path = Path("/proc"),
    uid: int | None = None,
) -> bool:
    expected_uid = os.getuid() if uid is None else uid
    process_path = proc_root / str(pid)
    try:
        if process_path.stat().st_uid != expected_uid:
            return False
        arguments = (process_path / "cmdline").read_bytes().rstrip(b"\0").split(b"\0")
        decoded = [argument.decode("utf-8", errors="surrogateescape") for argument in arguments]
        if len(decoded) < 2 or Path(decoded[1]).resolve() != script_path.resolve():
            return False
    except (OSError, RuntimeError):
        return False
    for index, argument in enumerate(decoded[:-1]):
        if argument == "--socket":
            try:
                return Path(decoded[index + 1]).resolve() == socket_path.resolve()
            except (OSError, RuntimeError):
                return False
    return False


def _terminate_same_user_monitor(
    pid: int,
    script_path: Path,
    socket_path: Path,
    *,
    uid: int | None = None,
) -> bool:
    """Send SIGTERM only to the exact same-user monitor and socket process."""
    expected_uid = os.getuid() if uid is None else uid
    process_path = Path("/proc") / str(pid)
    if not _process_matches(pid, script_path, socket_path, uid=expected_uid):
        return not process_path.exists()
    try:
        os.kill(pid, signal.SIGTERM)
    except OSError:
        return not process_path.exists()
    deadline = time.monotonic() + 1.5
    while time.monotonic() < deadline:
        try:
            if not process_path.exists():
                return True
            if process_path.stat().st_uid != expected_uid:
                return False
        except OSError:
            return True
        time.sleep(0.05)
    return False


def _is_unchanged_owned_socket(
    path: Path,
    original_info: os.stat_result,
    *,
    uid: int,
    path_lstat: Callable[[Path], os.stat_result],
) -> bool:
    try:
        current_info = path_lstat(path)
        return (
            stat.S_ISSOCK(current_info.st_mode)
            and current_info.st_uid == uid
            and current_info.st_ino == original_info.st_ino
        )
    except OSError:
        return False


def _unlink_unchanged_socket(
    path: Path,
    original_info: os.stat_result,
    *,
    uid: int,
    path_lstat: Callable[[Path], os.stat_result],
) -> bool:
    if not _is_unchanged_owned_socket(
        path, original_info, uid=uid, path_lstat=path_lstat
    ):
        return False
    try:
        path.unlink()
        return True
    except OSError:
        return False


def cleanup_obsolete_monitors(
    current_socket: Path,
    monitor_script: Path,
    *,
    probe: Callable[[Path, int], dict[str, object] | None] = _probe_socket,
    find_pids: Callable[..., list[int]] = _matching_monitor_pids,
    terminate: Callable[..., bool] = _terminate_same_user_monitor,
    path_lstat: Callable[[Path], os.stat_result] = Path.lstat,
    uid: int | None = None,
) -> list[tuple[str, str]]:
    """Reuse the current monitor and clean only obsolete sockets for this UID."""
    expected_uid = os.getuid() if uid is None else uid
    runtime_dir = current_socket.parent
    try:
        directory_info = runtime_dir.lstat()
    except OSError as error:
        return [("WARN", f"Could not inspect Sentry runtime directory: {error}")]
    if (
        not stat.S_ISDIR(directory_info.st_mode)
        or directory_info.st_uid != expected_uid
        or directory_info.st_mode & 0o077
    ):
        return [("WARN", "Skipped stale Sentry cleanup because the runtime directory is not private and user-owned.")]

    events: list[tuple[str, str]] = []
    try:
        sockets = sorted(runtime_dir.glob("monitor-v*.sock"))
    except OSError as error:
        return [("WARN", f"Could not list versioned Sentry sockets: {error}")]
    for path in sockets:
        if path.name == current_socket.name:
            continue
        match = _SOCKET_NAME.fullmatch(path.name)
        if match is None:
            continue
        try:
            info = path_lstat(path)
        except OSError:
            continue
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != expected_uid:
            events.append(("WARN", f"Left non-socket or differently owned Sentry path untouched: {path.name}."))
            continue

        status = probe(path, int(match.group(1)))
        if status is None:
            matching_pids = find_pids(monitor_script, path, uid=expected_uid)
            if matching_pids:
                events.append(("WARN", f"Kept unresponsive Sentry socket {path.name}; its monitor process still exists."))
                continue
            if _unlink_unchanged_socket(path, info, uid=expected_uid, path_lstat=path_lstat):
                events.append(("INFO", f"Removed stale Sentry socket {path.name}; no monitor responded."))
            else:
                events.append(("WARN", f"Left changed or differently owned Sentry socket path {path.name} untouched."))
            continue

        if status.get("type") != "status":
            events.append(("WARN", f"Left responsive but unrecognized Sentry monitor {path.name} running."))
            continue
        if status.get("gui") != "heartbeat_lost":
            events.append(("INFO", f"Kept active or not-yet-used per-user Sentry monitor {path.name}."))
            continue
        if status.get("action_in_progress") is True:
            events.append(("WARN", f"Kept stale-heartbeat Sentry monitor {path.name}; an action is still in progress."))
            continue
        if status.get("gui_process_alive") is True:
            events.append(("WARN", f"Kept stale-heartbeat Sentry monitor {path.name}; its GUI process still exists."))
            continue
        status_version = status.get("version", 0)
        if type(status_version) is int and status_version >= 14 and status.get("gui_process_alive") is not False:
            events.append(("WARN", f"Kept stale-heartbeat Sentry monitor {path.name}; its GUI process state could not be verified."))
            continue

        if not _is_unchanged_owned_socket(
            path, info, uid=expected_uid, path_lstat=path_lstat
        ):
            events.append(("WARN", f"Left changed or differently owned Sentry socket path {path.name} untouched."))
            continue

        pids = find_pids(monitor_script, path, uid=expected_uid)
        if not pids:
            events.append(("WARN", f"Left stale Sentry monitor {path.name}: its process could not be verified."))
            continue
        stopped = all(terminate(pid, monitor_script, path, uid=expected_uid) for pid in pids)
        if not stopped:
            events.append(("WARN", f"Could not stop verified stale Sentry monitor {path.name}; left its socket untouched."))
            continue
        if _unlink_unchanged_socket(path, info, uid=expected_uid, path_lstat=path_lstat):
            events.append(("INFO", f"Stopped stale per-user Sentry monitor and removed {path.name}."))
        else:
            events.append(("WARN", f"Stopped stale Sentry monitor but left changed socket path {path.name} untouched."))
    return events
