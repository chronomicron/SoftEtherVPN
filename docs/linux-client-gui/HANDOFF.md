# Linux GUI development handoff

Updated: 2026-12-24

This is a short current-status handoff. The root [Agent Guide](../../AGENTS.md)
remains the standing rules and file map; the [fix log](FIX_LOG.md) is the
chronological record.

## Current state

- Work is on local branch `codex/linux-client-gui`. `origin` is upstream and
  `myfork` is the user's fork. Never push to `origin`; do not access GitHub
  unless the user explicitly asks.
- The Linux-first PySide6 preview browses VPN Gate servers, keeps per-user
  settings/cache/favorites, supports favorite notes, location labels, catalog-
  presence marks, and a current-connection marker,
  and uses the existing SoftEther VPN Client through the development Sentry.
- Sentry uses protocol/socket v17. When a DHCP session owner is supplied, it
  reports service, VPN session, and managed DHCP lease state,
  pairs GUI heartbeats with a random launch ID and kernel-reported PID, and
  limits stale-monitor cleanup to verified processes in the current user's
  runtime directory.
- The GUI now waits for preview Sentry readiness before heartbeat polling and
  reports child exit/socket startup errors with the process-log path. The
  latest `ENOENT` was traced to a package-relative import in `network_session`
  when the preview monitor was launched as a standalone script. That import
  path is fixed and covered by a standalone-launch regression test. A live
  retry is still needed to confirm the monitor socket and service controls.
- `SentryController` classifies VPN action results and reconciles connection
  state. The main window still owns visible messages, prompts, and status
  rendering.
- The DHCP path resolves SoftEther's `VPNGate` adapter to the Linux TAP link
  `vpn_vpngate` using Cedar's naming rule, then verifies the link is up. A live
  GUI run confirmed this lookup. The adapter had only its IPv6 link-local
  address, no IPv4 address, and the system default route remained on `eno1`.
  The preview reported DHCP as unmanaged.
- The managed Sentry source was manually copied into the installed service and
  restarted on the user's host. Live checks confirmed the IPv4 route through
  `vpn_vpngate`, DNS on that link, public egress `219.100.37.239`, and working
  Radiko playback. After disconnect/client stop, the adapter disappeared and
  the normal route returned. A browser socket snapshot included LAN-sourced
  Brave connections; the exact relation to the still-playing stream is not yet
  confirmed. No firewall or kill switch is present.
- Initial managed Sentry wiring is present locally: a root service entry point,
  dedicated-group peer authorization, root-owned DHCP journal, systemd unit
  template, and GUI selection of the system socket when that unit is installed.
  The unit's search path includes `/usr/local/vpnclient`, where the local
  SoftEther tools are installed. Its allowed socket families include both
  `AF_NETLINK` for `ip` operations and `AF_PACKET` for the DHCP client. A
  manual development install is active on the user's host. One live connection
  acquired/applied `10.239.96.44/16` on `vpn_vpngate` with a 3600-second lease.
  The default route remained on `eno1`; routes and DNS were untouched in that
  test. Disconnect cleanup and abrupt-exit recovery still need live checks. No
  package/install flow exists yet. Startup fails closed when address recovery
  does not reach idle, and preserves any route/DNS journals as an IPv4 guard.
  The DHCP session lock serializes timer polling with start and stop calls.
- Packaging direction is agreed: one `amd64` Debian `.deb` will include the
  GUI with a bundled Python/PySide runtime, Sentry, and SoftEther Client,
  `vpncmd`, and required common files. CMake and compiler tools stay on the
  package builder. Debian 12/13, Ubuntu 22.04/24.04, and matching Mint releases
  are proposed validation targets, not yet support claims.
- The selected product DHCP backend is a small built-in DHCPv4 client in the
  future installed Sentry. Its packet codec, fake-socket client, lease
  validation, address journal/recovery, renewal lifecycle, and malformed-packet
  fuzz-style tests are implemented. `DhcpNetworkSession` now composes these
  pieces behind service-owned start, poll, stop, and startup-recovery methods.
  The managed Sentry source composes the session with the route/DNS owner below.
- DHCP replies now retain the first advertised router as validated metadata
  after checking it is in the lease subnet and differs from the client address.
  Renewals preserve it when the server omits option 3. DHCP option 6 is also
  validated and retained for the DNS stage.
- Lease validation now rejects noncontiguous masks. Managed Sentry retries
  local journal-based address cleanup after lifecycle failures and removes the
  address when SoftEther reports the managed tunnel disconnected or the client
  stopped. Unknown status is left alone. These paths have unit coverage but
  still need a live tunnel-drop test.
- DHCP receive processing now bounds unrelated Ethernet frames, ignores
  unusable offers without sending `DHCPDECLINE`, and does not substitute
  `ciaddr` when a reply's `yiaddr` is empty. DISCOVER retransmits within a
  bounded wait, lease timers start from ACK receipt, and replies are checked
  against the DHCP server-identifier address and UDP port 67.
