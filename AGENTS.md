# Agent Guide

## Repository and task scope

This checkout is the upstream SoftEtherVPN repository with a Linux GUI prototype developed locally in `linux-client-gui/`. Treat the prototype as a companion application that uses the existing SoftEther VPN Client service; do not rewrite the VPN engine as part of GUI work.

The GUI is Linux-first and currently exploratory. Managed Sentry owns IPv4 route and DNS setup, reports status for its own nftables table, and exposes opt-in connected-state firewall apply/release actions. When active, the policy drops forwarded traffic. Boot-time lockdown and IPv6 tunneling are not implemented. Keep UI states honest: a SoftEther session or an applied route is not proof of public egress through the tunnel, and an inactive Sentry table does not establish that all other firewall rules are absent.

## Start here

- [`linux-client-gui/README.md`](linux-client-gui/README.md): run instructions, implemented UI, settings locations, connection behavior, and prototype limitations.
- [`docs/linux-client-gui/README.md`](docs/linux-client-gui/README.md): product goals, architecture, safety design, VPN Gate browser, packaging direction, and open decisions.
- [`docs/linux-client-gui/ROADMAP.md`](docs/linux-client-gui/ROADMAP.md): current baseline and planned implementation stages.
- [`docs/linux-client-gui/FIX_LOG.md`](docs/linux-client-gui/FIX_LOG.md): notable fixes and known limitations.
- [`docs/linux-client-gui/HANDOFF.md`](docs/linux-client-gui/HANDOFF.md): current development state, next steps, and commands for a future session.
- [`docs/linux-client-gui/SENTRY_DESIGN.md`](docs/linux-client-gui/SENTRY_DESIGN.md): planned installed Sentry privilege boundary, API, state ownership, and lifecycle.
- [`linux-client-gui/sentry/README.md`](linux-client-gui/sentry/README.md): Sentry protocol and current development behavior.

## GUI file map

