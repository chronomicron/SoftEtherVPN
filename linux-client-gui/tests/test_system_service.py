from __future__ import annotations

import grp
import io
import pwd
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

import sentry.system_service as system_service
from sentry.firewall_manager import FirewallManagerError
from sentry.system_service import (
    _recover_firewall_table,
    _require_recovered_network_session,
    user_in_control_group,
)
from sentry.system_service import _make_network_configurator


class RootOwnedTestSocketPath:
    """Present the ownership systemd supplies while using a temporary test file."""

    def __init__(self, path: Path, group_id: int):
        self.path = path
        self.group_id = group_id

    def __fspath__(self):
        return str(self.path)

    def touch(self):
        self.path.touch()

    def exists(self):
        return self.path.exists()

    def is_symlink(self):
        return self.path.is_symlink()

    def lstat(self):
        info = self.path.lstat()
        return SimpleNamespace(
            st_dev=info.st_dev,
            st_ino=info.st_ino,
            st_uid=0,
            st_gid=self.group_id,
        )

    def unlink(self, *, missing_ok=False):
        self.path.unlink(missing_ok=missing_ok)


class SystemServiceAuthorizationTests(unittest.TestCase):
    def test_firewall_startup_recovery_checks_existing_journal(self):
        record = SimpleNamespace(state="applying")
        manager = SimpleNamespace(
            journal=SimpleNamespace(load=Mock(return_value=record)),
            recover=Mock(return_value=SimpleNamespace(state="active")),
        )

        _recover_firewall_table(manager)

        manager.recover.assert_called_once_with()

    def test_firewall_startup_recovery_does_not_touch_absent_journal(self):
        manager = SimpleNamespace(
            journal=SimpleNamespace(load=Mock(return_value=None)),
            recover=Mock(),
        )

        _recover_firewall_table(manager)

        manager.recover.assert_not_called()

    def test_firewall_startup_recovery_leaves_unverified_state_for_release(self):
        manager = SimpleNamespace(
            journal=SimpleNamespace(load=Mock(return_value=SimpleNamespace(state="applying"))),
            recover=Mock(side_effect=FirewallManagerError("rules_mismatch", "changed rules")),
        )

        stderr = io.StringIO()
        with patch("sentry.system_service.sys.stderr", stderr):
            _recover_firewall_table(manager)

        manager.recover.assert_called_once_with()
        self.assertIn("Firewall startup recovery needs attention: changed rules", stderr.getvalue())

    def test_managed_service_requires_successful_address_recovery(self):
        server = SimpleNamespace(
            state=SimpleNamespace(
                network_session=SimpleNamespace(
                    status=SimpleNamespace(phase="idle", detail="")
                )
            )
        )
        _require_recovered_network_session(server)

        server.state.network_session.status = SimpleNamespace(
            phase="recovery_failed", detail="address remains on vpn0"
        )
        with self.assertRaisesRegex(RuntimeError, "address remains on vpn0"):
            _require_recovered_network_session(server)
        server.state.network_session.status = SimpleNamespace(
            phase="guarded", detail="route guard retained"
        )
        _require_recovered_network_session(server)

    def test_managed_service_requires_session_owner(self):
        server = SimpleNamespace(state=SimpleNamespace(network_session=None))
        with self.assertRaisesRegex(RuntimeError, "did not create its DHCP session owner"):
            _require_recovered_network_session(server)

    def test_root_is_authorized_without_group_lookup(self):
        with patch("sentry.system_service.grp.getgrnam") as get_group:
            self.assertTrue(user_in_control_group(0))
        get_group.assert_not_called()

    def test_member_of_control_group_is_authorized(self):
        group = grp.struct_group(("softether-sentry", "x", 2401, []))
        user = pwd.struct_passwd(("desktop-user", "x", 1000, 1000, "", "/home/desktop-user", "/bin/sh"))
        with (
            patch("sentry.system_service.grp.getgrnam", return_value=group),
            patch("sentry.system_service.pwd.getpwuid", return_value=user),
            patch("sentry.system_service.os.getgrouplist", return_value=[1000, 2401]),
        ):
            self.assertTrue(user_in_control_group(1000))

    def test_non_member_is_not_authorized(self):
        group = grp.struct_group(("softether-sentry", "x", 2401, []))
        user = pwd.struct_passwd(("other-user", "x", 1001, 1001, "", "/home/other-user", "/bin/sh"))
        with (
            patch("sentry.system_service.grp.getgrnam", return_value=group),
            patch("sentry.system_service.pwd.getpwuid", return_value=user),
            patch("sentry.system_service.os.getgrouplist", return_value=[1001]),
        ):
            self.assertFalse(user_in_control_group(1001))

    def test_route_and_dns_owner_is_enabled_by_default(self):
        with patch.object(system_service, "SystemNetworkConfigurator") as configurator:
            result = _make_network_configurator({})
        self.assertIs(result, configurator.return_value)
        configurator.assert_called_once()

    def test_route_and_dns_can_be_disabled_for_lab_runs(self):
        for value in ("1", "true", "yes", "on"):
            with self.subTest(value=value):
                with patch.object(system_service, "SystemNetworkConfigurator") as configurator:
                    result = _make_network_configurator(
                        {system_service.DISABLE_ROUTE_DNS_ENV: value}
                    )
                self.assertIsNone(result)
                configurator.assert_not_called()

    def test_route_and_dns_disable_flag_rejects_ambiguous_values(self):
        with self.assertRaisesRegex(ValueError, "must be a boolean"):
            _make_network_configurator(
                {system_service.DISABLE_ROUTE_DNS_ENV: "sometimes"}
            )


