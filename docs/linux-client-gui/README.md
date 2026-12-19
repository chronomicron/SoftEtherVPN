# SoftEther VPN Linux Client GUI

## Status

This document captures the product and architecture discussed for a Linux-first SoftEther VPN client GUI. A UI-only VPN Gate server browser prototype is now in [`linux-client-gui/`](../../linux-client-gui/); Sentry, VPN connection control, and firewall integration remain unimplemented. Decisions still open are listed at the end.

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

Sentry should be developed in stages. Begin with read-only health/status reporting and the GUI-to-Sentry communication boundary. Add profile connection control after that boundary is reliable. Add firewall lockdown only after the status and service lifecycle are solid, with no firewall changes in the initial monitor-only stage.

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

The local API should be small, versioned, authenticated/authorized, and strictly validate every request. It needs timeouts, explicit errors, and recovery after either process restarts. A system D-Bus service with Polkit authorization or a permission-controlled Unix socket are candidate transports. A lost GUI connection must never open traffic; Sentry retains the last safe firewall state while the GUI reconnects and resynchronizes.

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

On a locked startup, the VPN Gate list should come from cache. Refreshing it outside the tunnel would itself use regular internet. The app can refresh after the VPN is protected or after the user explicitly releases protection.

The system firewall may already be managed by UFW, firewalld, or another tool. Sentry must detect known managers, explain what it found, and integrate without replacing their policies. If it cannot safely coexist, it must report that lockdown is unavailable rather than claim protection. It must modify only clearly identified Sentry-owned rules. Linux's nftables is the preferred low-level rules engine; systemd supervises Sentry, and Polkit is a candidate for desktop authorization.

## VPN Gate server browser

The primary catalog source is VPN Gate's published CSV endpoint:

- [VPN Gate server list](https://www.vpngate.net/en/)
- [VPN Gate CSV list/API](https://www.vpngate.net/api/iphone/)

The VPN Gate site explicitly links the CSV for client applications. The app should parse it using a CSV parser, validate the header and rows, and retain the last known good list if fetching or validation fails. It should record the fetch time. VPN Gate says its displayed server list is partial, so the catalog should not promise to be exhaustive or guarantee that a listed relay will accept a connection.

### Country hierarchy and server details

Group entries by `CountryShort` and `CountryLong`. The country panel shows the country name and count of listed servers; selecting a country shows its servers. Japan should be easy to reach and favorite, while search and sorting should work across all countries.

Useful CSV fields include hostname, IP, score, ping, speed, country, current VPN session count, uptime, cumulative users and traffic, logging period, operator, and operator message. Convert raw numeric values into readable units and validate the exact uptime/speed scaling against the website before presenting them. Show when the information was fetched, since the list and quality data can change.

The CSV header does not clearly identify each server's SoftEther protocol availability or SoftEther TCP port. The website provides per-server protocol/port details. Keep a secondary HTTP-page source as a later option to enrich CSV entries and append new servers found there to the working catalog. Deduplicate merged entries and retain their source and last-seen time. Do not make HTML scraping a prerequisite for the first version.

### Favorites and availability indicators

Favorites appear in a separate panel or tab beside the country list. Refreshing the catalog also updates each favorite:

- **Green:** the favorite is present in the latest CSV list.
- **Gray:** it is not listed, has not been checked, or its status is unknown.
- **Red:** an actual endpoint availability check failed.

Presence in the CSV is not proof that a VPN connection will succeed. A plain ICMP ping can also be inconclusive, so prefer checking the actual VPN endpoint when port/protocol information is available. Check favorites only on refresh, keep checks lightweight, and show the last-check time. The server row should expose quality data and, in details, operator and logging information.

Selecting a VPN Gate server should prefill a connection profile with its current endpoint details. The initial VPN Gate connection flow will use anonymous authentication, as supported by the existing SoftEther client. Users should also be able to add and save profiles for other SoftEther servers.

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

The first packaged release should target Debian/Ubuntu-family systems with a `.deb`. The longer-term goal is a signed apt repository so users can install and update by package name, for example `sudo apt install softether-gui`. Debian package names cannot contain underscores, so use `softether-gui`, not `softether_gui`.

The GUI package should install or depend on the SoftEther VPN Client, Sentry service, its Polkit/D-Bus or socket integration, and the required Qt runtime. Installation should create a desktop launcher and configure Sentry so the normal user does not have to start components from a terminal. It should not silently create a VPN connection or enable a tunnel without the user's choice. The exact service-start and first-run setup flow remains to be decided.

User configuration and data should remain separate from the installed program files. On Linux, use the per-user XDG config location for an editable `settings.ini` and the per-user XDG data location for the catalog cache and favorites. This keeps settings and favorites independent for users who share one computer. Windows can use the same per-user principle under the user's AppData directories rather than Documents.

Windows and macOS installers are later phases. A future Windows target discussed was Windows 11 and Windows 10 22H2, with a bundled Python/Qt runtime and a native service/driver setup step. Each platform will require its own privileged Sentry/firewall implementation and installer even if the GUI is shared.

## Open decisions

- Which Debian/Ubuntu-family distributions and architectures are first-class targets?
- Should protection re-arm after a reboot, or only survive GUI closure/crash during the current boot?
- How should Sentry coexist with UFW and firewalld, and which existing-firewall configurations are supported initially?
- Use system D-Bus + Polkit or a permission-controlled Unix socket for the GUI/Sentry API?
- Which Linux mechanism should configure the SoftEther virtual adapter's address, routes, and DNS?
- How should Sentry verify egress through the tunnel without permitting a direct-network leak?
- Does the first version use `vpncmd` for prototyping, then move to the C client-management API, or link the API from the start?
- How should server health be tested when the CSV omits the VPN service port/protocol details?
- For the later password-authentication feature, how should saved credentials pass safely between the GUI, Sentry, and SoftEther's account store?
- Who will host/sign the apt repository and packages?
