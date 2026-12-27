# Linux GUI development handoff

Updated: 2026-12-27

This is a short current-status handoff. The root [Agent Guide](../../AGENTS.md)
remains the standing rules and file map; the [fix log](FIX_LOG.md) is the
chronological record.

## Current state

- The GUI and managed Sentry provide VPN Gate browsing, per-user favorites and
  labels, connection/service controls, DHCPv4, IPv4 routes, and per-link DNS.
  The GUI remains unprivileged. The installed service is manually installed
  for development; there is no distributable package yet.
- **Host validation:** managed Sentry acquired a VPN Gate lease, installed
  Sentry-owned IPv4 routes and VPN-link DNS, routed public traffic through the
  tunnel, and produced public egress `219.100.37.239`. The user confirmed
  Radiko playback. Explicit disconnect restored the ordinary host route and
  removed the VPN address. This is not firewall protection; IPv6 is unmanaged.
- **VM validation (2026-12-27):** two Linux Mint 22.3 VMs now provide a
  controlled SoftEther Server/client lab on an isolated VirtualBox internal
  network. The LAB hub, SecureNAT, client account, DHCP lease, gateway
  reachability, manual route/DNS/HTTPS test, and cleanup were verified. The
  server unit and client network configuration survived reboot. Managed Sentry
  and the GUI also reconnected through public VPN Gate in the client VM after
  reboot. GUI **Stop** removed the VPN adapter and owned routes, returning the
  VM to NAT routing. There is no kill switch, so this cleanup permits ordinary
  internet access again.
- The lab refresh of the VPN Gate list timed out once and succeeded on retry.
  Further checks should focus on tunnel-loss, DHCP lifecycle/recovery, DNS and
  route failure handling, and firewall/IPv6 design in the disposable VM.
- The repository is now shared read-only to `SoftEther-Lab-Client` as
  `SoftEtherGUI`, mounted at `/mnt/softether-gui`. The guest user is in `vboxsf`
  and can read the source. `vm-lab/share_project.sh` manages that host-side
  share. No source has been copied into the VM's installed Sentry yet.
- A new `SOFTETHER_SENTRY_DISABLE_ROUTE_DNS=1` systemd environment switch is
  implemented and unit-tested. It disables only managed routes and VPN DNS,
  keeps DHCP/address handling active, and defaults to the existing routed
  behavior. The client VM confirmed the disabled mode, then removed the
  test-only systemd drop-in and verified that public IPv4 uses `vpn_vpngate`,
  the selected relay stays on the NAT underlay, and DNS is assigned to the VPN
  link.
- The GUI now has a per-user single-instance lock and activation socket. The
  user verified in the client VM that a second launch focuses the existing
  window instead of creating another instance. The repo includes
  `linux-client-gui/run_gui.sh` for starting with `.venv`.
- Firewall work has a render-only connected-state nftables policy builder.
  The client VM validated the generated syntax, then applied it with a
  five-minute systemd rollback timer. While active, VPN egress succeeded with
  public IP `219.100.37.240`, and a request explicitly bound to underlay
  `enp0s8` timed out as expected. The table was deleted and the timer stopped.
  Before this run, the VM had no nftables tables and UFW was inactive. The
  policy still lacks catalog bootstrap rules and is not a boot-lockdown
  implementation. Coexistence with active firewall managers and disconnect,
  crash, and restart behavior remain untested. In a later temporary run,
  disconnect restored NAT routing and cleared VPN DNS while the firewall
  blocked public egress. The first snapshot still showed the tunnel IPv4
  address, though a later snapshot showed it gone after the rollback timer
  expired. The Sentry state directory was empty afterward. Immediate
  address-cleanup timing remains unresolved. A read-only offline preflight now
  refuses known nftables/UFW/firewalld/iptables state and inspection errors.
  Run it in the VM with
  `sudo .venv/bin/python -m sentry.manual_firewall_preflight`. It is not wired
  into Sentry and cannot claim compatibility with every firewall
  implementation. The client VM preflight passed with all four known checks
  clear.
- The server VM's systemd unit was created manually for the lab and is not a
  product installer component. The future server-management UI remains an
  exploration track.
- Work locally. Never push to `origin`; push to `myfork` only when the user
  explicitly asks.

## Important limits

- A connected SoftEther session does not mean that the VPN adapter is fully
  configured, system routes or DNS use the tunnel, or traffic egress is
  protected.
- Immediate renewal REQUEST/ACK, DHCPRELEASE, and journaled address cleanup
  have succeeded live on two relays. Timed T1/T2 behavior, rebind, unclean
  Sentry exit/lease expiry, and full target-distribution sandbox behavior
  remain unverified. One live managed-service run acquired/applied a DHCP
  address under the current unit.
- Route/DNS selection and public IPv4 egress were live-checked on one host.
  A user-run DNS query used `vpn_vpngate`, but DNS leak behavior and Sentry's
  independent query/egress verification remain unverified. Cleanup under
  failure injection and IPv6 routing/blocking remain unverified. A
  connected-state firewall policy was manually tested in the client VM, but
  startup lockdown, active firewall-manager coexistence, and firewall behavior
  on disconnect, crash, or restart remain unimplemented or unverified. Keep
  the status text explicit about
  these limits. On the tested host, `ip -6 route` had only link-local routes
  and a public IPv6 route lookup returned unreachable. That is a host-specific
  observation, not IPv6 tunnel or leak protection.
- VPN Gate relays are untrusted and may observe traffic not protected
  end-to-end. Certificate pinning is trust-on-first-use.

## Next work

1. Use the VM lab for controlled failure tests: tunnel loss, DHCP renewal or
   rebind failure, Sentry restart, and GUI/client crashes. Confirm the exact
   route, DNS, address, and service recovery behavior.
2. Evaluate IPv6 policy and firewall coexistence before implementing any
   lockdown. Existing user firewall rules must remain untouched, and any
   whole-computer lockdown must be explicitly opt-in and recoverable.
3. After lifecycle and protection behavior are validated, return to the
   agreed Debian package goal. Do not treat the VM-only manual service unit as
   packaging work already completed.
4. Observe routine SoftEther Server administration in the lab before choosing
   a scope for the separate future server-management UI.

## Development commands

From `linux-client-gui/`:

```bash
. .venv/bin/activate
QT_QPA_PLATFORM=offscreen python -m pytest -q
python -m ruff check .
python -m mypy
```

Run the preview with `python main.py` after installing its runtime dependencies.
Check `git status` before editing or committing. Work locally; do not access
GitHub or push unless the user explicitly asks.

## Read first

- [Prototype usage](../../linux-client-gui/README.md)
- [Product and architecture overview](README.md)
- [Roadmap](ROADMAP.md)
- [Fix log](FIX_LOG.md)
- [Sentry design](SENTRY_DESIGN.md)
- [Sentry prototype notes](../../linux-client-gui/sentry/README.md)
