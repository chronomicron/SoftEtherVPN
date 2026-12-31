from __future__ import annotations

import subprocess

import pytest

from sentry.firewall_preflight import FirewallPreflightError, inspect_firewall_state


def clean_state():
    return {
        ("/usr/sbin/nft", "list", "tables"): "",
        ("/usr/sbin/ufw", "status"): "Status: inactive\n",
        (
            "/usr/bin/systemctl",
            "show",
            "--property=LoadState",
            "--property=ActiveState",
            "--value",
            "firewalld.service",
        ): "not-found\ninactive\n",
        ("/usr/sbin/iptables-save",): "*filter\n:INPUT ACCEPT [0:0]\n:FORWARD ACCEPT [0:0]\n:OUTPUT ACCEPT [0:0]\nCOMMIT\n",
        ("/usr/sbin/ip6tables-save",): "*filter\n:INPUT ACCEPT [0:0]\n:FORWARD ACCEPT [0:0]\n:OUTPUT ACCEPT [0:0]\nCOMMIT\n",
    }


def make_runner(outputs):
    calls = []

    def runner(argv):
        key = tuple(argv)
        calls.append(key)
        value = outputs.get(key, "")
        if isinstance(value, subprocess.CompletedProcess):
            return value
        return subprocess.CompletedProcess(argv, 0, value, "")

    runner.calls = calls
    return runner


def test_all_known_firewall_layers_clear_returns_preflight_result():
    runner = make_runner(clean_state())

    result = inspect_firewall_state(runner=runner)

    assert result.checks == (
        "unrelated nftables tables preserved",
        "UFW inactive",
        "firewalld inactive",
        "iptables state inspected and preserved",
    )
    assert len(runner.calls) == 5


@pytest.mark.parametrize(
    ("command", "output", "message"),
    [
        (("/usr/sbin/ufw", "status"), "Status: active\n", "UFW is active"),
        (
            (
                "/usr/bin/systemctl",
                "show",
                "--property=LoadState",
                "--property=ActiveState",
                "--value",
                "firewalld.service",
            ),
            "loaded\nactive\n",
            "firewalld is active",
        ),
        (
            ("/usr/sbin/iptables-save",),
            "*filter\n:INPUT ACCEPT [0:0]\n-A INPUT -j DROP\nCOMMIT\n",
            "iptables state inspected and preserved",
        ),
        (
            ("/usr/sbin/ip6tables-save",),
            "*filter\n:INPUT DROP [0:0]\nCOMMIT\n",
            "iptables state inspected and preserved",
        ),
    ],
)
def test_existing_firewall_state_refuses_preflight(command, output, message):
    outputs = clean_state()
    outputs[command] = output
    runner = make_runner(outputs)

    if command in {("/usr/sbin/iptables-save",), ("/usr/sbin/ip6tables-save",)}:
        result = inspect_firewall_state(runner=runner)
        assert message in result.checks
    else:
        with pytest.raises(FirewallPreflightError, match=message):
            inspect_firewall_state(runner=runner)


def test_unrelated_nftables_tables_are_preserved_and_allowed():
    outputs = clean_state()
    outputs[("/usr/sbin/nft", "list", "tables")] = (
        "table ip nat\ntable ip filter\ntable ip6 nat\ntable ip6 filter\n"
    )

    result = inspect_firewall_state(runner=make_runner(outputs))

    assert "unrelated nftables tables preserved" in result.checks


def test_unowned_sentry_table_name_refuses_preflight():
    outputs = clean_state()
    outputs[("/usr/sbin/nft", "list", "tables")] = "table inet softether_sentry\n"

    with pytest.raises(FirewallPreflightError, match="without a verified Sentry journal"):
        inspect_firewall_state(runner=make_runner(outputs))


def test_unrecognized_ufw_state_fails_closed():
    outputs = clean_state()
    outputs[("/usr/sbin/ufw", "status")] = "Status: inactive\nUnexpected status\n"

    with pytest.raises(FirewallPreflightError, match="unrecognized"):
        inspect_firewall_state(runner=make_runner(outputs))


def test_inspection_command_failure_fails_closed():
    outputs = clean_state()
    outputs[("/usr/sbin/nft", "list", "tables")] = subprocess.CompletedProcess(
        ["/usr/sbin/nft", "list", "tables"], 1, "", "permission denied"
    )

    with pytest.raises(FirewallPreflightError, match="permission denied"):
        inspect_firewall_state(runner=make_runner(outputs))


@pytest.mark.parametrize(
    ("missing_command", "label"),
    [
        (("/usr/sbin/nft", "list", "tables"), "nftables"),
        (("/usr/sbin/ufw", "status"), "UFW"),
        (("/usr/bin/systemctl", "show", "--property=LoadState", "--property=ActiveState", "--value", "firewalld.service"), "firewalld"),
        (("/usr/sbin/iptables-save",), "IPv4 iptables"),
        (("/usr/sbin/ip6tables-save",), "IPv6 iptables"),
    ],
)
def test_missing_firewall_inspection_tool_fails_closed(missing_command, label):
    outputs = clean_state()

    def runner(argv):
        if tuple(argv) == missing_command:
            raise FileNotFoundError(2, "No such file or directory", argv[0])
        value = outputs[tuple(argv)]
        return subprocess.CompletedProcess(argv, 0, value, "")

    with pytest.raises(
        FirewallPreflightError,
        match=f"Could not inspect {label}: required tool .* is not installed; firewall activation was refused",
    ):
        inspect_firewall_state(runner=runner)
