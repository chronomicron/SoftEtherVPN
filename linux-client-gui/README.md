# Linux Client GUI Preview

This is a Linux SoftEther VPN GUI prototype. It fetches the VPN Gate CSV catalog and displays servers in an expandable country-to-server tree. Its Sentry companion exchanges local heartbeats and accepts fixed requests to manage the SoftEther VPN Client and make a default anonymous VPN Gate connection. Managed Sentry owns journaled IPv4 routes and VPN-link DNS. Host checks confirmed route selection, DNS, public IPv4 egress, and Radiko playback. A two-VM Linux Mint lab also verified a controlled SoftEther server/client connection, SecureNAT DHCP and traffic, managed Sentry operation after reboot, public VPN routing, and cleanup when the client service is stopped. Broader failure recovery and target-system validation remain. IPv6 routing and boot-time lockdown are not implemented. The managed service now has an opt-in connected-state firewall control, which still needs a live GUI-to-Sentry VM test.

Firewall development includes an opt-in connected-state nftables policy
through managed Sentry. The safety card can request Enable and Release after
confirmation. Enable requires Sentry to verify the active VPN, lease, route,
DNS, account, relay, and interface state, and the firewall manager reruns its
known-firewall preflight and nft syntax check. The GUI shows active, inactive,
unknown, or unavailable status. This local input/output policy affects the
whole computer while active, but it is not boot-time lockdown and does not
filter forwarded traffic. The first GUI-to-service VM test passed: tunnel egress
continued while active, an underlay-bound request timed out, and Release
removed the Sentry table. Disconnect-while-active and service-failure recovery
still need VM testing.

Project direction and implementation tracking live in [the GUI design overview](../docs/linux-client-gui/README.md), [the roadmap](../docs/linux-client-gui/ROADMAP.md), and [the fix log](../docs/linux-client-gui/FIX_LOG.md). Repository and file guidance for contributors is in the root [AGENTS.md](../AGENTS.md).

## Run locally

These commands create a development environment for running the source checkout. The future packaged application should run from its installed runtime without requiring the user to create or activate this `.venv`.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

After setup, `./run_gui.sh` launches `main.py` with the project `.venv`
interpreter without requiring manual activation. It accepts and forwards
additional arguments. The GUI uses a per-user single-instance lock. Launching
it again asks the existing window to come forward instead of opening another
window and tray icon.

For a guided GUI-preview setup on Linux Mint, open a terminal in this directory
and run `bash install_preview.sh`. The script creates the local preview
environment, asks before installing `python3-venv` with `sudo` if needed,
installs PySide6 into the preview environment, and launches the GUI. It writes
a setup log under `~/.local/state/softether-gui-preview/setup.log`. It does not
install SoftEther VPN Client or the managed Sentry service and does not change
system networking. Without those local services, use it for the interface and
catalog preview only.

## Run checks

Install the GUI and development dependencies, then run the same checks used by the GUI workflow:

```bash
python -m pip install -r requirements-dev.txt
QT_QPA_PLATFORM=offscreen python -m pytest -q
python -m ruff check .
python -m mypy
```

The `tests/fixtures/` directory contains small SoftEther `vpncmd` output excerpts used by parser tests. The GUI workflow runs the tests and static checks on pushes and pull requests that touch this directory.

The window refreshes the catalog when it opens. Use **Refresh list** to fetch it again. The last valid catalog is cached locally. Favorites are stored locally as well.

The tree shows VPN Gate's reported metrics. A server marked **Listed** is present in the latest catalog; that does not mean the VPN endpoint has been tested or that a connection will succeed. In Favorites, a green check means the server is in the latest catalog, and a gray circle means its saved favorite is not currently listed. The gray state does not mean the endpoint was tested and found down.

## Interface layout

- A high-contrast safety dashboard stays at the top. It shows Sentry health and heartbeat, SoftEther client service state, the app-managed VPN Gate profile state, and firewall status. The per-user preview reports adapter and route diagnostics only. The managed Sentry source acquires the DHCP address, pins the relay through the physical interface, installs IPv4 split-default routes, and configures DNS on the VPN link. A manual development install was live-checked on one host, including an IPv4 route lookup, VPN-link DNS settings, changed public IPv4 egress, and Radiko playback. Failure recovery and broader platform behavior still need testing. IPv6 remains unmanaged and egress is not independently verified by Sentry. Managed Sentry now exposes explicit connected-state firewall Enable and Release actions. This policy affects local input/output for the whole computer and is not installed at boot. The per-user preview does not manage firewall rules.
- The **SoftEther VPN Client** card contains **Start** and **Stop** controls. Stop asks for confirmation because it drops any active VPN connection. These controls start or stop the background client service; they do not connect or disconnect a remote VPN account.
- The resizable main area has the country and server browser on the left, with **Refresh list** at the panel's upper right, plus search, sorting, Countries, and Favorites controls. The Favorites tree shows catalog presence, the currently connected server, each server IP, an editable per-favorite location label, sessions, uptime, speed, and ping. When the label is blank, the first nonempty line of the favorite note appears in that column.
- The dark right panel keeps the favorite and connection actions at the top. Selecting a server fills a consistent labeled form with country, server name, IP, SoftEther TCP port, sessions, uptime, speed, ping, score, catalog presence, logging, and operator. Saved favorites also have an editable personal note in this panel; it auto-saves and stays with the favorite when the catalog omits it.
- A terminal-style activity log spans the bottom. It records catalog refreshes, favorite changes, Sentry status transitions and diagnostics, command results, and button actions.
- The activity log has a **Debug: Off/On** toggle beside **Clear**. Debug mode is saved in the user's INI settings and adds GUI actions, Sentry message/status details, SoftEther command results, and connection probe timing to the log. Credential-shaped command arguments are redacted.
- The current window and application icon use the custom RJ45-plug image at `assets/softether-gui-icon.png`. When a desktop system tray is available, minimizing the window hides it there. Double-clicking the tray icon or choosing **Show SoftEther VPN** restores the window. Choosing **Quit** closes the GUI, while the independently managed Sentry service keeps its own lifecycle. If no system tray is available, the window uses normal minimize behavior.

