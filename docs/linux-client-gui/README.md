# SoftEther VPN Linux Client GUI

For what runs today, see the [prototype usage guide](../../linux-client-gui/README.md). Planned milestones are in the [roadmap](ROADMAP.md), the installed service boundary is described in the [Sentry design](SENTRY_DESIGN.md), implemented fixes are in the [fix log](FIX_LOG.md), and the current session status is in the [handoff](HANDOFF.md).

## Status

This document captures the product and architecture for a Linux-first SoftEther VPN client GUI. The prototype in [`linux-client-gui/`](../../linux-client-gui/) browses VPN Gate and has Sentry controls for the client service and default anonymous VPN Gate connection. Managed Sentry applies journaled IPv4 routes and DNS and verifies route selection. Live host checks confirmed VPN route selection, VPN-link DNS, public IPv4 egress, and Radiko playback. A two-VM Linux Mint lab verified a controlled SoftEther server/client connection, DHCP and traffic through SecureNAT, a GUI-connected IPv6 lab route between isolated namespaces, and firewall policy behavior. The client VM passed both a temporary isolated-server firewall probe and a packet-capture check with the GUI-managed firewall active during VPN loss. These tests covered specific IPv4 paths on a clean VM baseline. Independent DNS query-path verification, DHCP T2/rebind and expiry, firewall coexistence with active managers, broader IPv6 leak checks, and boot-time firewall lockdown remain outstanding. Both lab VMs recently showed kernel RCU stalls during boot, with the server also requiring one root-filesystem repair. Their cause is undetermined. Decisions still open are listed at the end.

## Goal

Make the SoftEther VPN Client straightforward to use on Linux without requiring users to learn terminal commands, switches, virtual adapters, routes, or firewall syntax. The first release should make it easy to browse public VPN Gate servers by country, save favorites, connect, understand the current network-safety state, and recover clearly when a connection fails.

A key use case is connecting to a Japanese VPN Gate relay from abroad to listen to Japanese radio. The app should also support connecting to other remote SoftEther VPN servers through user-created profiles.

## Product principles

- Make the safe/current state obvious at all times.
- Keep the interface practical and easy to operate; visual decoration is secondary.
- Do not require terminal use for normal installation or connection management.
- Reuse SoftEther's existing client service and management code. Do not reimplement its VPN protocol.
- Keep the GUI unprivileged. Put firewall and other privileged work in Sentry.
- Fail closed while protection is active: loss of the GUI or VPN must not silently restore ordinary internet access.
- Preserve existing system firewall configuration. Never flush or disable a firewall that the user already has.

## Initial platform and toolkit

The first implementation and deployment target is Linux. The working GUI recommendation is Python 3 with PySide6 (Qt Widgets), so the same interface can potentially be carried to Windows and macOS later. Those platforms are future phases after Linux is stable; each will need its own Sentry and installer integration.

The GUI should support keyboard operation, screen readers, scalable text, clear focus, and text labels in addition to color indicators. Qt has accessibility support for Windows, macOS, and Linux assistive technologies, but the application still needs to expose meaningful labels and state changes.

## Architecture

```text
Python / PySide6 GUI (unprivileged)
        │ narrow, versioned local API
        ▼
Sentry (Linux system service; privileged operations only)
   ├── SoftEther client service and account management
   ├── VPN link, route, DNS, and health verification
   └── Sentry-owned firewall rules
        │ existing SoftEther management interface
        ▼
SoftEther VPN Client service (vpnclient)
```

The privileged companion is named **SoftEther VPN Sentry**. On Linux, its planned executable and systemd unit names are `softether-sentry` and `softether-sentry.service`. It is a companion to the existing SoftEther VPN Client, not a new VPN engine. The GUI and Sentry remain sibling components in this repository and local branch.

Sentry should be developed in stages. The local prototype verifies GUI heartbeats, controls the SoftEther client service, and makes an initial VPN Gate anonymous connection using fixed validated parameters. Managed Sentry includes an IPv4 route and DNS stage. Route selection, VPN-link DNS, and public IPv4 egress have been observed on the host and in the client VM. The disposable VM lab has also demonstrated static IPv6 forwarding, with address and route configuration done manually outside Sentry. Continue failure and lifecycle validation before production packaging. Add boot-time firewall lockdown only after connection status, network routing, DNS, IPv6 policy, and service lifecycle are verified.

### SoftEther integration

Linux already builds and installs the `vpnclient` background service and `vpncmd`. The `vpncmd` utility can manage accounts, connect or disconnect them, and report status. It is a practical way to prototype the workflow.

For a robust application, Sentry should use SoftEther's existing C client-management API to communicate with the running service and return structured status. This avoids parsing localized terminal output and avoids exposing credentials in command-line arguments. This is glue around the existing client, not a rewrite of it.

