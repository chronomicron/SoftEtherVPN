import hashlib
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch

import pytest

from sentry.monitor import MonitorState
from sentry.network_session import DhcpSessionStatus


FIXTURES = Path(__file__).parent / "fixtures" / "vpncmd"
SERVER_IP = "192.0.2.10"
CERTIFICATE_PEM = "-----BEGIN CERTIFICATE-----\nZm9v\n-----END CERTIFICATE-----\n"
CERTIFICATE_DER = b"fixture certificate"
FINGERPRINT = hashlib.sha256(CERTIFICATE_DER).hexdigest()


def test_monitor_starts_as_standalone_script():
    monitor_script = Path(__file__).parents[1] / "sentry" / "monitor.py"
    result = subprocess.run(
        [sys.executable, str(monitor_script), "--help"],
        cwd=monitor_script.parents[1],
        capture_output=True,
        text=True,
        check=False,
        timeout=5,
    )

    assert result.returncode == 0, result.stderr
    assert "Sentry local development preview" in result.stdout


def fixture(name: str) -> str:
    return (FIXTURES / name).read_text(encoding="utf-8")


def connected_state() -> MonitorState:
    state = MonitorState()
    status_responses = iter(
        [
            {"ok": True, "message": fixture("account_status_connected.txt")},
            {"ok": True, "message": fixture("account_status_connected.txt")},
        ]
    )

    def run_vpncmd(arguments, **_kwargs):
        if arguments[0] == "NicList":
            return {
                "ok": True,
                "message": "Virtual Network Adapter Name | VPNGate\n",
            }
        if arguments[0] == "AccountList":
            return {
                "ok": True,
                "message": "VPN Connection Setting Name | SoftEtherGUI\n",
            }
        if arguments[0] == "AccountStatusGet":
            return next(status_responses)
        if arguments[0] == "AccountDisconnect":
            return {"ok": True, "message": "Disconnected."}
        raise AssertionError(f"Unexpected vpncmd command: {arguments[0]}")

    state._run_vpncmd = Mock(side_effect=run_vpncmd)  # type: ignore[method-assign]
    state._run_vpncmd_batch = Mock(  # type: ignore[method-assign]
        return_value={
            "ok": True,
            "message": "The command completed successfully.",
        }
    )
    return state


def patch_certificate_probe():
    return (
        patch.object(MonitorState, "_read_server_certificate", return_value=CERTIFICATE_PEM),
        patch("sentry.monitor.ssl.PEM_cert_to_DER_cert", return_value=CERTIFICATE_DER),
    )


class FakeNetworkSession:
    def __init__(self, status=None):
        self.status = status or DhcpSessionStatus("idle")
        self.calls = []

    def recover(self):
        self.calls.append(("recover",))
        return self.status

    def start(self, interface, relay_ip):
        self.calls.append(("start", interface, relay_ip))
        self.status = DhcpSessionStatus(
            "active", interface, relay_ip, "10.211.2.4/16", 3600, "lease acquired"
        )
        return self.status

    def report_start_failure(self, detail):
        self.calls.append(("failure", detail))
        self.status = DhcpSessionStatus("failed", detail=detail)
        return self.status

    def poll(self):
        self.calls.append(("poll",))
        return self.status

    def stop(self):
        self.calls.append(("stop",))
        self.status = DhcpSessionStatus("idle", detail="lease released")
        return self.status

    def vpn_lost(self):
        self.calls.append(("vpn_lost",))
        self.status = DhcpSessionStatus(
            "vpn_lost", detail="SoftEther VPN session was lost; address removed."
        )
        return self.status

    def seconds_until_action(self):
        return 10.0


