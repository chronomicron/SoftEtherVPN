# SoftEther VPN Sentry for Linux

SoftEther VPN Sentry is the planned privileged companion service for the Linux Client GUI. It monitors the existing SoftEther VPN Client service and, in a later stage, will own the app's fail-closed firewall policy. It does not implement a VPN protocol or replace `vpnclient`.

Planned Linux names:

- Display name: **SoftEther VPN Sentry**
- Executable: `softether-sentry`
- systemd unit: `softether-sentry.service`
- Package: `softether-sentry`

The current prototype is the first, monitor-only milestone. The GUI starts one per-user monitor process if one is not already listening, then sends a versioned heartbeat over a permission-restricted Unix domain socket. Sentry replies with its own health, GUI heartbeat state, uptime, and heartbeat count. Requests are newline-delimited JSON and limited to `hello`, `heartbeat`, and `get_status`; the server checks the peer UID where Linux supports peer credentials. The socket is placed under `$XDG_RUNTIME_DIR/softether-sentry/monitor.sock` (or a private per-UID temporary directory when no usable runtime directory exists).

This preview reports that SoftEther and VPN state are not monitored, firewall rules are not managed, and protection is not implemented. It must not be treated as a kill switch or as proof of a live VPN connection. It does not modify firewall rules. Later milestones can add validated profile actions, then firewall lock/unlock behavior after the GUI/Sentry boundary and failure handling are proven.

Sentry should be packaged as a companion component with the GUI in this repository, not developed as an unrelated Git repository. The eventual GUI package may depend on the Sentry package and the existing SoftEther VPN Client package.

For a manual monitor-only smoke check, run `python3 monitor.py` from this directory in one terminal. The GUI will connect automatically. The monitor can be stopped with Ctrl+C; the GUI then shows Sentry as unavailable. The GUI also starts the monitor automatically when it is absent.
