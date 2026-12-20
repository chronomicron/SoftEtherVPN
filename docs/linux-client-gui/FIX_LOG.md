# Linux Client GUI Fix Log

This is a user-facing record of notable fixes and behavior changes. It is not a substitute for Git history. The current implementation details are in the [GUI README](../../linux-client-gui/README.md); future work is tracked in the [roadmap](ROADMAP.md).

## 2026-12-20 — Sentry connection and diagnostics update

- Added persistent, per-user debug logging controls and activity log storage. Debug output includes GUI actions, Sentry protocol activity, SoftEther command results, and VPN Gate connection probe timing; credential-shaped command arguments are redacted.
- Added current SoftEther Client and app-managed VPN Gate connection state checks to the safety dashboard and heartbeat. A connected SoftEther session is shown as unverified because system routing and DNS are not verified.
- Batched VPN Gate account setup and connection through one `vpncmd` input file so the development flow can authorize the operation in one privileged invocation.
- Added VPN Gate server-page lookup for each server's SoftEther TCP port, retaining the CSV as the main catalog. Connection details show the port when available; otherwise Sentry checks the common ports.
- Hardened page parsing against changing VPN Gate table markup and improved error messages to identify whether the listed port or common ports failed.
- Kept VPN Gate certificate verification enabled. First use requires explicit fingerprint review and pinning; a changed certificate is surfaced for user review.
- Confirmed from the user-provided connection log that a session can reach `Connection Completed (Session Established)` and that the selected TCP port, encryption, and Sentry state are reported.
- Confirmed from the user-provided stop log that `AccountDisconnect` and `vpnclient stop` complete and Sentry reports the client service stopped.

## Current known limitations

- The GUI does not configure or verify system-wide routes, DNS, or traffic egress.
- No firewall rules or kill switch are implemented; a running Sentry monitor is not a protection guarantee.
- Sentry is still a per-user development process, not the planned systemd-managed installed service with persistent scoped authorization.
- VPN Gate entries can be stale or unavailable. A CSV listing is not an endpoint check; a completed VPN session does not prove that regular system traffic uses the tunnel.
- Certificate pinning is trust-on-first-use. It records the certificate the user approved but does not independently verify the first certificate's identity.
