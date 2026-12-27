from __future__ import annotations

from sentry.manual_firewall_policy import main


def test_manual_firewall_policy_renders_to_stdout(capsys):
    assert main(
        [
            "--underlay", "enp0s8",
            "--tunnel", "vpn_vpngate",
            "--relay", "219.100.37.118",
            "--port", "443",
        ]
    ) == 0
    output = capsys.readouterr().out
    assert "table inet softether_sentry" in output
    assert 'oifname "vpn_vpngate" accept' in output