**Refresh list**, **Add to favorites**, SoftEther service **Start**/**Stop**, and the default VPN Gate **Connect**/**Disconnect** actions are wired through Sentry. Refresh reads the CSV catalog and enriches entries with each relay's SoftEther TCP port from VPN Gate's server page. Connect uses that listed port, falling back to common ports only if port details are unavailable. VPN account/profile commands use the local SoftEther management interface without elevation; the installed development Sentry service controls the client. Connect uses anonymous authentication, encryption, and certificate verification. On first use of a relay, the GUI shows its certificate fingerprint and asks whether to trust and pin it; later certificate changes trigger a warning. This first-use check is trust-on-first-use, not independent identity verification. Treat public relays as untrusted: assume their operators can observe or log destinations and traffic that is not protected end-to-end (such as by HTTPS). The managed Sentry applies IPv4 split-default routes with a physical relay pin and configures DNS on the VPN link. A live host test confirmed the route lookup used `vpn_vpngate`, DNS used the VPN link, public egress was `219.100.37.239`, and Radiko playback worked. The tray menu shows the latest Sentry-reported VPN, IPv4 route, and DNS states separately. On explicit **Disconnect**, Sentry removes its VPN routing and restores ordinary networking. A browser stream may continue or reconnect directly when the connected-state firewall is not enabled. The firewall can be enabled manually after the VPN path is verified, and released through its Sentry-owned control. Sentry does not install or order a firewall policy at boot; after reboot, behavior depends on the system firewall configuration and has not been verified. IPv6 is blocked from direct local egress while the policy is active but is not routed through the VPN. Forwarded traffic is not filtered.

Service management and VPN connection management are separate. Starting an already-running `vpnclient` should report that it is running; it should not stop or kill other SoftEther products. The app manages one VPN Gate profile: when connecting to a different server, Sentry disconnects the previous app-managed profile and reuses it, while keeping the client service running. Other manually configured SoftEther profiles are left alone.

Planned connection actions: **Custom Connect…** will expose custom port, hub, username, and authentication settings. Custom passwords will not be stored in the plain INI file; secure credential storage is a later addition.

For the installed product, authorization should happen during setup: the installer requests administrator approval once, then grants selected local accounts access to a system-managed Sentry through a dedicated group or equivalent policy. Sentry must expose only validated service and connection operations, never arbitrary root commands. It must not store passwords, add broad passwordless sudo rules, or run the GUI as root. The current per-action authorization is a development bridge and does not yet implement the install-time flow.

## Sentry development preview

When the GUI starts in per-user preview mode, it connects to a per-user Unix socket and starts the Sentry monitor process if needed. Startup waits briefly for the monitor socket and reports an early process exit or socket startup failure with the process-log location. Child startup output is captured in that log, including errors before the monitor logger initializes. The SoftEther safety card keeps its detailed output in a compact, read-only area with scrollbars. The safety panel displays Sentry health and heartbeat counts. The socket and JSON protocol are described in [sentry/README.md](sentry/README.md). The managed system service reports IPv4 route, DNS, and Sentry-owned firewall-table status to the safety panel. An inactive Sentry table is reported with a warning that direct traffic may leave outside the VPN. The managed service exposes Enable and Release actions. Enable is available only after the Sentry lease, VPN profile, routes, DNS, relay endpoint, and interfaces pass checks. The manager also runs its known-firewall preflight and `nft --check` before applying. Sentry removes only a table whose root-owned journal and ownership marker match. This remains an opt-in connected-state local input/output policy. It has no boot ordering or catalog bootstrap exception, does not filter forwarded traffic, and has not yet been live-tested through these GUI controls.

## Per-user settings and data

On Linux, the preview writes `settings.ini` through `settings_store.py` under Qt's per-user application config directory (normally `~/.config/SoftEtherVPN/LinuxClientGuiPreview/`). It saves the sort order, search text, selected tab and server, window geometry, and splitter positions there so the view is restored on startup. Favorites, the catalog cache, the last 500 activity log entries, and Sentry process output are stored as separate per-user data files under the app data directory (normally `~/.local/share/SoftEtherVPN/LinuxClientGuiPreview/`). Favorites keep their last saved server details and personal note when a refresh no longer lists them; the details panel then reports **Not in latest list**. Notes are editable for saved favorites and save automatically. Each login therefore has separate settings, favorites, notes, cache, and logs.

`settings.ini.example` shows the supported settings. `paths/data_directory` can override where the catalog cache and favorites are stored; paths beginning with `~` are expanded. The application never stores user data in its install folder.
