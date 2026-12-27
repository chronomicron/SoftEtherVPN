from __future__ import annotations

from sentry import manual_firewall_preflight
from sentry.firewall_preflight import FirewallPreflightError, FirewallPreflightResult


def test_manual_preflight_reports_known_empty_state(monkeypatch, capsys):
    monkeypatch.setattr(
        manual_firewall_preflight,
        "inspect_firewall_state",
        lambda: FirewallPreflightResult(("nftables empty", "UFW inactive")),
    )

    assert manual_firewall_preflight.main() == 0
    output = capsys.readouterr()
    assert "Known firewall checks passed: nftables empty, UFW inactive." in output.out
    assert "no firewall rules were changed" in output.out


def test_manual_preflight_reports_refusal(monkeypatch, capsys):
    def refuse():
        raise FirewallPreflightError("existing nftables tables")

    monkeypatch.setattr(manual_firewall_preflight, "inspect_firewall_state", refuse)

    assert manual_firewall_preflight.main() == 2
    output = capsys.readouterr()
    assert output.out == ""
    assert "Firewall preflight refused: existing nftables tables" in output.err
