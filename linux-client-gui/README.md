# Linux Client GUI Preview

This is a Linux SoftEther VPN GUI prototype. It fetches the VPN Gate CSV catalog and displays servers in an expandable country-to-server tree. Its Sentry companion exchanges local heartbeats and accepts fixed requests to manage the SoftEther VPN Client and make a default anonymous VPN Gate connection. Managed Sentry owns journaled IPv4 routes and VPN-link DNS. Host checks confirmed route selection, DNS, public IPv4 egress, and Radiko playback. A two-VM Linux Mint lab also verified a controlled SoftEther server/client connection, SecureNAT DHCP and traffic, managed Sentry operation after reboot, public VPN routing, and cleanup when the client service is stopped. The fixed **VM Lab Debug** actions were tested through the GUI and Sentry in the client VM. A static IPv6 route across that lab tunnel reached an isolated namespace, but Sentry did not configure the IPv6 address or route. Public IPv6 egress and production IPv6 routing remain unverified or unimplemented. The connected-state firewall has passed client-VM checks for direct underlay blocking, forwarding drop, Stop/Disconnect, Sentry restart, and external VPN loss. Packet capture found no traffic to one tested IPv4 destination during tunnel loss. Firewall-manager coexistence and broad IPv6 behavior remain unverified. Boot-time lockdown is not implemented. Both lab guests recently showed RCU stalls during boot, with the server also needing one root-filesystem repair; the cause is unknown.

Firewall development includes an opt-in connected-state nftables policy
through managed Sentry. The safety card can request Enable and Release after
confirmation. Enable requires Sentry to verify the active VPN, lease, route,
DNS, account, relay, and interface state, and the firewall manager reruns its
known-firewall preflight and nft syntax check. The GUI shows active, inactive,
unknown, or unavailable status. This local input/output policy affects the
whole computer while active. It drops all forwarded traffic, which may
interrupt network sharing, containers, and routed virtual machines. It is not
boot-time lockdown. The first GUI-to-service VM test passed: tunnel egress
continued while active, an underlay-bound request timed out, and Release
removed the Sentry table. The client VM also verified that a routed namespace
flow is blocked while the Sentry firewall is active and works again after
Release. One client-VM Sentry crash/restart test confirmed the table remained
active and direct underlay traffic stayed blocked. Further failure and
coexistence cases remain to be tested.

Project direction and implementation tracking live in [the GUI design overview](../docs/linux-client-gui/README.md), [the roadmap](../docs/linux-client-gui/ROADMAP.md), and [the fix log](../docs/linux-client-gui/FIX_LOG.md). Repository and file guidance for contributors is in the root [AGENTS.md](../AGENTS.md).

## Run locally

