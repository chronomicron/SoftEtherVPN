# Linux Client GUI Roadmap

This roadmap tracks the Linux-first GUI and Sentry prototype. It has no target dates. The current behavior is described in the [GUI README](../../linux-client-gui/README.md); background design and constraints are in the [design overview](README.md).

## Current baseline

- **Done:** PySide6 interface with persistent safety dashboard, country/server browser, search, sorting, favorites, server details, and terminal-style activity log.
- **Done:** per-user INI settings, catalog cache, favorites, and log under XDG config/data paths.
- **Done:** VPN Gate CSV catalog refresh, plus HTML-page enrichment for SoftEther TCP port metadata.
- **Done:** per-user Sentry monitor and versioned local socket protocol with heartbeat/status reporting.
- **Done:** fixed SoftEther Client start/stop actions and one app-managed anonymous VPN Gate profile, including certificate fingerprint review and pinning.
- **Done:** optional verbose debug logging for GUI actions, Sentry messages, SoftEther command output, and connection probes.
- **Not implemented:** verified system routes, DNS, egress path, firewall lockdown, installed system Sentry, or kill-switch behavior.

## Next: make connection state clearer and more dependable

- Show the chosen server address and SoftEther TCP port in connection progress and failure messages.
- Keep CSV catalog freshness distinct from endpoint reachability and successful session establishment.
- Preserve useful Sentry and SoftEther failure details in the UI without flooding normal mode with debug output.
- Verify the catalog parser and HTML port enrichment against representative VPN Gate responses; handle absent or changed markup without silently implying that a port was found.
- Make server selection and saved favorite behavior clear when a server is no longer listed.

## Then: verify traffic path before claiming protection

- Inspect SoftEther adapter state and the OS address, route, and DNS configuration after a session is established.
- Add an explicit egress verification result. A SoftEther session alone must remain labeled **connected, routing unverified**.
- Document and test route/DNS behavior on the supported Linux distributions before adding a protection claim or automatic route changes.

## Then: implement managed Sentry and lockdown

- Replace the prototype per-user process with a systemd-managed Sentry service and a narrow authenticated local API.
- Use a dedicated authorization policy (D-Bus/Polkit or an equivalent reviewed design) so setup grants scoped service control without storing passwords or running the GUI as root.
- Design Sentry-owned firewall rules that coexist with UFW, firewalld, and existing nftables policies; never flush or disable user rules.
- Apply lockdown before establishing a protected connection, allow only required VPN/bootstrap traffic, and fail closed on tunnel loss or uncertain health.
- Add recovery, crash, restart, suspend/resume, and explicit protection-release behavior before presenting the feature as a kill switch.

## Package the Linux release

- Decide supported distributions and architectures.
- Package the GUI, Sentry, and required SoftEther client components with clear dependency and service setup behavior.
- Build and validate a Debian package first; later host a signed apt repository if release and update distribution is desired.
- Keep configuration and user data in per-user XDG locations and add clean install/uninstall behavior.

## Later work

- Add custom server profiles, custom ports/hubs/usernames, and password authentication.
- Store passwords through the Linux desktop Secret Service (such as GNOME Keyring or KWallet), never the ordinary INI file.
- Consider Windows and macOS only after the Linux design and service boundary are stable; each platform needs its own Sentry, firewall integration, and installer.

## Release gates

Do not call the application protected until Sentry can independently verify the tunnel, routes, DNS, and actual egress and can enforce the firewall policy across GUI/service failures. Keep the current prototype wording explicit that it does not provide a kill switch.