def test_managed_service_reports_recovery_failure_and_removes_its_socket(
    tmp_path: Path, monkeypatch, capsys
):
    socket_path = tmp_path / "control.sock"

    class RecoveryFailedServer:
        def __init__(self, path, **_kwargs):
            path.touch()
            self.state = SimpleNamespace(
                network_session=SimpleNamespace(
                    status=SimpleNamespace(phase="recovery_failed", detail="stale address remains")
                )
            )

        def server_close(self):
            pass

    monkeypatch.setattr(system_service.os, "geteuid", lambda: 0)
    monkeypatch.setattr(
        system_service.os,
        "chown",
        lambda *_args: (_ for _ in ()).throw(AssertionError("Sentry must not call chown")),
    )
    monkeypatch.setattr(system_service, "_prepare_runtime", system_service.os.getgid)
    monkeypatch.setattr(
        system_service, "SOCKET_PATH", RootOwnedTestSocketPath(socket_path, system_service.os.getgid())
    )
    monkeypatch.setattr(system_service, "FIREWALL_JOURNAL_PATH", tmp_path / "firewall.json")
    monkeypatch.setattr(system_service, "SentryServer", RecoveryFailedServer)

    assert system_service.main() == 1
    assert "DHCP startup recovery did not complete: stale address remains" in capsys.readouterr().err
    assert not socket_path.exists()


def test_managed_service_cleans_up_all_owned_state_on_orderly_shutdown(
    tmp_path: Path, monkeypatch, capsys
):
    socket_path = tmp_path / "control.sock"
    events = []

    class StoppableSession:
        status = SimpleNamespace(phase="idle", detail="")

        def reset_managed_state(self):
            events.append("reset-managed-state")
            return {"ok": True, "message": "reset complete"}

    class StoppingServer:
        def __init__(self, path, **_kwargs):
            path.touch()
            session = StoppableSession()
            self.state = SimpleNamespace(
                network_session=session,
                _action_lock=threading.Lock(),
                reset_managed_state=session.reset_managed_state,
            )

        def serve_forever(self, poll_interval):
            assert poll_interval == 0.5
            events.append("serve")

        def server_close(self):
            events.append("close-server")

    monkeypatch.setattr(system_service.os, "geteuid", lambda: 0)
    monkeypatch.setattr(system_service, "_prepare_runtime", system_service.os.getgid)
    monkeypatch.setattr(
        system_service, "SOCKET_PATH", RootOwnedTestSocketPath(socket_path, system_service.os.getgid())
    )
    monkeypatch.setattr(system_service, "FIREWALL_JOURNAL_PATH", tmp_path / "firewall.json")
    monkeypatch.setattr(system_service, "SentryServer", StoppingServer)

    assert system_service.main() == 0
    assert events == ["serve", "reset-managed-state", "close-server"]
    assert not socket_path.exists()
    assert capsys.readouterr().err == ""


def test_managed_service_logs_reset_failure_without_leaving_socket(
    tmp_path: Path, monkeypatch, capsys
):
    socket_path = tmp_path / "control.sock"

    class FailedStopSession:
        status = SimpleNamespace(phase="idle", detail="")

        def reset_managed_state(self):
            return {"ok": False, "details": "address cleanup failed"}

    class StoppingServer:
        def __init__(self, path, **_kwargs):
            path.touch()
            session = FailedStopSession()
            self.state = SimpleNamespace(
                network_session=session,
                _action_lock=threading.Lock(),
                reset_managed_state=session.reset_managed_state,
            )

        def serve_forever(self, poll_interval):
            pass

        def server_close(self):
            pass

    monkeypatch.setattr(system_service.os, "geteuid", lambda: 0)
    monkeypatch.setattr(system_service, "_prepare_runtime", system_service.os.getgid)
    monkeypatch.setattr(
        system_service, "SOCKET_PATH", RootOwnedTestSocketPath(socket_path, system_service.os.getgid())
    )
    monkeypatch.setattr(system_service, "FIREWALL_JOURNAL_PATH", tmp_path / "firewall.json")
    monkeypatch.setattr(system_service, "SentryServer", StoppingServer)

    assert system_service.main() == 0
    assert "Could not clean up managed Sentry state during shutdown: address cleanup failed" in capsys.readouterr().err
    assert not socket_path.exists()


if __name__ == "__main__":
    unittest.main()