- `linux-client-gui/main.py` — PySide6 application wiring, catalog refresh, dashboard, connection flow, and activity/debug log.
- `linux-client-gui/single_instance.py` — per-user GUI lock and local activation request used to focus the existing window when launched again.
- `linux-client-gui/assets/softether-gui-icon.png` — generated RJ45-plug app icon used by the current window and application.
- `linux-client-gui/catalog.py` — server model, VPN Gate CSV and webpage-port parsing, and catalog fetch helpers.
- `linux-client-gui/catalog_view.py` — data-only server sorting and search matching rules used by the browser tree.
- `linux-client-gui/state.py` — explicit SoftEther service and VPN connection state machine used by the GUI.
- `linux-client-gui/sentry_controller.py` — GUI-side Sentry startup, heartbeat and serialized action ownership, plus typed VPN action-result classification and connection-state reconciliation.
- `linux-client-gui/sentry/vpncmd_parsers.py` — pure parsers for connection state and SoftEther table output.
- `linux-client-gui/sentry/lease.py` — backend-independent validation of untrusted IPv4 leases, relay/subnet overlap, and bounded lease lifetime.
- `linux-client-gui/sentry/dhcp_packet.py` — bounded DHCPv4 BOOTP packet encoder/parser for the Sentry adapter client.
- `linux-client-gui/sentry/dhcp_client.py` — injected-socket DHCPv4 acquire/renew/rebind/release protocol, bound to one selected interface.
- `linux-client-gui/sentry/dhcp_address.py` — journaled application, verification, release, and recovery of the exact IPv4 address owned by a DHCP lease.
- `linux-client-gui/sentry/dhcp_lifecycle.py` — injected-clock lease renewal/rebind/expiry supervisor for the installed Sentry event loop.
- `linux-client-gui/sentry/network_session.py` — service-owned start/poll/stop/recovery boundary composing one DHCP lease lifecycle, exact address journal, and optional route/DNS configuration owner.
- `linux-client-gui/sentry/network_state.py` — read-only Linux interface lookup by SoftEther-reported adapter MAC, plus local IPv4 subnet/route inspection used before DHCP exchanges; optionally excludes only the Sentry-marked split routes on the target VPN link during renewal checks.
- `linux-client-gui/sentry/route_plan.py` — pure, no-side-effect IPv4 relay-pinning and split-default route planning.
- `linux-client-gui/sentry/route_manager.py` — root-owned journaled application and exact cleanup of Sentry-marked IPv4 relay and split-default routes.
- `linux-client-gui/sentry/dns_manager.py` — journaled per-link DNS/domain/default-route settings through systemd-resolved.
- `linux-client-gui/sentry/firewall_policy.py` — pure nftables rule builder for the connected-state policy; it does not execute commands.
- `linux-client-gui/sentry/firewall_preflight.py` — read-only development preflight that refuses known nftables, UFW, firewalld, or iptables state and inspection failures; it does not establish compatibility with every firewall integration.
- `linux-client-gui/sentry/firewall_manager.py` — nftables table/journal lifecycle with preflight, syntax validation, ownership checks, release, and active/inactive/unknown status; fixed apply/release requests are wired through managed Sentry and have client-VM validation. This is not boot lockdown.
- `linux-client-gui/sentry/manual_firewall_preflight.py` — read-only CLI for exercising the known firewall-state preflight in a development VM; it never applies rules.
- `linux-client-gui/sentry/manual_firewall_check.py` — read-only CLI that combines the known-firewall preflight with `nft --check` for a generated connected-state policy; it never applies rules.
- `linux-client-gui/test_firewall_and_disconnect.sh` — interactive client-VM diagnostic that checks connected state, captures disconnect cleanup, reconnects, applies the connected-state test table under a five-minute rollback, tests egress, then disconnects while the table remains active. It is not a boot-lockdown test.
- `linux-client-gui/test_firewall_rollback.sh` — interactive client-VM test that arms a five-minute systemd rollback before applying the connected-state table, waits without manual deletion, and verifies VPN egress afterward.
- `linux-client-gui/test_firewall_coexistence_preflight.sh` — client-VM test that uses an empty temporary nftables table to confirm managed Enable refuses an unvalidated coexistence baseline.
- `linux-client-gui/test_firewall_lab_server.sh` — client-VM test of a temporary connected-lockdown policy against the isolated lab relay at `192.168.77.1:443`; it is separate from the GUI-managed Sentry table.
- `linux-client-gui/test_firewall_backup_reconnect.sh` — rollback-protected client-VM test that drops the primary underlay, checks direct-traffic blocking, pauses for GUI cleanup and reconnection over the backup, then verifies tunnel egress and releases the firewall.
- `linux-client-gui/sentry/manual_firewall_policy.py` — development CLI that renders the policy for `nft --check`; it never applies rules.
- `linux-client-gui/sentry/network_configurator.py` — ordered route/DNS apply and restore composition, with guard retention after failures.
- `linux-client-gui/sentry/manual_dhcp_transport_probe.py` — opt-in development probe with offer-only, full acquire/release, one immediate renewal, and journaled address apply/release modes on one named VPN adapter; it does not change the default route or DNS.
- `linux-client-gui/widgets/activity_log.py` — activity log panel with clear and debug signals.
- `linux-client-gui/widgets/details.py` — server details form and favorite/connect/disconnect signals.
- `linux-client-gui/widgets/server_browser.py` — country/favorites trees, refresh/search/sort controls, latest-catalog and connected-server markers, favorite IP/label columns, and their signals.
- `linux-client-gui/widgets/safety_dashboard.py` — safety status cards and SoftEther service action signals.
- `linux-client-gui/widgets/connection_prompts.py` — certificate, service, stale-server, and connection-error dialogs.
- `linux-client-gui/formatters.py` — pure display formatters for counts, speed, uptime, timestamps, and honest VPN/DHCP/routing status detail.
- `linux-client-gui/storage.py` — per-user JSON persistence for catalog cache and favorites.
- `linux-client-gui/settings_store.py` — typed access to the per-user INI settings file.
- `linux-client-gui/favorites.py` — per-user favorite snapshots, location labels and notes, toggle behavior, and reconciliation with refreshed catalog entries.
- `linux-client-gui/tests/test_catalog.py` — focused unit tests for CSV and HTML catalog parsing.
- `linux-client-gui/tests/test_catalog_view.py` — tests for server sort modes and search matching.
- `linux-client-gui/tests/test_storage.py` — tests for catalog and favorite persistence and malformed-file fallback.
- `linux-client-gui/tests/test_settings_store.py` — tests for per-user INI defaults, type conversion, and persistence.
- `linux-client-gui/tests/test_favorites.py` — tests for favorite toggles, persistence, and retention when catalog refresh omits a server.
- `linux-client-gui/tests/test_state.py` — state-machine phase, operation, and queued-connect transition tests.
- `linux-client-gui/tests/test_sentry_controller.py` — tests for serialized Sentry action dispatch, response routing, and thread cleanup.
- `linux-client-gui/tests/test_process_logging.py` — tests for bounded Sentry process-log rotation and recent-output retention.
- `linux-client-gui/tests/test_sentry_lifecycle.py` — tests for stale socket cleanup and same-user monitor process verification.
- `linux-client-gui/tests/test_monitor_requests.py` — tests for Sentry API validation, message bounds, same-user checks, and action-lock responses.
- `linux-client-gui/tests/test_system_service.py` — tests for managed Sentry authorization, recovery failure, and DHCP/address cleanup on shutdown.
- `linux-client-gui/tests/test_systemd_unit.py` — checks the managed service unit's SoftEther executable search path and narrowly scoped network capabilities.
- `linux-client-gui/tests/test_monitor_connect.py` — tests for Sentry VPN profile setup, certificate probing, service control, disconnect, batch result handling, and read-only IPv4/IPv6 route diagnostics.
- `linux-client-gui/tests/test_dhclient_address_hook.py` — fake-runner tests for the manual address-only dhclient hook experiment.
- `linux-client-gui/tests/test_lease.py` — tests for strict lease address, prefix, relay, overlap, and lifetime validation.
- `linux-client-gui/tests/test_dhcp_packet.py` — bounded packet encoding/decoding, malformed-option, and deterministic fuzz-style input tests.
- `linux-client-gui/tests/test_dhcp_client.py` — fake-socket tests for interface binding and DHCP acquire, renew, rebind, decline, NAK, and release.
- `linux-client-gui/tests/test_dhcp_address.py` — fake-runner tests for write-ahead journaling, address verification, exact-address release, and recovery.
- `linux-client-gui/tests/test_dhcp_lifecycle.py` — fake-clock tests for T1/T2 scheduling, retry, rebind, NAK, expiry, and cleanup.
- `linux-client-gui/tests/test_network_session.py` — DHCP session ownership, startup recovery, lease state, network configuration, guard retention, and cleanup tests.
- `linux-client-gui/tests/test_network_state.py` — exact MAC-to-interface matching and fail-closed IPv4 snapshot parsing tests.
- `linux-client-gui/tests/test_route_plan.py` — validates route plan inputs and shape without applying routes.
- `linux-client-gui/tests/test_firewall_policy.py` — validates connected-lockdown policy inputs and rendered default-drop rules without applying them.
- `linux-client-gui/tests/test_firewall_preflight.py` — tests fail-closed detection of known firewall state without changing rules.
- `linux-client-gui/tests/test_firewall_manager.py` — fake-runner tests for nftables apply preparation, journal recovery, active/inactive/unknown read-only status, ownership verification, and explicit release; no live firewall changes.
- `linux-client-gui/tests/test_manual_firewall_preflight.py` — checks the read-only preflight CLI's success and refusal messages.
- `linux-client-gui/tests/test_manual_firewall_check.py` — checks combined firewall preflight and nft syntax validation without applying rules.
- `linux-client-gui/tests/test_manual_firewall_policy.py` — checks that the development CLI renders policy text to stdout without applying it.
- `linux-client-gui/tests/test_route_manager.py` — fake-runner route journaling, pre-existing route refusal, rollback, and exact ownership checks.
- `linux-client-gui/tests/test_dns_manager.py` — fake-resolved DNS capture, apply, verification, and restoration checks.
- `linux-client-gui/tests/test_network_configurator.py` — route/DNS order, rollback, and missing-lease-option checks.
- `linux-client-gui/tests/test_manual_dhcp_transport_probe.py` — read-only local address/route snapshot parsing tests for the manual transport probe.
- `linux-client-gui/tests/test_vpncmd_parsers.py` — tests for SoftEther output parsing using redacted user-provided fixtures.
- `linux-client-gui/tests/fixtures/` — small SoftEther output excerpts used by parser tests; provenance and omissions are documented in its README.
- `linux-client-gui/requirements-dev.txt` and `linux-client-gui/pyproject.toml` — GUI test/lint/type-check dependencies and tool configuration.
- `linux-client-gui/install_preview.sh` — interactive Linux Mint/Debian source-preview setup helper; creates a local test venv and launches the GUI, without installing SoftEther or managed Sentry.
- `linux-client-gui/tests/test_activity_log_widget.py` — offscreen widget smoke test for log panel action signals.
- `linux-client-gui/tests/test_details_widget.py` — offscreen widget test for the detail fields and action signals.
- `linux-client-gui/tests/test_server_browser_widget.py` — offscreen widget test for browser controls and tree setup.
- `linux-client-gui/tests/test_app_icon.py` — checks that the square app icon asset loads.
- `linux-client-gui/tests/test_safety_dashboard_widget.py` — offscreen widget test for safety cards and service action signals.
- `linux-client-gui/tests/test_connection_prompts.py` — certificate prompt approval and validation tests.
- `linux-client-gui/tests/test_formatters.py` — unit tests for the extracted display formatters.
- `linux-client-gui/tests/test_single_instance.py` — tests for single-instance activation and restart behavior. Local socket tests may be skipped by restricted sandboxes.
- `linux-client-gui/requirements.txt` — Python runtime dependencies for the preview.
- `linux-client-gui/settings.ini.example` — documented example of supported per-user settings. Runtime settings and data are stored outside the source/install folder using Qt/XDG per-user locations.
- `linux-client-gui/sentry/client.py` — GUI-side heartbeat/action client for the local Sentry socket.
- `linux-client-gui/sentry/protocol.py` — protocol version, socket path, and message framing helpers. Coordinate any protocol change with the monitor and GUI client.
- `linux-client-gui/sentry/system_service.py` — draft root-owned system Sentry entry point, group-based peer authorization, managed DHCP plus route/DNS owners, root-owned journals, and orderly shutdown cleanup. It is not installed or enabled by the preview.
- `linux-client-gui/systemd/softether-sentry.service` — draft systemd unit and sandbox profile for managed Sentry. Installation/package behavior is not implemented.
- `linux-client-gui/sentry/monitor.py` — development Sentry monitor, request validation, SoftEther service/profile actions, VPN status checks, and optional injected DHCP session actions/status polling.
- `linux-client-gui/sentry/process_logging.py` — rotating per-user Sentry process-output logger used for stdout and stderr.
- `linux-client-gui/sentry/lifecycle.py` — same-user stale/obsolete monitor and socket cleanup with exact process/script/socket verification.
- `linux-client-gui/sentry/dhclient_address_hook.py` — isolated, manual ISC dhclient hook experiment for applying/removing an IPv4 address on `vpn_vpngate`; not wired into the GUI or Sentry monitor.
- `linux-client-gui/sentry/README.md` — Sentry-specific design and limitations.

