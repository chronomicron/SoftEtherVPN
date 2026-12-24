import os
import stat
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from sentry.lifecycle import _matching_monitor_pids, cleanup_obsolete_monitors


def fake_owned_socket_lstat(socket_path: Path):
    def lstat(path: Path):
        if path == socket_path:
            return SimpleNamespace(st_mode=stat.S_IFSOCK | 0o600, st_uid=os.getuid(), st_ino=456)
        return path.lstat()

    return lstat


class SentryLifecycleTests(unittest.TestCase):
    def test_process_search_returns_empty_when_paths_cannot_be_resolved(self):
        with patch("sentry.lifecycle.Path.resolve", side_effect=OSError("unavailable")):
            matches = _matching_monitor_pids(
                Path("/opt/softether/sentry/monitor.py"),
                Path("/run/user/1000/monitor-v16.sock"),
            )

        self.assertEqual(matches, [])

    def test_removes_owned_socket_when_no_monitor_responds(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()
            current = runtime / "monitor-v16.sock"

            events = cleanup_obsolete_monitors(
                current,
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: None,
                path_lstat=fake_owned_socket_lstat(obsolete),
                find_pids=Mock(return_value=[]),
            )

            self.assertFalse(obsolete.exists())
            self.assertIn(("INFO", "Removed stale Sentry socket monitor-v11.sock; no monitor responded."), events)

    def test_keeps_unresponsive_socket_if_matching_process_still_exists(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()
            find_pids = Mock(return_value=[321])

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: None,
                find_pids=find_pids,
                path_lstat=fake_owned_socket_lstat(obsolete),
            )

            find_pids.assert_called_once_with(
                Path("/opt/softether/sentry/monitor.py"), obsolete, uid=os.getuid()
            )
            self.assertTrue(obsolete.exists())
            self.assertIn(
                ("WARN", "Kept unresponsive Sentry socket monitor-v11.sock; its monitor process still exists."),
                events,
            )

    def test_keeps_active_other_version_for_same_user(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()
            terminate = Mock(return_value=True)

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: {"type": "status", "gui": "connected"},
                find_pids=Mock(return_value=[321]),
                terminate=terminate,
                path_lstat=fake_owned_socket_lstat(obsolete),
            )

            self.assertTrue(obsolete.exists())
            terminate.assert_not_called()
            self.assertIn(
                ("INFO", "Kept active or not-yet-used per-user Sentry monitor monitor-v11.sock."),
                events,
            )

    def test_terminates_only_verified_stale_monitor_then_removes_socket(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()
            find_pids = Mock(return_value=[321])
            terminate = Mock(return_value=True)

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: {"type": "status", "gui": "heartbeat_lost"},
                find_pids=find_pids,
                terminate=terminate,
                path_lstat=fake_owned_socket_lstat(obsolete),
                uid=os.getuid(),
            )

            find_pids.assert_called_once_with(
                Path("/opt/softether/sentry/monitor.py"), obsolete, uid=os.getuid()
            )
            terminate.assert_called_once_with(
                321,
                Path("/opt/softether/sentry/monitor.py"),
                obsolete,
                uid=os.getuid(),
            )
            self.assertFalse(obsolete.exists())
            self.assertIn(
                ("INFO", "Stopped stale per-user Sentry monitor and removed monitor-v11.sock."),
                events,
            )

    def test_does_not_remove_socket_when_process_cannot_be_verified(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: {"type": "status", "gui": "heartbeat_lost"},
                find_pids=Mock(return_value=[]),
                terminate=Mock(return_value=True),
                path_lstat=fake_owned_socket_lstat(obsolete),
            )

            self.assertTrue(obsolete.exists())
            self.assertIn(
                ("WARN", "Left stale Sentry monitor monitor-v11.sock: its process could not be verified."),
                events,
            )

    def test_keeps_v14_monitor_when_gui_liveness_is_unknown(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v14.sock"
            obsolete.touch()
            find_pids = Mock(return_value=[321])
            terminate = Mock(return_value=True)

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: {
                    "version": 14,
                    "type": "status",
                    "gui": "heartbeat_lost",
                    "gui_process_alive": None,
                },
                find_pids=find_pids,
                terminate=terminate,
                path_lstat=fake_owned_socket_lstat(obsolete),
            )

            self.assertTrue(obsolete.exists())
            find_pids.assert_not_called()
            terminate.assert_not_called()
            self.assertIn(
                ("WARN", "Kept stale-heartbeat Sentry monitor monitor-v14.sock; its GUI process state could not be verified."),
                events,
            )

    def test_keeps_stale_monitor_while_action_is_in_progress(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()
            find_pids = Mock(return_value=[321])
            terminate = Mock(return_value=True)

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: {
                    "version": 11,
                    "type": "status",
                    "gui": "heartbeat_lost",
                    "gui_process_alive": False,
                    "action_in_progress": True,
                },
                find_pids=find_pids,
                terminate=terminate,
                path_lstat=fake_owned_socket_lstat(obsolete),
            )

            self.assertTrue(obsolete.exists())
            find_pids.assert_not_called()
            terminate.assert_not_called()
            self.assertIn(
                (
                    "WARN",
                    "Kept stale-heartbeat Sentry monitor monitor-v11.sock; an action is still in progress.",
                ),
                events,
            )

    def test_keeps_socket_when_probe_is_ambiguous(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: {"type": "unrecognized"},
                path_lstat=fake_owned_socket_lstat(obsolete),
            )

            self.assertTrue(obsolete.exists())
            self.assertIn(
                ("WARN", "Left responsive but unrecognized Sentry monitor monitor-v11.sock running."),
                events,
            )

    def test_does_not_unlink_replaced_socket_path(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()
            lstat_calls = 0

            def replaced_lstat(path: Path):
                nonlocal lstat_calls
                if path == obsolete:
                    lstat_calls += 1
                    inode = 456 if lstat_calls == 1 else 789
                    return SimpleNamespace(
                        st_mode=stat.S_IFSOCK | 0o600,
                        st_uid=os.getuid(),
                        st_ino=inode,
                    )
                return path.lstat()

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: None,
                path_lstat=replaced_lstat,
            )

            self.assertTrue(obsolete.exists())
            self.assertIn(
                ("WARN", "Left changed or differently owned Sentry socket path monitor-v11.sock untouched."),
                events,
            )

    def test_does_not_signal_process_after_socket_is_replaced(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()
            lstat_calls = 0
            terminate = Mock(return_value=True)

            def replaced_lstat(path: Path):
                nonlocal lstat_calls
                if path == obsolete:
                    lstat_calls += 1
                    inode = 456 if lstat_calls == 1 else 789
                    return SimpleNamespace(
                        st_mode=stat.S_IFSOCK | 0o600,
                        st_uid=os.getuid(),
                        st_ino=inode,
                    )
                return path.lstat()

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                probe=lambda _path, _version: {"type": "status", "gui": "heartbeat_lost"},
                find_pids=Mock(return_value=[321]),
                terminate=terminate,
                path_lstat=replaced_lstat,
            )

            terminate.assert_not_called()
            self.assertTrue(obsolete.exists())
            self.assertIn(
                ("WARN", "Left changed or differently owned Sentry socket path monitor-v11.sock untouched."),
                events,
            )

    def test_skips_runtime_directory_owned_by_another_user(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory)
            obsolete = runtime / "monitor-v11.sock"
            obsolete.touch()

            events = cleanup_obsolete_monitors(
                runtime / "monitor-v16.sock",
                Path("/opt/softether/sentry/monitor.py"),
                path_lstat=fake_owned_socket_lstat(obsolete),
                uid=os.getuid() + 1,
            )

            self.assertTrue(obsolete.exists())
            self.assertEqual(len(events), 1)
            self.assertEqual(events[0][0], "WARN")

    def test_process_match_requires_exact_script_and_socket_arguments(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "proc"
            process = root / "4321"
            process.mkdir(parents=True)
            script = Path(directory) / "monitor.py"
            socket_path = Path(directory) / "monitor-v11.sock"
            (process / "cmdline").write_bytes(
                b"/usr/bin/python3\0"
                + str(script).encode()
                + b"\0--socket\0"
                + str(socket_path).encode()
                + b"\0"
            )

            self.assertEqual(
                _matching_monitor_pids(script, socket_path, proc_root=root, uid=os.getuid()),
                [4321],
            )
            self.assertEqual(
                _matching_monitor_pids(
                    script,
                    Path(directory) / "monitor-v16.sock",
                    proc_root=root,
                    uid=os.getuid(),
                ),
                [],
            )

    def test_process_without_explicit_socket_argument_is_not_signaled(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "proc"
            process = root / "4321"
            process.mkdir(parents=True)
            script = Path(directory) / "monitor.py"
            socket_path = Path(directory) / "monitor-v11.sock"
            (process / "cmdline").write_bytes(
                b"/usr/bin/python3\0" + str(script).encode() + b"\0"
            )

            self.assertEqual(
                _matching_monitor_pids(script, socket_path, proc_root=root, uid=os.getuid()),
                [],
            )


if __name__ == "__main__":
    unittest.main()