@pytest.mark.parametrize(
    ("server_ip", "fingerprint", "port", "expected_code"),
    [
        ("not-an-ip", None, 443, "invalid_server"),
        (SERVER_IP, "not-a-fingerprint", 443, "invalid_fingerprint"),
        (SERVER_IP, None, 65536, "invalid_port"),
        (SERVER_IP, None, True, "invalid_port"),
    ],
)
def test_connect_rejects_invalid_arguments_without_running_vpncmd(
    server_ip, fingerprint, port, expected_code
):
    state = connected_state()

    result = state.connect_vpngate(server_ip, fingerprint, port)

    assert result["code"] == expected_code
    state._run_vpncmd.assert_not_called()  # type: ignore[attr-defined]


def test_connect_requires_explicit_approval_for_first_certificate_use():
    state = connected_state()
    get_certificate, decode_certificate = patch_certificate_probe()

    with get_certificate, decode_certificate:
        result = state.connect_vpngate(SERVER_IP, port=443)

    assert result["code"] == "server_certificate_confirmation_required"
    assert result["certificate_sha256"] == FINGERPRINT
    assert state._run_vpncmd.call_count == 1  # type: ignore[attr-defined]
    state._run_vpncmd_batch.assert_not_called()  # type: ignore[attr-defined]


def test_connect_builds_anonymous_pinned_profile_and_waits_for_session():
    state = connected_state()
    get_certificate, decode_certificate = patch_certificate_probe()

    with get_certificate, decode_certificate, patch(
        "sentry.monitor.interface_mac", return_value=bytes.fromhex("5e1064e05757")
    ):
        result = state.connect_vpngate(SERVER_IP, FINGERPRINT, 443)

    assert result["ok"] is True
    assert result["server_ip"] == SERVER_IP
    assert result["port"] == 443
    state._run_vpncmd_batch.assert_called_once()  # type: ignore[attr-defined]
    commands = state._run_vpncmd_batch.call_args.args[0]  # type: ignore[attr-defined]
    assert ["AccountDisconnect", "SoftEtherGUI"] in commands
    assert ["AccountSet", "SoftEtherGUI", f"/SERVER:{SERVER_IP}:443", "/HUB:VPNGATE"] in commands
    assert ["AccountNicSet", "SoftEtherGUI", "/NICNAME:VPNGate"] in commands
    assert ["AccountAnonymousSet", "SoftEtherGUI"] in commands
    retry_command = ["AccountRetrySet", "SoftEtherGUI", "/NUM:0", "/INTERVAL:15"]
    startup_command = ["AccountStartupRemove", "SoftEtherGUI"]
    connect_command = ["AccountConnect", "SoftEtherGUI"]
    assert retry_command in commands
    assert startup_command in commands
    assert commands.index(retry_command) < commands.index(connect_command)
    assert commands.index(startup_command) < commands.index(connect_command)
    assert ["AccountEncryptEnable", "SoftEtherGUI"] in commands
    assert ["AccountServerCertEnable", "SoftEtherGUI"] in commands
    assert connect_command in commands


def test_connect_starts_dhcp_after_softether_session_establishes():
    state = connected_state()
    network = FakeNetworkSession()
    state.network_session = network
    get_certificate, decode_certificate = patch_certificate_probe()

    with get_certificate, decode_certificate, patch(
        "sentry.monitor.interface_mac", return_value=bytes.fromhex("5e1064e05757")
    ):
        result = state.connect_vpngate(SERVER_IP, FINGERPRINT, 443)

    assert result["ok"] is True
    assert result["dhcp_status"] == "active"
    assert result["dhcp_address"] == "10.211.2.4/16"
    assert network.calls == [("start", "vpn_vpngate", SERVER_IP)]


def test_linux_interface_uses_softether_linux_tap_name_and_verifies_link():
    state = connected_state()

    with patch("sentry.monitor.interface_mac", return_value=bytes.fromhex("5e1064e05757")) as verify:
        interface = state._vpngate_linux_interface()

    assert interface == "vpn_vpngate"
    state._run_vpncmd.assert_called_once_with(  # type: ignore[attr-defined]
        ["NicList"], privileged=False, timeout=3.0
    )
    verify.assert_called_once_with("vpn_vpngate")


