# Linux Client GUI Fix Log

This is a user-facing record of notable fixes and behavior changes. It is not a substitute for Git history. The current implementation details are in the [GUI README](../../linux-client-gui/README.md); future work is tracked in the [roadmap](ROADMAP.md).

## 2026-12-20 — Sentry connection and diagnostics update

- Extracted pure display formatters from the main GUI module into `linux-client-gui/formatters.py`; added focused unit tests without changing formatting behavior.
- Extracted the `Server` model, VPN Gate CSV and webpage-port parsers, and catalog fetch helpers from the GUI module into Qt-free `linux-client-gui/catalog.py`; added parser tests while preserving the existing fetch and display flow.
- Moved catalog cache and favorite JSON file I/O into `linux-client-gui/storage.py`; the window still owns the in-memory UI state and refreshes favorite snapshots as before.
- Moved server sorting and field matching into Qt-free `linux-client-gui/catalog_view.py`; the country tree still applies the same sort options and search fields.
- Split the safety dashboard construction out of the main window's UI builder into `_build_safety_panel`, keeping the same card and button wiring while shortening the main layout method.
- Split the server actions and labeled details form into `_build_details_panel`, retaining the existing button callbacks and field labels.
- Split the activity log UI into `_build_activity_log_panel`, preserving the clear/debug controls and persisted log loading.
- Split the country/favorites tree, search, sort, and refresh controls into `_build_server_browser_panel` with their current callbacks and saved-selection behavior intact.
- Preserved the selected server's listed SoftEther TCP port when the GUI starts a stopped client service and resumes the queued connection; the resumed attempt no longer silently falls back to common ports.
- Changed VPN account/profile setup, connect, and disconnect operations to use the unprivileged local SoftEther management interface. Polkit remains for starting and stopping the VPN Client service in this prototype.
- Serialized state-changing Sentry requests so concurrent service/connect/disconnect requests cannot interleave changes to the shared VPN profile.
- Forced a stable `C` locale for SoftEther command output and replaced the batch parser's broad `failed` substring check with explicit error markers and per-command success-marker counts.
- Redirected Sentry process output to a per-user data log so startup tracebacks and monitor diagnostics are retained instead of discarded.
- Bumped the Sentry protocol/socket version so the GUI starts the revised monitor instead of silently reusing an older per-user process; the current socket is `monitor-v12.sock`.
- Added read-only connected-state diagnostics for the VPN interface IPv4 address and system default-route interface; no address, route, or DNS changes are made.
- Added persistent, per-user debug logging controls and activity log storage. Debug output includes GUI actions, Sentry protocol activity, SoftEther command results, and VPN Gate connection probe timing; credential-shaped command arguments are redacted.
- Added current SoftEther Client and app-managed VPN Gate connection state checks to the safety dashboard and heartbeat. A connected SoftEther session is shown as unverified because system routing and DNS are not verified.
- Batched VPN Gate account setup and connection through one `vpncmd` input file. The batch now runs through the unprivileged client management interface.
- Added VPN Gate server-page lookup for each server's SoftEther TCP port, retaining the CSV as the main catalog. Connection details show the port when available; otherwise Sentry checks the common ports.
- Hardened page parsing against changing VPN Gate table markup and improved error messages to identify whether the listed port or common ports failed.
- Kept VPN Gate certificate verification enabled. First use requires explicit fingerprint review and pinning; a changed certificate is surfaced for user review.
- Confirmed from the user-provided connection log that a session can reach `Connection Completed (Session Established)` and that the selected TCP port, encryption, and Sentry state are reported.
- Confirmed that VPN account/profile setup and connection succeed through the unprivileged management path after the service-start authorization.
- Confirmed from the user-provided stop log that `AccountDisconnect` and `vpnclient stop` complete and Sentry reports the client service stopped.
- Recorded the route diagnosis from a connected user session: `vpn_vpngate` existed without an IPv4 address and the system default route remained on `eno1`.
- Confirmed with `nmcli device status` that NetworkManager leaves both SoftEther TAP interfaces unmanaged; Sentry will need an explicit DHCP/network backend rather than assuming NetworkManager configures them.

## Refactor progress — Claude recommendation #7

**Status: In progress; not complete.** The catalog model/parsers and fetch helpers are in `catalog.py`; display formatters, persistence, and sort/search rules are separated into `formatters.py`, `storage.py`, and `catalog_view.py`. The window's UI builder now delegates safety, server browser, details, and activity-log construction to focused methods. The pure catalog, formatting, sorting, and persistence behavior has unit coverage.

The enum-based connection state machine is now in `state.py` and replaces the window's scattered pending-operation, queued-server, connection, and last SoftEther status fields. Its service, connection, and queue transitions have focused unit tests.

Sentry monitor startup, heartbeat ownership, action thread ownership, and request dispatch now live in `sentry_controller.py`; the window keeps the user-facing response and certificate/service dialog decisions.

The controller now validates the action-result envelope and routes service versus VPN Gate results to separate GUI handlers. Malformed action results are surfaced through the existing transport-error path.

The controller now also resumes a queued VPN Gate connection after a successful client-service start, or clears that queued request when startup fails. The selected server and its listed TCP port are retained through the handoff.

The activity log is now an independent `ActivityLogPanel` widget that emits clear and debug-toggle signals. The window connects those signals to its existing log persistence and preference handling.

The server actions and detail form now live in `ServerDetailsPanel`, which emits favorite/connect/disconnect signals. The window supplies the existing action handlers and continues to populate the form.

The catalog search, sort, refresh controls, country/favorites tabs, tree setup, and country/server rendering now live in `ServerBrowserPanel`; it emits signals for user actions and selection changes.

The safety cards and SoftEther service buttons now live in `SafetyDashboard`, which emits start/stop requests to the window.

Remaining work from recommendation #7:

- Replace the scattered connection/service flags in `ServerBrowser` with one explicit connection state machine.
- Move action response interpretation and queued connection flow into `sentry_controller.py` so the window no longer owns Sentry coordination decisions.
- Move the dashboard, server browser, details, and activity log into dedicated widget modules; leave `main.py` primarily responsible for wiring components together.
- Move certificate/service prompt presentation and decisions into a focused dialog component if the GUI flow grows; queued start-then-connect orchestration and all four display panels are extracted.
- Recheck the visible GUI after the remaining structural changes.

## Current known limitations

- Status interpretation still reads SoftEther text output. Locale is fixed and batch results are counted, but saved real-world output fixtures and broader parser coverage remain useful follow-up work.
- The GUI does not configure or verify system-wide routes, DNS, or traffic egress.
- A user connection log confirmed `vpn_vpngate` had no IPv4 address and the system default route remained on `eno1`; SoftEther reported the VPN session established, but ordinary traffic is not routed through the VPN by default.
- No firewall rules or kill switch are implemented; a running Sentry monitor is not a protection guarantee.
- Sentry is still a per-user development process, not the planned systemd-managed installed service with persistent scoped authorization.
- VPN Gate entries can be stale or unavailable. A CSV listing is not an endpoint check; a completed VPN session does not prove that regular system traffic uses the tunnel.
- Certificate pinning is trust-on-first-use. It records the certificate the user approved but does not independently verify the first certificate's identity.
