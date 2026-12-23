# Linux GUI development handoff

Updated: 2026-12-21

This is a short current-status handoff for the next development session. The
repository rules and file map remain in the root [AGENTS.md](../../AGENTS.md).

## Current state

- Work is on the local branch `codex/linux-client-gui`. `origin` is upstream and
  `myfork` is the user's fork. Do not push unless the user asks; never push to
  `origin`.
- The Linux-first PySide6 preview browses VPN Gate servers, keeps per-user
  settings/cache/favorites, supports favorite notes and catalog-presence marks,
  and uses the existing SoftEther VPN Client through Sentry.
- Sentry uses protocol/socket v14. It reports SoftEther service and app-managed
  VPN Gate session state, associates its latest GUI heartbeat with a random GUI
  instance ID and kernel-reported PID, and cleans up only verified obsolete
  same-user monitors.
- `SentryController` classifies VPN action results and reconciles connection
  state. The main window still owns visible messages, prompts, and status
  rendering.
- The selected DHCP backend direction is a minimal built-in DHCPv4 client in
  the installed privileged Sentry. Packet codec, fake-socket exchange, and
  journaled address-apply/release/recovery and fake-clock renewal lifecycle
  modules now exist. They are not integrated into the unprivileged preview
  monitor. A live capture confirmed a valid Offer reaches `vpn_vpngate`, but
  the original UDP transport didn't consume it and sent DISCOVER with source
  `192.168.1.116`. A first interface-bound `AF_PACKET` datagram attempt
  produced no packets. The raw-frame revision now sends DISCOVER with source
  `0.0.0.0`; a live capture showed the matching Offer arrive on the VPN link
  and none on `eno1`. The receive issue was a double byte-order conversion in
  the AF_PACKET address tuples. After correcting it, the offer-only probe
  succeeded with `10.240.244.238/16` from `10.240.254.254` through relay
  `219.100.37.118`. No lease was requested or applied.
- Development checks are in `linux-client-gui/.venv`. The current GUI suite
  passes (163 tests), Ruff passes, and mypy passes its expanded 18-file source
  set.
  This environment is for development only; the installed app should not
  require `.venv`.

## Important limits

- A connected SoftEther session does not mean that the VPN adapter has an IP,
  the system routes or DNS use the tunnel, or traffic egress is protected.
- The address-only hook is not connected to the GUI or Sentry. On relay
  `115.179.206.241`, its apply and release paths were manually exercised through
  Python after dhclient's AppArmor profile denied executing the checkout hook;
  gateway ping succeeded 3/3. Actual hook integration, renewal, and another
  relay remain unverified. The hook is an experiment, not the selected product
  backend.
- No route, DNS, egress verification, firewall integration, or kill switch is
  implemented. Keep the dashboard and docs explicit about this.
- VPN Gate relays are untrusted and may observe traffic not protected
  end-to-end. Certificate pinning is trust-on-first-use.

## Next work

The manual address-only apply, gateway ping, and release succeeded on one relay.
The default route remained on `eno1`; Linux created the adapter's connected
`10.211.0.0/16` route while the address was present and removed it on release.
DNS was unchanged. The built-in packet, exchange, address journal, recovery,
and T1/T2/expiry lifecycle code now pass fake-socket/fake-runner/fake-clock
checks. Next, verify socket binding and capability needs under an
installed-service sandbox, then integrate through the installed Sentry
boundary. No live adapter, route, or DNS changes were made during the code work.
Do not change the default route or DNS in this milestone.

The offer-only probe, full DHCP handshake, and address-only apply/release all
succeeded on relay `219.100.37.118`. The address-only mode applied and verified
`10.240.89.118/16`, sent DHCPRELEASE, and removed the exact journaled address.
It did not change the default route or DNS; Linux may create a connected subnet
route while the address is present. The next network checks are renewal, a
second relay, and unclean expiry. Address setup is still not integrated into the
GUI or Sentry monitor.

```bash
cd ~/workspace/SoftEtherVPN/linux-client-gui
sudo .venv/bin/python -m sentry.manual_dhcp_transport_probe \
  --interface vpn_vpngate --relay 219.100.37.118 \
  --acquire-release --apply-address
```

See `linux-client-gui/sentry/README.md` for details and limitations.

Do not begin route, DNS, or firewall implementation based only on the earlier
DHCP ACK capture. The Claude review's validation and privilege notes remain in
[`SoftEtherVPN_Claude_comments.md`](../../SoftEtherVPN_Claude_comments.md); its
older status sections are historical, while this handoff and the roadmap carry
the current project state.

## Development commands

From `linux-client-gui/`:

```bash
. .venv/bin/activate
QT_QPA_PLATFORM=offscreen python -m pytest -q
python -m ruff check .
python -m mypy
```

Run the preview from the same directory with `python main.py` after installing
the runtime dependencies. Check `git status` before editing or committing, and
keep all changes local unless the user explicitly asks to push.

## Read first

- [Prototype usage](../../linux-client-gui/README.md)
- [Product and architecture overview](README.md)
- [Roadmap](ROADMAP.md)
- [Fix log](FIX_LOG.md)
- [Sentry design](SENTRY_DESIGN.md)
- [Sentry prototype notes](../../linux-client-gui/sentry/README.md)