def test_reconnect_releases_previous_adapter_lease_before_changing_server():
    state = connected_state()
    network = FakeNetworkSession(
        DhcpSessionStatus("active", "vpn_vpngate", "192.0.2.11", "10.211.2.4/16", 3600)
    )
    state.network_session = network
    get_certificate, decode_certificate = patch_certificate_probe()

    with get_certificate, decode_certificate, patch(
        "sentry.monitor.interface_mac", return_value=bytes.fromhex("5e1064e05757")
    ):
        result = state.connect_vpngate(SERVER_IP, FINGERPRINT, 443)

    assert result["ok"] is True
    assert network.calls == [
        ("stop",),
        ("start", "vpn_vpngate", SERVER_IP),
    ]


def test_connect_reports_adapter_correlation_failure_without_starting_dhcp():
    state = connected_state()
    network = FakeNetworkSession()
    state.network_session = network
    get_certificate, decode_certificate = patch_certificate_probe()

    with get_certificate, decode_certificate, patch(
        "sentry.monitor.interface_mac", side_effect=OSError("no matching Linux link")
    ):
        result = state.connect_vpngate(SERVER_IP, FINGERPRINT, 443)

    assert result["ok"] is False
    assert result["code"] == "network_setup_failed"
    assert result["dhcp_status"] == "failed"
    assert "no matching Linux link" in result["dhcp_detail"]
    assert network.calls == [("failure", "no matching Linux link")]


def test_connect_fails_closed_when_previous_address_recovery_failed():
    state = connected_state()
    state.network_session = FakeNetworkSession(
        DhcpSessionStatus("recovery_failed", detail="journal cleanup failed")
    )

    result = state.connect_vpngate(SERVER_IP, FINGERPRINT, 443)

    assert result["code"] == "dhcp_recovery_failed"
    state._run_vpncmd.assert_not_called()  # type: ignore[attr-defined]


def test_managed_reconnect_requires_explicit_disconnect_to_keep_route_guard():
    state = connected_state()
    network = FakeNetworkSession(
        DhcpSessionStatus("active", "vpn_vpngate", SERVER_IP, "10.211.2.4/16", 3600)
    )
    network.network_configurator = object()
    state.network_session = network

    result = state.connect_vpngate(SERVER_IP, FINGERPRINT, 443)

    assert result["ok"] is False
    assert result["code"] == "disconnect_required"
    state._run_vpncmd_batch.assert_not_called()  # type: ignore[attr-defined]


def test_connect_reports_failed_profile_batch():
    state = connected_state()
    state._run_vpncmd_batch.return_value = {  # type: ignore[attr-defined]
        "ok": False,
        "message": "vpncmd command failed",
    }
    get_certificate, decode_certificate = patch_certificate_probe()

    with get_certificate, decode_certificate:
        result = state.connect_vpngate(SERVER_IP, FINGERPRINT, 443)

    assert result["code"] == "profile_failed"
    assert "failed" in result["details"]


def test_disconnect_uses_unprivileged_vpncmd_and_reports_result():
    state = MonitorState()
    state._run_vpncmd = Mock(return_value={"ok": True, "message": "Disconnected."})  # type: ignore[method-assign]

    result = state.disconnect_vpngate()

    assert result["ok"] is True
    state._run_vpncmd.assert_called_once_with(  # type: ignore[attr-defined]
        ["AccountDisconnect", "SoftEtherGUI"], privileged=False
    )


def test_disconnect_stops_dhcp_before_disconnecting_softether():
    state = MonitorState()
    network = FakeNetworkSession(
        DhcpSessionStatus("active", "vpn_vpngate", SERVER_IP, "10.211.2.4/16", 3600)
    )
    state.network_session = network
    state._run_vpncmd = Mock(  # type: ignore[method-assign]
        return_value={"ok": True, "message": "The command completed successfully."}
    )

    result = state.disconnect_vpngate()

    assert result["ok"] is True
    assert result["dhcp_status"] == "idle"
    assert network.calls == [("stop",)]
    state._run_vpncmd.assert_called_once_with(  # type: ignore[attr-defined]
        ["AccountDisconnect", "SoftEtherGUI"], privileged=False
    )


