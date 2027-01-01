from pathlib import Path


UNIT_PATH = Path(__file__).parents[1] / "systemd" / "softether-sentry.service"
ACCESS_DROPIN_PATH = (
    Path(__file__).parents[1]
    / "systemd"
    / "softether-sentry.service.d"
    / "10-control-group.conf"
)


def _unit_settings() -> dict[str, str]:
    settings = {}
    for raw_line in UNIT_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", "[")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        settings[key] = value
    return settings


def test_managed_service_path_includes_softether_client_tools():
    settings = _unit_settings()

    assert settings["ExecStart"] == "/usr/bin/python3 -m sentry.system_service"
    path_entries = settings["Environment"].removeprefix("PATH=").split(":")
    assert "/usr/local/vpnclient" in path_entries
    assert "/usr/bin" in path_entries


def test_managed_service_grants_only_documented_network_capabilities():
    settings = _unit_settings()

    assert settings["CapabilityBoundingSet"] == "CAP_NET_ADMIN CAP_NET_RAW"
    assert settings["AmbientCapabilities"] == "CAP_NET_ADMIN CAP_NET_RAW"
    allowed_families = settings["RestrictAddressFamilies"].split()
    assert "AF_NETLINK" in allowed_families
    assert "AF_PACKET" in allowed_families


def test_managed_service_has_time_for_orderly_reset_then_kills_only_its_cgroup():
    settings = _unit_settings()

    assert settings["TimeoutStopSec"] == "110s"
    assert settings["KillMode"] == "control-group"
    assert settings["SendSIGKILL"] == "yes"
    assert settings["FinalKillSignal"] == "SIGKILL"


def test_managed_service_runtime_socket_uses_control_group():
    settings = {}
    for raw_line in ACCESS_DROPIN_PATH.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith(("#", "[")) or "=" not in line:
            continue
        key, value = line.split("=", 1)
        settings[key] = value

    assert settings["Group"] == "softether-sentry"
    assert settings["StartLimitIntervalSec"] == "60s"
    assert settings["StartLimitBurst"] == "3"