- `sentry/route_plan.py` builds a pure plan for a physical relay `/32` and two
  tunnel `/1` routes. `route_manager.py` now checks that a relay lookup uses
  the physical interface and a public IPv4 lookup uses the VPN interface after
  route installation. Route-path mismatch triggers exact rollback. `dns_manager.py`
  journals and restores per-link systemd-resolved settings, and treats a
  confirmed disappeared VPN link as having no remaining per-link DNS state to
  restore. Fake-runner tests cover route mismatch rollback and missing-link
  recovery. Live checks confirmed `1.1.1.1` routes through `vpn_vpngate`, the
  relay `219.100.37.104` routes through `eno1`, DNS is configured on the VPN
  link with routing domain `~.`, and public IPv4 egress was `219.100.37.239`.
  Explicit Disconnect restored both lookups to `eno1`, removed routes marked
  with protocol 200, and cleared active DNS scopes on the VPN link while
  leaving the SoftEther Client service running. The VPN adapter also had no
  IPv4 address after disconnect. A `resolvectl query example.com` result used
  `vpn_vpngate`. DNS leak/failure checks and target-system validation remain
  outstanding. Sentry retains route/DNS
  journals across its restart.
  A subsequent reconnect received a DHCPNAK after selecting an offered lease.
  Cleanup succeeded and the system returned to the physical route. The DHCP
  client now retries configuration once with a fresh transaction ID after a
  NAK. The updated module is now installed in managed Sentry. The latest
  session has a valid lease, VPN IPv4 routes and DNS, and correct relay
  underlay. Its logs do not show whether the NAK retry branch was exercised.
  Renewal checks ignore only Sentry-marked split routes on the VPN adapter and
  retain checks for every other route.
- Live tests on VPN Gate relays `219.100.37.118` and `219.100.37.104` succeeded
  for offer-only, full DHCP ACK/Release, address-only apply/release, and one
  immediate renewal. The latest test applied and verified `10.239.223.224/16`
  on `vpn_vpngate`, received a renewal ACK with a 3600-second lease, released
  it, and removed the exact journaled address. Captures showed DHCP on the VPN
  adapter and no DHCP packets on `eno1`. The system default route and DNS were
  not changed; Linux may create a connected subnet route while the address
  exists.
- The current GUI suite, Ruff, and configured project-wide mypy check pass;
  mypy covers 21 source files. A separate `.venv/bin/mypy main.py` invocation
  reports additional UI typing diagnostics outside the configured source set.
  `linux-client-gui/.venv` is for development only; the installed app should
  not require it.
- The user authorized a management-password experiment on the installed client.
  It has not run yet: the client config is root-protected and this session has
  no noninteractive admin access. At the user's computer, first make and verify
  a protected configuration backup/restore procedure; never pass the password
  as a process argument.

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
  failure injection, IPv6 routing/blocking, and firewall/kill-switch behavior
  remain unverified or unimplemented. Keep the status text explicit about
  these limits. On the tested host, `ip -6 route` had only link-local routes
  and a public IPv6 route lookup returned unreachable. That is a host-specific
  observation, not IPv6 tunnel or leak protection.
- VPN Gate relays are untrusted and may observe traffic not protected
  end-to-end. Certificate pinning is trust-on-first-use.

## Next work

1. On the current managed-service connection, disconnect through the GUI and
   verify `vpn_vpngate` loses the journaled IPv4 address. **Confirmed:** it
   returned to IPv6 link-local only and the default route remained via `eno1`.
   The supplied terminal output did not show whether remote DHCPRELEASE was
   acknowledged.
2. Validate managed Sentry tunnel-loss cleanup, lease renewal, rebind, and
   abrupt-exit recovery. Immediate renewal has been confirmed on two relays.
   No extra `dhclient` instances are needed.
3. Check whether `vpnclient` is in the Sentry systemd cgroup and decide its
   service ownership before depending on a long-lived routed session.
4. Test the latest managed route/DNS source in a disposable VM or network
   namespace. An earlier manually installed version already passed basic
   route, DNS-configuration, and public-egress checks on the host. Verify the
   new route-path check, relay pinning, DNS lookup path, rollback, tunnel loss,
   missing-adapter recovery, and Sentry restart. IPv6 is not handled, so do
   not call this protected.
5. After VPN transport, addressing, routes, and DNS are validated, return to
   the agreed Debian package goal and test package installation/uninstallation.
6. As a separate future exploration, set up one SoftEther Server VM and one
   client VM on an isolated VirtualBox internal network. Observe server setup
   and administration workflows before deciding whether to build a
   localhost-only server web UI reached through SSH.

The latest route-path verification is installed and passed during a normal
connection. Missing-adapter DNS recovery has not been triggered live. Failure
injection and exact DNS restoration still need VM or controlled host checks.
The manual unit is not part of a package/install flow.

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