def test_status_exposes_managed_dhcp_lease_separately_from_vpn_session():
    network = FakeNetworkSession(
        DhcpSessionStatus("active", "vpn_vpngate", SERVER_IP, "10.211.2.4/16", 3600)
    )
    state = MonitorState(network)

    status = state.receive("get_status")

    assert status["dhcp_status"] == "active"
    assert status["dhcp_interface"] == "vpn_vpngate"
    assert status["dhcp_address"] == "10.211.2.4/16"
    assert status["dhcp_lifetime_seconds"] == 3600


def test_status_reports_firewall_unknown_and_possible_direct_egress_when_unmanaged():
    state = MonitorState()

    status = state.receive("get_status")

    assert status["firewall_status"] == "not_managed"
    assert "may leave outside the VPN" in status["firewall_detail"]
    assert "not assessed" in status["firewall_detail"]


def test_status_uses_read_only_firewall_manager_observation():
    class FirewallStatusStub:
        def inspect_status(self):
            return SimpleNamespace(
                state="unknown", detail="ownership mismatch", release_available=True
            )

    state = MonitorState(firewall_manager=FirewallStatusStub())  # type: ignore[arg-type]

    status = state.receive("get_status")

    assert status["firewall_status"] == "unknown"
    assert status["firewall_detail"] == "ownership mismatch"
    assert status["firewall_release_available"] is True


def test_status_reports_connected_server_ip_for_favorite_marker():
    state = MonitorState()
    state._run_vpncmd = Mock(  # type: ignore[method-assign]
        side_effect=[
            {"ok": True, "message": "Virtual Network Adapter Name | VPNGate\n"},
            {"ok": True, "message": "VPN Connection Setting Name | SoftEtherGUI\n"},
            {
                "ok": True,
                "message": (
                    "Session Status | Connection Completed (Session Established)\n"
                    "Server Name | 219.100.37.104\n"
                ),
            },
        ]
    )
    state._vpn_network_summary = Mock(return_value="")  # type: ignore[method-assign]

    status = state._get_softether_status()

    assert status["vpn_connection"] == "connected"
    assert status["vpn_server_ip"] == "219.100.37.104"


def test_status_reports_fixed_vm_lab_profile_separately_from_vpngate():
    state = MonitorState()
    state._run_vpncmd = Mock(  # type: ignore[method-assign]
        side_effect=[
            {"ok": True, "message": "Virtual Network Adapter Name | lab6\n"},
            {
                "ok": True,
                "message": (
                    "VPN Connection Setting Name | SoftEtherGUI\n"
                    "VPN Connection Setting Name | lab-ipv6\n"
                ),
            },
            {"ok": False, "message": "The specified account is not connected."},
            {
                "ok": True,
                "message": "Session Status | Connection Completed (Session Established)\n",
            },
        ]
    )

    status = state._get_softether_status()

    assert status["vpn_connection"] == "disconnected"
    assert status["lab_vpn_connection"] == "connected"
    assert "Routes and DNS are unchanged" in status["lab_vpn_detail"]


@pytest.mark.parametrize(
    "softether_status",
    [
        {"softether_client": "running", "vpn_connection": "disconnected"},
        {"softether_client": "stopped", "vpn_connection": "unavailable"},
    ],
)
def test_reconcile_removes_managed_address_when_softether_tunnel_is_lost(softether_status):
    network = FakeNetworkSession(
        DhcpSessionStatus("active", "vpn_vpngate", SERVER_IP, "10.211.2.4/16", 3600)
    )
    state = MonitorState(network)
    network.calls.clear()
    state._get_softether_status = Mock(return_value=softether_status)  # type: ignore[method-assign]

    result = state.reconcile_network_with_softether()

    assert result is not None and result.phase == "vpn_lost"
    assert network.calls == [("vpn_lost",)]