These commands create a development environment for running the source checkout. The future packaged application should run from its installed runtime without requiring the user to create or activate this `.venv`.

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
./run_gui.sh
```

`run_gui.sh` launches `main.py` with the project `.venv` interpreter without
requiring manual activation. It refreshes and compiles the translation
catalogs first, then accepts and forwards additional arguments. At startup it
checks for a GUI from this checkout and a protocol mismatch with the installed
system Sentry. It also verifies that the service uses the `softether-sentry`
control group and restart limit and that the runtime directory is
group-accessible. It asks once before stopping an existing GUI and updating,
repairing service settings, or restarting Sentry as needed. The repair clears
a stale systemd failed-start limit, sets the socket group, and caps repeated
startup failures. After a restart, the launcher waits up to ten seconds for
the Sentry API socket before reporting a startup error. The old GUI gets a brief termination period, then is
force-stopped if still running. Unsaved GUI edits may be lost. Sentry is
restarted through systemd so its shutdown cleanup runs. The GUI also uses a
per-user single-instance lock, so launching it without a stale instance brings
the existing window forward instead of opening another window and tray icon.
If the current login session has not picked up the user's `softether-sentry`
group membership, the launcher re-executes itself through `sg` when available.
The **Application** menu provides **Restart GUI**, which closes the active
instance cleanly and launches one fresh instance. If Sentry socket access is
denied, the launcher offers to install a systemd group override and restart
Sentry. A GUI restart by itself does not change Sentry firewall or VPN state.

The top **Language** menu selects the system language, English, French, or
Japanese. The selection is saved in the per-user `settings.ini` file and takes
effect after restarting the GUI. After changing it, choose **Restart now** to
close and relaunch the GUI, or **Cancel** to apply the choice on a later
restart. Editable Qt Linguist catalogs and translator
instructions are in [`translations/`](translations/). `run_gui.sh` refreshes
the `.ts` catalogs and compiles available translations before launch.

The **About** menu includes project and GUI-development information, the
project's Apache License 2.0 text, and **Check for Updates**. The update check
queries the latest published GitHub release metadata for the official
SoftEtherVPN repository and the `chronomicron/SoftEtherVPN` GUI development
fork. It opens release links for review and does not download or install
updates. Automatic updates are not available. This protects the installed
Sentry service and SoftEther Client from being replaced by unverified source
files; a future updater needs versioned, verified release artifacts and an
explicit installation flow.

SoftEther VPN's official project history describes its origins in Daiyuu
Nobori's research at the University of Tsukuba. This Linux GUI is an
independent community-developed companion and is not an official SoftEther
VPN Project application. The repository license is Apache License 2.0, not
MIT. The **License** menu displays the repository's license text.

Buttons, menus, status cards, search and sorting controls, favorite fields,
and activity-log actions include short hover tooltips. Tooltip text is part of
the Qt Linguist catalogs and follows the selected GUI language where a
translation is available.

For a guided GUI-preview setup on Linux Mint, open a terminal in this directory
and run `bash install_preview.sh`. The script creates the local preview
environment, asks before installing `python3-venv` with `sudo` if needed,
installs PySide6 into the preview environment, and launches the GUI. It writes
a setup log under `~/.local/state/softether-gui-preview/setup.log`. It does not
install SoftEther VPN Client or the managed Sentry service and does not change
system networking. Without those local services, use it for the interface and
catalog preview only.

## Experimental install bundle

The repository includes an experimental x86-64 tarball for Debian, Ubuntu,
and Linux Mint. It installs the GUI and managed Sentry. It does not include
SoftEther VPN Client, and it still exposes the developer VM Lab Debug controls.
Use it for installation testing in a disposable VM or laptop setup.

Download [`softether-gui-prototype-linux-amd64.tar.gz`](dist/softether-gui-prototype-linux-amd64.tar.gz)
from the branch containing this prototype. In a terminal, run these commands
from the directory where the browser saved the archive:

```bash
tar -xzf softether-gui-prototype-linux-amd64.tar.gz
cd softether-gui-prototype
chmod +x install.sh uninstall.sh
./install.sh
```

The archive already marks both scripts executable. The `chmod` command is a
safe fallback if the download or extraction tool did not preserve those bits.
The installer checks for required system and SoftEther Client components before
changing anything. When a prerequisite is missing, it explains what is needed,
opens the official SoftEther download page when appropriate, and waits while
the user installs it. It then sets up the application environment and prints
the remaining steps. Details and removal instructions are in
[`bundle/README.md`](bundle/README.md).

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
- The main area has the country and server browser on the left, with **Refresh list** at the panel's upper right, plus search, sorting, Countries, and Favorites controls. The browser and details panels can scroll independently when the activity log is enlarged. Both server trees use an explicit dark slate palette with readable light text rather than inheriting a potentially low-contrast desktop theme. The sort selector supports ascending and descending order. Selecting a different sort uses its usual default direction, the adjacent direction button reverses it, and choosing the active sort option again also reverses it. The Favorites tree shows catalog presence, the currently connected server, each server IP, an editable per-favorite location label, sessions, uptime, speed, and ping. When the label is blank, the first nonempty line of the favorite note appears in that column.
- The dark right panel keeps the favorite and connection actions at the top. Selecting a server fills a consistent labeled form with country, server name, IP, SoftEther TCP port, sessions, uptime, speed, ping, score, catalog presence, logging, and operator. Saved favorites also have an editable personal note in this panel; it auto-saves and stays with the favorite when the catalog omits it.
- A terminal-style activity log spans the bottom. Drag the thicker horizontal divider above it to give the log more or less space. The vertical divider between the browser and details panel is also draggable. Both positions are saved per user. The log records catalog refreshes, favorite changes, Sentry status transitions and diagnostics, command results, and button actions.
- The activity log has a **Debug: Off/On** toggle beside **Clear**. Debug mode is saved in the user's INI settings and adds GUI actions, Sentry message/status details, SoftEther command results, and connection probe timing to the log. Credential-shaped command arguments are redacted.
- The **VM Lab Debug** menu reports and controls only the pre-created `lab-ipv6` SoftEther account at `192.168.77.1:443`, hub `IPV6LAB`, adapter `lab6`. It is a development-only connection to the isolated VM network, not VPN Gate browsing or a public-server mode. Sentry checks those fixed account settings before connecting and refuses to connect while another SoftEther profile is active. It does not create the account, store credentials, or change routes, DNS, or firewall rules. It uses the lab account's existing certificate settings. Manually added test routes remain the user's responsibility on disconnect.
- **IPv6 lab result:** with the fixed lab profile connected, the client VM manually assigned `fd77:77::2/64` to `vpn_lab6` and routed `fd88:88::/64` through `fd77:77::1`. It received 3/3 pings from an isolated namespace at `fd88:88::2`, with TTL 63. The temporary route and address were removed afterward. This confirms static IPv6 transport through one lab router. It does not demonstrate production IPv6 routing, automatic address setup, firewall protection, or public IPv6 access. The server VM's public `curl -6` test failed.
- The current window and application icon use the custom RJ45-plug image at `assets/softether-gui-icon.png`. When a desktop system tray is available, minimizing the window hides it there. Double-clicking the tray icon or choosing **Show SoftEther VPN** restores the window. Choosing **Quit** closes the GUI, while the independently managed Sentry service keeps its own lifecycle. If no system tray is available, the window uses normal minimize behavior.

**Refresh list**, **Add to favorites**, SoftEther service **Start**/**Stop**, the default VPN Gate **Connect**/**Disconnect**, and the fixed VM lab debug actions are wired through Sentry. The lab actions use the already-configured `lab-ipv6` account only. Lab debug does not acquire DHCP or modify routes, DNS, or firewall state. Refresh reads the CSV catalog and enriches entries with each relay's SoftEther TCP port from VPN Gate's server page. Connect uses that listed port, falling back to common ports only if port details are unavailable. VPN account/profile commands use the local SoftEther management interface without elevation; the installed development Sentry service controls the client. Connect uses anonymous authentication, encryption, and certificate verification. On first use of a relay, the GUI shows its certificate fingerprint and asks whether to trust and pin it; later certificate changes trigger a warning. This first-use check is trust-on-first-use, not independent identity verification. Treat public relays as untrusted: assume their operators can observe or log destinations and traffic that is not protected end-to-end (such as by HTTPS). The managed Sentry applies IPv4 split-default routes with a physical relay pin and configures DNS on the VPN link. A live host test confirmed the route lookup used `vpn_vpngate`, DNS used the VPN link, public egress was `219.100.37.239`, and Radiko playback worked. The tray menu shows the latest Sentry-reported VPN, IPv4 route, and DNS states separately. On explicit **Disconnect**, Sentry removes its VPN routing and restores ordinary networking. A browser stream may continue or reconnect directly when the connected-state firewall is not enabled. The firewall can be enabled manually after the VPN path is verified, and released through its Sentry-owned control. The safety dashboard also has an opt-in setting to enable it automatically after Sentry verifies VPN, DHCP, routes, and DNS. If the VPN drops while the firewall is active, the GUI offers reconnect, firewall release, or keeping protection active. Reconnect clears stale VPN route/DNS state and reconnects the last VPN Gate server while retaining the firewall. Sentry does not install or order a firewall policy at boot; after reboot, behavior depends on the system firewall configuration and has not been verified. IPv6 is blocked from direct local egress while the policy is active but is not routed through the VPN. Forwarded traffic is dropped while the policy is active, which can interrupt network sharing, containers, and routed virtual machines.

Service management and VPN connection management are separate. Starting an already-running `vpnclient` should report that it is running; it should not stop or kill other SoftEther products. The app manages one VPN Gate profile: when connecting to a different server, Sentry disconnects the previous app-managed profile and reuses it, while keeping the client service running. Other manually configured SoftEther profiles are left alone.

Planned connection actions: **Custom Connect…** will expose custom port, hub, username, and authentication settings. Custom passwords will not be stored in the plain INI file; secure credential storage is a later addition.

For the installed product, authorization should happen during setup: the installer requests administrator approval once, then grants selected local accounts access to a system-managed Sentry through a dedicated group or equivalent policy. Sentry must expose only validated service and connection operations, never arbitrary root commands. It must not store passwords, add broad passwordless sudo rules, or run the GUI as root. The current per-action authorization is a development bridge and does not yet implement the install-time flow.

## Sentry development preview

When the GUI starts in per-user preview mode, it connects to a per-user Unix socket and starts the Sentry monitor process if needed. Startup waits briefly for the monitor socket and reports an early process exit or socket startup failure with the process-log location. Child startup output is captured in that log, including errors before the monitor logger initializes. The SoftEther safety card keeps its detailed output in a compact, read-only area with scrollbars. The safety panel displays Sentry health and heartbeat counts. The socket and JSON protocol are described in [sentry/README.md](sentry/README.md). The managed system service reports IPv4 route, DNS, and Sentry-owned firewall-table status to the safety panel. An inactive Sentry table is reported with a warning that direct traffic may leave outside the VPN. The managed service exposes Enable, Repair, Release, and **Shutdown & Clean Up** and **Shutdown VPN & Sentry** actions. Shutdown disconnects the app-managed VPN, restores Sentry-journaled address/routes/DNS, stops the SoftEther VPN Client, removes project-labeled Sentry firewall tables, asks the managed Sentry service to exit after it confirms cleanup, and closes the GUI. The service performs its orderly shutdown cleanup through systemd, avoiding a separate privileged stop command and its second authorization prompt. The window close button follows the same flow when managed Sentry is installed. It preserves unrelated firewall tables and services. If network restoration cannot be verified, cleanup keeps the firewall in place and reports the incomplete step. Enable is available only after the Sentry lease, VPN profile, routes, DNS, relay endpoint, and interfaces pass checks. The manager adds only its own `inet softether_sentry` table, leaves unrelated nftables and iptables rules unchanged, refuses active UFW/firewalld managers, and runs `nft --check` before applying. Other firewall rules may still block traffic. New table comments carry `owner=SoftEtherVPN-GUI; component=Sentry; instance=<random-id>`. Repair can reset all orphaned `inet` tables with the exact project owner label, including tables left by older GUI instances, while leaving unrelated tables untouched. If the VPN path is verified, Repair applies a fresh policy after cleanup. Otherwise it only removes the orphaned labeled tables and reports that protection is inactive. It can also restore a journaled missing table after verifying the VPN path. Release removes only a table matching Sentry's ownership journal. Active status requires the root-owned journal, ownership marker, and canonical live-rule fingerprint to match. This remains an opt-in connected-state policy. It filters local input/output and drops all forwarded traffic, which may interrupt network sharing, containers, and routed virtual machines. It has no boot ordering or catalog bootstrap exception.

## Per-user settings and data

On Linux, the preview writes `settings.ini` through `settings_store.py` under Qt's per-user application config directory (normally `~/.config/SoftEtherVPN/LinuxClientGuiPreview/`). It saves the sort field and direction, search text, selected tab and server, window geometry, and splitter positions there so the view is restored on startup. Favorites, the catalog cache, the last 500 activity log entries, and Sentry process output are stored as separate per-user data files under the app data directory (normally `~/.local/share/SoftEtherVPN/LinuxClientGuiPreview/`). Favorites keep their last saved server details and personal note when a refresh no longer lists them; the details panel then reports **Not in latest list**. Notes are editable for saved favorites and save automatically. Each login therefore has separate settings, favorites, notes, cache, and logs.

`settings.ini.example` shows the supported settings. `paths/data_directory` can override where the catalog cache and favorites are stored; paths beginning with `~` are expanded. The application never stores user data in its install folder.
