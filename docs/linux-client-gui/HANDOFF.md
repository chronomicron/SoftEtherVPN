# Linux GUI development handoff

Updated: 2026-12-23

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
- Sentry uses protocol/socket v16. When a DHCP session owner is supplied, it
  reports service, VPN session, and managed DHCP lease state,
  pairs GUI heartbeats with a random launch ID and kernel-reported PID, and
  limits stale-monitor cleanup to verified processes in the current user's
  runtime directory.
- `SentryController` classifies VPN action results and reconciles connection
  state. The main window still owns visible messages, prompts, and status
  rendering.
- Initial managed Sentry wiring is present locally: a root service entry point,
  dedicated-group peer authorization, root-owned DHCP journal, systemd unit
  template, and GUI selection of the system socket when that unit is installed.
  This is source-only. No unit/group package setup exists, and systemd sandbox
  and capability behavior have not been tested on the host.
- The selected product DHCP backend is a small built-in DHCPv4 client in the
  future installed Sentry. Its packet codec, fake-socket client, lease
  validation, address journal/recovery, renewal lifecycle, and malformed-packet
  fuzz-style tests are implemented. `DhcpNetworkSession` now composes these
  pieces behind service-owned start, poll, stop, and startup-recovery methods.
  It is not integrated into the current unprivileged preview monitor or a
  packaged system service.
- Live tests on VPN Gate relays `219.100.37.118` and `219.100.37.104` succeeded
  for offer-only, full DHCP ACK/Release, address-only apply/release, and one
  immediate renewal. The latest test applied and verified `10.239.223.224/16`
  on `vpn_vpngate`, received a renewal ACK with a 3600-second lease, released
  it, and removed the exact journaled address. Captures showed DHCP on the VPN
  adapter and no DHCP packets on `eno1`. The system default route and DNS were
  not changed; Linux may create a connected subnet route while the address
  exists.
- The current GUI suite passes (198 tests); Ruff and mypy pass, with mypy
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
  Sentry exit/lease expiry, and socket/capability behavior under the
  installed-service sandbox remain unverified.
- No route management, DNS management, egress verification, firewall
  integration, or kill switch is implemented. The current status text must
  remain explicit about this.
- VPN Gate relays are untrusted and may observe traffic not protected
  end-to-end. Certificate pinning is trust-on-first-use.

## Next work

1. With the user present, prepare and verify rollback, then perform the
   authorized SoftEther management-password experiment without exposing a
   password in process arguments.
2. Review the remaining recommendations in
   [`SoftEtherVPN_Claude_comments.md`](../../SoftEtherVPN_Claude_comments.md)
   against current code and docs; completed historical findings should not be
   repeated as open work.
3. Package and validate the drafted managed system service, including the
   dedicated group setup, service sandbox, and DHCP capabilities. Then
   correlate the SoftEther adapter with its Linux TAP link.
4. Complete timed T1/T2, rebind, and unclean-expiry checks when the user can
   monitor the machine. Immediate renewal has been confirmed on two relays. No
   further `dhclient` instances are needed; use the built-in probe described in
   the Sentry README.
5. Keep IPv6, route/DNS rollback, egress verification, and firewall lockdown as
   separate stages. Do not call the app protected until those gates pass.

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