def test_reconcile_keeps_address_when_softether_status_is_unknown():
    network = FakeNetworkSession(
        DhcpSessionStatus("active", "vpn_vpngate", SERVER_IP, "10.211.2.4/16", 3600)
    )
    state = MonitorState(network)
    network.calls.clear()
    state._get_softether_status = Mock(  # type: ignore[method-assign]
        return_value={"softether_client": "unknown", "vpn_connection": "unknown"}
    )

    assert state.reconcile_network_with_softether() is None
    assert network.calls == []


def test_disconnect_reports_vpncmd_failure():
    state = MonitorState()
    state._run_vpncmd = Mock(  # type: ignore[method-assign]
        return_value={"ok": False, "message": "SoftEther management error."}
    )

    result = state.disconnect_vpngate()

    assert result["code"] == "disconnect_failed"
    assert result["details"] == "SoftEther management error."


def test_disconnect_is_successful_when_profile_is_already_disconnected():
    state = MonitorState()
    state._run_vpncmd = Mock(  # type: ignore[method-assign]
        return_value={
            "ok": False,
            "message": (
                "Error occurred. (Error code: 37)\n"
                "The specified VPN Connection Setting is not connected."
            ),
        }
    )

    result = state.disconnect_vpngate()

    assert result["ok"] is True
    assert result["message"] == "VPN Gate account was already disconnected."


def test_lab_debug_connect_uses_only_the_preconfigured_fixed_account():
    state = MonitorState()
    network = FakeNetworkSession()
    state.network_session = network
    account_get = (
        "Destination VPN Server Host Name |192.168.77.1\n"
        "Destination VPN Server Port Number |443\n"
        "Destination VPN Server Virtual Hub Name |IPV6LAB\n"
        "Device Name Used for Connection |lab6\n"
    )
    disconnected = {
        "ok": False,
        "message": "The specified VPN Connection Setting is not connected.",
    }
    connected = {
        "ok": True,
        "message": "Session Status | Connection Completed (Session Established)\n",
    }
    calls = []

    def run_vpncmd(arguments, **_kwargs):
        calls.append(arguments)
        if arguments[0] == "NicList":
            return {"ok": True, "message": "Virtual Network Adapter Name | lab6\n"}
        if arguments[0] == "AccountGet":
            return {"ok": True, "message": account_get}
        if arguments == ["AccountList"]:
            return {
                "ok": True,
                "message": (
                    "VPN Connection Setting Name |SoftEtherGUI\nStatus |Offline\n"
                    "VPN Connection Setting Name |lab-ipv6\nStatus |Offline\n"
                ),
            }
        if arguments == ["AccountStatusGet", "lab-ipv6"]:
            return disconnected if calls.count(arguments) == 1 else connected
        if arguments == ["AccountConnect", "lab-ipv6"]:
            return {"ok": True, "message": "The command completed successfully."}
        raise AssertionError(f"Unexpected vpncmd arguments: {arguments}")

    state._run_vpncmd = Mock(side_effect=run_vpncmd)  # type: ignore[method-assign]

    result = state.connect_lab()

    assert result["ok"] is True
    assert result["action"] == "connect_lab"
    assert "Routes and DNS were left unchanged" in str(result["message"])
    assert network.calls == []
    assert ["AccountConnect", "lab-ipv6"] in calls


