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
  settings/cache/favorites, supports favorite notes and catalog-presence marks,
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
  The preview reported DHCP as unmanaged. Route and DNS setup remain later
  work.
- Initial managed Sentry wiring is present locally: a root service entry point,
  dedicated-group peer authorization, root-owned DHCP journal, systemd unit
  template, and GUI selection of the system socket when that unit is installed.
  The unit's search path includes `/usr/local/vpnclient`, where the local
  SoftEther tools are installed. Its allowed socket families include both
  `AF_NETLINK` for `ip` operations and `AF_PACKET` for the DHCP client. A
  manual development install is active on the user's host. One live connection
  acquired/applied `10.239.96.44/16` on `vpn_vpngate` with a 3600-second lease.
  The default route remained on `eno1`; routes and DNS were untouched.
  Disconnect cleanup and abrupt-exit recovery still need live checks. No
  package/install flow exists yet. Startup fails closed when recovery of a
  previously journaled DHCP address does not reach the idle state. The DHCP
  session lock serializes timer polling with start and stop calls.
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
  It is not integrated into the current unprivileged preview monitor or a
  packaged system service.
- DHCP replies now retain the first advertised router as validated metadata
  after checking it is in the lease subnet and differs from the client address.
  Renewals preserve it when the server omits option 3. No route or DNS change
  has been wired to this value.
- `sentry/route_plan.py` builds a pure plan for a physical relay `/32` and two
  tunnel `/1` routes. It preserves the original default route and does not
  execute commands. Route application and rollback still need a host-tested
  privileged owner.
- Live tests on VPN Gate relays `219.100.37.118` and `219.100.37.104` succeeded
  for offer-only, full DHCP ACK/Release, address-only apply/release, and one
  immediate renewal. The latest test applied and verified `10.239.223.224/16`
  on `vpn_vpngate`, received a renewal ACK with a 3600-second lease, released
  it, and removed the exact journaled address. Captures showed DHCP on the VPN
  adapter and no DHCP packets on `eno1`. The system default route and DNS were
  not changed; Linux may create a connected subnet route while the address
  exists.
- The current GUI suite passes (242 tests); Ruff and mypy pass, with mypy
  covering 21 source files. `linux-client-gui/.venv` is for development only;
  the installed app should not require it.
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
- No route management, DNS management, egress verification, firewall
  integration, or kill switch is implemented. The current status text must
  remain explicit about this.
- VPN Gate relays are untrusted and may observe traffic not protected
  end-to-end. Certificate pinning is trust-on-first-use.

## Next work

1. On the current managed-service connection, disconnect through the GUI and
   verify `vpn_vpngate` loses the journaled IPv4 address. **Confirmed:** it
   returned to IPv6 link-local only and the default route remained via `eno1`.
   The supplied terminal output did not show whether remote DHCPRELEASE was
   acknowledged.
2. Validate managed Sentry lease renewal, rebind, and abrupt-exit recovery.
   Immediate renewal has been confirmed on two relays. No extra `dhclient`
   instances are needed.
3. Design and implement the route stage, including a persistent physical route
   to the VPN relay and split default routes through the tunnel, with exact
   rollback on disconnect/failure. Validate actual egress before adding DNS.
4. Design DNS separately, including the choice of resolver and per-user
   privacy messaging. Keep IPv6 policy, egress verification, and firewall
   lockdown as separate stages. Do not call the app protected until those gates
   pass.
5. After VPN transport, addressing, routes, and DNS are validated, return to
   the agreed Debian package goal and test package installation/uninstallation.

Do not change the default route or DNS in the address-only milestone. The
current source checkout has no installed system Sentry; the design and probe
code are not a claim that the GUI currently configures traffic.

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