Relevant code in this repository:

- [Linux VPN Client service target](../../src/vpnclient/CMakeLists.txt)
- [Command-line management utility](../../src/vpncmd/CMakeLists.txt)
- [Client RPC management API](../../src/Cedar/Client.h)
- [Windows-only Client Manager target](../../src/vpncmgr/CMakeLists.txt)

### GUI-to-Sentry boundary

The GUI treats Sentry as the source of truth. It may request actions such as connecting a selected profile, refreshing status, or explicitly releasing protection. It cannot declare a tunnel valid or open the firewall by itself.

The local API should be small, versioned, authenticated/authorized, and strictly validate every request. It needs timeouts, explicit errors, and recovery after either process restarts. The initial installed transport is a group-restricted Unix socket under `/run`, with peer-credential checks and a dedicated `softether-sentry` group; D-Bus remains an option if per-action Polkit authorization becomes necessary. The installer should request administrator authorization once, then grant only selected local users permission to call the fixed service actions. Sentry must never store an administrator password, run arbitrary commands from the GUI, or require the GUI to run as root. A lost GUI connection must never open traffic; Sentry retains the last safe firewall state while the GUI reconnects and resynchronizes.

The safety dashboard's SoftEther Client card contains Start and Stop controls. These manage the `vpnclient` background service. The separate Connect and Disconnect actions manage a remote VPN account. Stopping the client service warns that any active VPN connection will drop.

The Linux GUI preview uses Qt Linguist catalogs for app-authored interface
text. Its Language menu offers system language, English, French, and Japanese,
with the selected language stored in the per-user INI and applied on the next
launch. After a selection, the GUI offers **Restart now** or **Cancel**.
Restart now closes and relaunches the GUI without stopping SoftEther Client or
Sentry. The current Japanese catalog covers all extracted interface strings.
French is a partial first pass and unfinished entries use the English source
text. Server-provided values and raw protocol output remain as received. The
catalog workflow is documented in
[`linux-client-gui/translations/README.md`](../../linux-client-gui/translations/README.md).
Translated quick-reference guides are a later roadmap item.

The client daemon and remote VPN sessions are separate layers. Start is idempotent and reports an already-running daemon rather than stopping it or killing processes. The prototype manages one app-owned VPN Gate account, disconnecting and reusing that account when the selected server changes. It leaves unrelated SoftEther profiles and VPN Server or VPN Bridge services alone.

The primary **Connect** action uses the selected VPN Gate server with simple defaults: its SoftEther TCP port from the server page, virtual hub `VPNGATE`, username `vpn`, and anonymous authentication. If the page lookup is unavailable, the client tries common SoftEther ports. A first-use dialog shows the relay's certificate fingerprint and asks whether to trust and pin it; a later certificate change requires a new explicit decision. This is trust-on-first-use because neither catalog source publishes certificate fingerprints, and the relay operator must be assumed able to observe traffic. A separate **Custom Connect…** action should let users override the port and supply custom hub, username, and authentication details for servers that need them. Custom passwords must not be written to the ordinary INI settings file; keep them session-only until an OS credential store is integrated. The connection flow reports progress and distinguishes a stopped client service from an unreachable server, with direct actions to start the service or refresh the catalog.

Sentry should run independently of the GUI under systemd, monitor the SoftEther connection and GUI heartbeat, own its firewall state, and notify the desktop if the VPN or GUI becomes unavailable. The GUI may minimize or close without stopping Sentry or removing the lock.

## Protection and kill-switch behavior

The kill switch is a system-wide firewall policy, not just a route setting or GUI indicator. When protection is active, Sentry applies the lock before attempting a VPN connection. Ordinary outbound traffic, including direct DNS, remains blocked. Only traffic needed to establish and maintain the selected VPN connection and essential local network setup is allowed outside the tunnel.

Sentry opens ordinary internet traffic only after independently verifying that:

1. The SoftEther client account is established.
2. The virtual network adapter is ready.
3. Addresses, routes, and DNS are configured for the tunnel.
4. Internet traffic is actually passing through the VPN.

The intended states are:

| State | What the user sees | Network behavior |
| --- | --- | --- |
| Protection off | Internet unprotected | Existing normal system policy applies. |
| Locked / connecting | “Lockdown on. VPN not connected. Internet blocked.” | Direct internet is blocked; only the VPN connection/bootstrap traffic is allowed. |
| Protected | “VPN connected. Internet protected through [server].” | Internet traffic is routed through the VPN; the VPN endpoint remains reachable outside the tunnel. |
| VPN or GUI lost | “VPN unavailable. Internet blocked.” | Sentry keeps the lock active and may retry the connection. |
| Protection released | “Protection released. Internet is unprotected.” | Sentry removes only its own lock rules and ordinary internet resumes under the pre-existing firewall policy. |