def test_lab_debug_connect_rejects_a_profile_with_an_unexpected_endpoint():
    state = MonitorState()
    state._run_vpncmd = Mock(  # type: ignore[method-assign]
        return_value={
            "ok": True,
            "message": (
                "Destination VPN Server Host Name |192.168.1.50\n"
                "Destination VPN Server Port Number |443\n"
                "Destination VPN Server Virtual Hub Name |IPV6LAB\n"
                "Device Name Used for Connection |lab6\n"
            ),
        }
    )

    result = state.connect_lab()

    assert result["ok"] is False
    assert result["code"] == "lab_profile_mismatch"
    assert state._run_vpncmd.call_args_list == [  # type: ignore[attr-defined]
        ((["NicList"],), {"privileged": False, "timeout": 3.0}),
        ((["AccountGet", "lab-ipv6"],), {"privileged": False, "timeout": 3.0}),
    ]


def test_lab_debug_connect_refuses_any_other_active_profile():
    state = MonitorState()
    state._run_vpncmd = Mock(  # type: ignore[method-assign]
        side_effect=[
            {"ok": True, "message": "Virtual Network Adapter Name | lab6\n"},
            {
                "ok": True,
                "message": (
                    "Destination VPN Server Host Name |192.168.77.1\n"
                    "Destination VPN Server Port Number |443\n"
                    "Destination VPN Server Virtual Hub Name |IPV6LAB\n"
                    "Device Name Used for Connection |lab6\n"
                ),
            },
            {
                "ok": True,
                "message": (
                    "VPN Connection Setting Name |lab-test\nStatus |Connected\n"
                    "VPN Connection Setting Name |lab-ipv6\nStatus |Offline\n"
                ),
            },
        ]
    )

    result = state.connect_lab()

    assert result["ok"] is False
    assert result["code"] == "connection_conflict"
    assert "lab-test" in str(result["details"])
    assert state._run_vpncmd.call_count == 3  # type: ignore[attr-defined]


def test_lab_debug_disconnect_targets_only_the_fixed_lab_profile():
    state = MonitorState()
    state._run_vpncmd = Mock(  # type: ignore[method-assign]
        return_value={"ok": True, "message": "Disconnected."}
    )

    result = state.disconnect_lab()

    assert result["ok"] is True
    assert result["action"] == "disconnect_lab"
    assert "Routes and DNS were left unchanged" in str(result["message"])
    state._run_vpncmd.assert_called_once_with(  # type: ignore[attr-defined]
        ["AccountDisconnect", "lab-ipv6"], privileged=False, timeout=10.0
    )


def test_batch_counts_success_markers_before_truncating_long_output(tmp_path):
    binary = tmp_path / "vpncmd"
    binary.touch()
    (tmp_path / "hamcore.se2").touch()
    state = MonitorState()
    stdout = "The command completed successfully.\n" + ("x" * 7000)
    completed = SimpleNamespace(returncode=0, stdout=stdout)

    with patch("sentry.monitor.shutil.which", return_value=str(binary)), patch(
        "sentry.monitor.subprocess.run", return_value=completed
    ):
        result = state._run_vpncmd_batch([["AccountConnect", "SoftEtherGUI"]])

    assert result["ok"] is True
    assert len(result["message"]) <= 6000


@pytest.mark.parametrize(
    ("return_code", "expected_ok"),
    [(0, True), (1, False)],
)
def test_client_service_control_runs_only_fixed_command(
    tmp_path, return_code, expected_ok
):
    binary = tmp_path / "vpnclient"
    binary.touch()
    (tmp_path / "hamcore.se2").touch()
    state = MonitorState()
    completed = SimpleNamespace(returncode=return_code, stdout="service output")

    def which(name):
        return {
            "vpnclient": str(binary),
            "pkexec": "/usr/bin/pkexec",
        }.get(name)

    with patch("sentry.monitor.shutil.which", side_effect=which), patch(
        "sentry.monitor.os.geteuid", return_value=1000
    ), patch("sentry.monitor.subprocess.run", return_value=completed) as run:
        result = state.control_softether_client("start_client")

    assert result["ok"] is expected_ok
    assert run.call_args.args[0] == ["/usr/bin/pkexec", str(binary), "start"]


