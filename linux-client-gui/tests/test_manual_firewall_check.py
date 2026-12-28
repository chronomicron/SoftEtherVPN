from __future__ import annotations

import subprocess

from sentry.firewall_preflight import FirewallPreflightError, FirewallPreflightResult
from sentry.manual_firewall_check import main


def args():
    return [
        "--underlay", "enp0s8",
        "--tunnel", "vpn_vpngate",
        "--relay", "219.100.37.118",
        "--port", "443",
    ]


def test_manual_check_runs_preflight_then_nft_check_without_apply(capsys):
    calls = []

    def preflight():
        calls.append("preflight")
        return FirewallPreflightResult(
            ("nftables empty", "UFW inactive", "firewalld inactive", "iptables rules empty")
        )

    def runner(argv, input_text):
        calls.append((tuple(argv), input_text))
        return subprocess.CompletedProcess(argv, 0, "", "")

    assert main(args(), runner=runner, preflight=preflight) == 0

    output = capsys.readouterr().out
    assert calls[0] == "preflight"
    command, rules = calls[1]
    assert command == ("/usr/sbin/nft", "--check", "--file", "-")
    assert "table inet softether_sentry" in rules
    assert "Known firewall checks passed" in output
    assert "passed nft --check" in output
    assert "no firewall rules were changed" in output


def test_manual_check_stops_when_preflight_refuses(capsys):
    commands = []

    def preflight():
        raise FirewallPreflightError("active UFW")

    def runner(argv, input_text):
        commands.append((argv, input_text))
        return subprocess.CompletedProcess(argv, 0, "", "")

    assert main(args(), runner=runner, preflight=preflight) == 2
    assert commands == []
    assert "active UFW" in capsys.readouterr().err


def test_manual_check_reports_nft_syntax_error(capsys):
    def runner(argv, input_text):
        return subprocess.CompletedProcess(argv, 1, "", "syntax error")

    assert main(
        args(),
        runner=runner,
        preflight=lambda: FirewallPreflightResult(("nftables empty",)),
    ) == 2
    assert "syntax error" in capsys.readouterr().err


def test_manual_check_rejects_invalid_policy_without_invoking_commands(capsys):
    commands = []

    def runner(argv, input_text):
        commands.append((argv, input_text))
        return subprocess.CompletedProcess(argv, 0, "", "")

    invalid_args = [*args()]
    invalid_args[1] = "bad name"
    assert main(
        invalid_args,
        runner=runner,
        preflight=lambda: FirewallPreflightResult(("unused",)),
    ) == 2
    assert commands == []
    assert "not a valid Linux interface" in capsys.readouterr().err