The app should never claim the user is protected merely because the `vpnclient` process is running. If Sentry cannot verify the lock or tunnel state, it must show that protection is uncertain and keep its restrictive state wherever possible. The release action is explicit; a dropped link must not silently fall back to ordinary internet.

### Optional startup lockdown

Users may opt in to **Lock internet until VPN**. When enabled, this is a
whole-computer policy that applies to every user and system service. It should
load before network interfaces are configured, then block ordinary internet
traffic until Sentry verifies the VPN tunnel, address, routes, DNS, and actual
egress. systemd's `network-pre.target` is intended for firewall services that
must establish policy before interface configuration begins
([systemd networking documentation](https://github.com/systemd/systemd/blob/main/docs/NETWORK_ONLINE.md)).

The locked state needs narrowly scoped bootstrap exceptions for physical-link
configuration, DNS and HTTPS to VPN Gate's catalog service, and the selected
VPN relay's connection traffic. The server-list refresh is a deliberate direct
internet exception, so VPN Gate can observe the user's public IP during that
fetch. The chosen relay also necessarily sees the user's source IP. After
verified routing, external sites should see the relay's egress address. A
future multi-hop feature could change which relay sees the original source IP,
but it is outside this phase.

If tunnel setup or verification fails, the whole computer remains blocked
until the user reconnects or explicitly releases lockdown. The option is off
by default. Its UI and setup must clearly disclose its system-wide impact and
provide a documented administrator recovery path. This is a future feature;
the current prototype has no firewall enforcement, while managed Sentry does
own IPv4 routes and VPN-link DNS.

The system firewall may already be managed by UFW, firewalld, or another tool. Sentry must detect known managers, explain what it found, and integrate without replacing their policies. If it cannot safely coexist, it must report that lockdown is unavailable rather than claim protection. It must modify only clearly identified Sentry-owned rules. Linux's nftables is the preferred low-level rules engine; systemd supervises Sentry, and Polkit is a candidate for desktop authorization.

## VPN Gate server browser

The primary catalog source is VPN Gate's published CSV endpoint:

- [VPN Gate server list](https://www.vpngate.net/en/)
- [VPN Gate CSV list/API](https://www.vpngate.net/api/iphone/)

The VPN Gate site explicitly links the CSV for client applications. The app should parse it using a CSV parser, validate the header and rows, and retain the last known good list if fetching or validation fails. It should record the fetch time. VPN Gate says its displayed server list is partial, so the catalog should not promise to be exhaustive or guarantee that a listed relay will accept a connection.

### Country hierarchy and server details

Group entries by `CountryShort` and `CountryLong`. The country panel shows the country name and count of listed servers; selecting a country shows its servers. Japan should be easy to reach and favorite, while search and sorting should work across all countries.

Useful CSV fields include hostname, IP, score, ping, speed, country, current VPN session count, uptime, cumulative users and traffic, logging period, operator, and operator message. Convert raw numeric values into readable units and validate the exact uptime/speed scaling against the website before presenting them. Show when the information was fetched, since the list and quality data can change.

The CSV header does not include each server's SoftEther TCP port. The current prototype enriches CSV entries with the per-server TCP port from VPN Gate's HTTP page. It keeps the CSV as the main catalog and uses the page for connection metadata; appending page-only servers remains a later option. Deduplicate merged entries and retain their source and last-seen time.

### Favorites and availability indicators

Favorites appear in a separate panel or tab beside the country list. Each saved favorite can include a personal note such as a city name or radio-station reminder. The note stays with the favorite when the catalog omits that server and is stored in the user's per-user data.

In the current prototype, refreshing the catalog updates each favorite's marker:

- **Green check:** the favorite is present in the latest catalog.
- **Gray circle:** it is absent from the latest catalog, but remains saved with its last known details and note.
- **Blue connected marker:** the favorite matches the server Sentry reports as connected. This marker can appear alongside either catalog-presence marker.

Each favorite also has an editable location label shown next to its IP address in the Favorites tree. Labels such as Kyoto or Shizuoka are saved with that user's favorite and remain when a refresh omits the server. When the short label is blank, the list shows the first nonempty line of the personal note, so an existing city or station reminder appears there too. The full note remains available in the details panel.

These markers describe catalog presence only, not endpoint health or connection success. Endpoint availability checks and a red failure state are future work; a plain ICMP ping can be inconclusive, so prefer checking the actual VPN endpoint when port/protocol information is available. If added, check favorites only on refresh, keep checks lightweight, and show the last-check time. The server row should expose quality data and, in details, operator and logging information.

Selecting a VPN Gate server fills the app-owned connection profile with its current endpoint details. The initial VPN Gate connection uses anonymous authentication supported by the existing SoftEther client. Users should also be able to add and save profiles for other SoftEther servers.

Password-based server profiles are a later feature. When added, passwords must be stored through the Linux desktop's secret store (Freedesktop Secret Service, such as GNOME Keyring or KWallet), not in the regular GUI settings file. The first connection milestone does not need credential-storage support.

## User interface

The main window opens to a system dashboard. A persistent safety header/status strip remains visible at all window sizes and always explains whether the system is **Protected**, **Blocked**, or **Unprotected**. The country browser, favorites, and secondary information may collapse into tabs or a drawer; safety state and its main action remain visible.

The dashboard should show:

- Sentry status.
- Firewall/lockdown status.
- VPN service and selected connection status.
- Whether internet access is blocked, protected through the VPN, or released.
- A prominent connect action and a separate deliberate release action when locked.
- A plain explanation of why internet is blocked, with choices to connect or release protection.

The app should provide a system tray icon while minimized, with distinct Protected, Blocked, and Unprotected states. Use shape/symbol and text along with color. A lost tunnel should trigger a clear desktop notification. A GUI crash while protection is active should result in “VPN unavailable — internet blocked,” not a silent return to normal internet.

## Installation and deployment

The first packaged release will be one `softether-gui` Debian package for 64-bit x86 systems. It will bundle the GUI, its Python/PySide runtime, the managed Sentry service, and the existing SoftEther VPN Client plus `vpncmd` and their required SoftEther files. The package build uses CMake and a compiler on the build machine. End users will not need CMake, compiler tools, or a development virtual environment. The `.deb` will declare host runtime-library dependencies for APT to install. The longer-term goal is a signed APT repository so users can install and update by package name, for example `sudo apt install softether-gui`. Debian package names cannot contain underscores, so use `softether-gui`, not `softether_gui`.

The proposed initial test matrix is Debian 12 and 13, Ubuntu 22.04 and 24.04, and matching Linux Mint releases, all on `amd64`. These are candidate targets until package builds and install tests pass on each. The package can be one `.deb` while placing files in their appropriate system locations. Other CPU architectures and Linux families need separate builds and validation.

The package should configure Sentry as a systemd-managed service, create its dedicated control group, and grant selected local users access to only its fixed service-control API. The exact install-time user authorization flow remains to be implemented. The GUI should not prompt for an administrator password on every start or stop, and Sentry must not store that password. Installation should create a desktop launcher and configure Sentry so the normal user does not have to start components from a terminal. It should not silently create a VPN connection or enable a tunnel without the user's choice.

User configuration and data should remain separate from the installed program files. On Linux, use the per-user XDG config location for an editable `settings.ini` and the per-user XDG data location for the catalog cache and favorites. This keeps settings and favorites independent for users who share one computer. Windows can use the same per-user principle under the user's AppData directories rather than Documents.

Windows and macOS installers are later phases. A future Windows target discussed was Windows 11 and Windows 10 22H2, with a bundled Python/Qt runtime and a native service/driver setup step. Each platform will require its own privileged Sentry/firewall implementation and installer even if the GUI is shared.

A separate future workstream may explore SoftEther VPN Server administration.
The current concept is a localhost web UI on the administrator's workstation,
backed by a local companion that uses OpenSSH and `ssh-agent` to reach saved
remote server profiles through SSH tunnels. It should show the verified host
identity next to an editable location or role label and clear stale information
when switching hosts. See the [server web UI design
README](../linux-server-gui/README.md) and the [roadmap](ROADMAP.md).

## Open decisions

- Which install-time flow reliably grants the selected desktop user access to the Sentry control group?
- Should protection re-arm after a reboot, or only survive GUI closure/crash during the current boot?
- How should Sentry coexist with UFW and firewalld, and which existing-firewall configurations are supported initially?
- The DHCP backend is selected: a built-in client in managed Sentry owns address acquisition and lease lifecycle. Its transport/capabilities have live DHCP validation on two relays. Route selection and VPN-link DNS have been observed on the host and client VM, while failure injection and broader lifecycle validation remain.
- How should Sentry verify egress through the tunnel without permitting a direct-network leak?
- Does the first version use `vpncmd` for prototyping, then move to the C client-management API, or link the API from the start?
- How should server health be tested when the CSV omits the VPN service port/protocol details?
- For the later password-authentication feature, how should saved credentials pass safely between the GUI, Sentry, and SoftEther's account store?
- Who will host/sign the apt repository and packages?