def test_client_service_control_rejects_unsupported_actions():
    state = MonitorState()

    with patch("sentry.monitor.subprocess.run") as run:
        result = state.control_softether_client("run_arbitrary_command")

    assert result["ok"] is False
    run.assert_not_called()


def test_stopping_client_keeps_active_firewall_until_explicit_release(tmp_path):
    binary = tmp_path / "vpnclient"
    binary.touch()
    (tmp_path / "hamcore.se2").touch()
    firewall = Mock()
    firewall.inspect_status.return_value = SimpleNamespace(
        state="active", detail="The Sentry connected-state table is active.",
        release_available=True,
    )
    state = MonitorState(firewall_manager=firewall)
    completed = SimpleNamespace(returncode=0, stdout="SoftEther VPN Client service has been stopped.")

    with patch("sentry.monitor.shutil.which", return_value=str(binary)), patch(
        "sentry.monitor.os.geteuid", return_value=0
    ), patch("sentry.monitor.subprocess.run", return_value=completed):
        result = state.control_softether_client("stop_client")

    fields = state._firewall_status_fields()
    assert result["ok"] is True
    firewall.release.assert_not_called()
    assert fields["firewall_status"] == "active"
    assert fields["firewall_release_available"] is True


def test_certificate_probe_reads_a_leaf_without_trusting_it():
    state = MonitorState()
    context = MagicMock()
    raw_connection = MagicMock()
    raw_connection.__enter__.return_value = raw_connection
    tls_connection = MagicMock()
    tls_connection.__enter__.return_value = tls_connection
    context.wrap_socket.return_value = tls_connection
    tls_connection.getpeercert.return_value = CERTIFICATE_DER

    with patch("sentry.monitor.ssl.SSLContext", return_value=context), patch(
        "sentry.monitor.socket.create_connection", return_value=raw_connection
    ), patch("sentry.monitor.ssl.DER_cert_to_PEM_cert", return_value=CERTIFICATE_PEM):
        certificate = state._read_server_certificate(SERVER_IP, 443)

    assert certificate == CERTIFICATE_PEM
    assert context.check_hostname is False
    assert context.verify_mode == 0
    assert context.minimum_version.name == "TLSv1"
    context.set_ciphers.assert_called_once_with("ALL:@SECLEVEL=0")
    context.wrap_socket.assert_called_once_with(raw_connection, server_hostname=SERVER_IP)


def test_network_summary_reports_ipv6_default_route_separately():
    outputs = [
        '[{"ifname":"vpn_vpngate","addr_info":[{"family":"inet","local":"10.0.0.2"}]}]',
        '[{"dev":"eno1","gateway":"192.168.1.1"}]',
        '[{"ifname":"vpn_vpngate","addr_info":[{"family":"inet6","local":"fe80::1234"}]}]',
        '[{"dev":"eno1","gateway":"fe80::1"}]',
    ]
    completed = [SimpleNamespace(returncode=0, stdout=output) for output in outputs]

    state = MonitorState()
    state._vpngate_linux_interface = Mock(return_value="vpn_vpngate")  # type: ignore[method-assign]
    with patch("sentry.monitor.shutil.which", return_value="/usr/sbin/ip"), patch(
        "sentry.monitor.subprocess.run", side_effect=completed
    ) as run:
        summary = state._vpn_network_summary()

    assert "VPN adapter vpn_vpngate has IPv4 address 10.0.0.2." in summary
    assert "The system default route uses eno1, not vpn_vpngate." in summary
    assert "VPN adapter vpn_vpngate has IPv6 address(es) fe80::1234." in summary
    assert "The IPv6 default route uses eno1, not vpn_vpngate." in summary
    assert run.call_count == 4
    assert run.call_args_list[2].args[0][1:4] == ["-j", "-6", "address"]
    assert run.call_args_list[3].args[0][1:5] == ["-j", "-6", "route", "show"]