## Relevant existing SoftEther components

- `src/vpnclient/` — existing Linux VPN Client service.
- `src/vpncmd/` — existing command-line client management utility used by the prototype.
- `src/Cedar/Client.h` — client-management API reference for future integration work.
- `src/vpncmgr/` — existing Windows Client Manager code; Windows is a later phase.

Prefer existing SoftEther components and documented management APIs. Sentry must use a fixed, validated set of operations; it must not accept arbitrary commands from the GUI. Do not store administrator passwords or run the GUI as root.

## Network and safety constraints

- VPN Gate catalog presence does not establish endpoint availability or connection success.
- Public VPN relays are untrusted. Keep SoftEther encryption and server certificate verification enabled; describe first-use pinning as trust-on-first-use.
- The app connects the app-managed anonymous VPN Gate profile and exposes a separate fixed VM Lab Debug profile for development. The normal per-user preview does not route traffic or manage firewall rules. Describe firewall protection only when managed Sentry reports its owned table active. Never imply boot-time lockdown or IPv6 tunnel routing. The active connected-state policy blocks forwarded traffic.
- Never flush or disable an existing firewall when working on the future Sentry lockdown design. Detect supported managers and fail clearly if safe coexistence cannot be established.
- Keep settings, favorites and their notes, cache, and logs per-user; do not put runtime data in the install/source directory.

## Git remotes

- `origin` points to `SoftEtherVPN/SoftEtherVPN` (upstream).
- `myfork` points to `chronomicron/SoftEtherVPN` (the user's fork).
- Never push to `origin`. Push to `myfork` only when the user asks. Fetching from `origin` is okay when requested; integrate upstream changes locally and report conflicts clearly.
