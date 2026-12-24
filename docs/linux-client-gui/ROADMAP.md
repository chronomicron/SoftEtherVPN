# Linux Client GUI Roadmap

This roadmap tracks the Linux-first GUI and Sentry prototype. It has no target dates. The current behavior is described in the [GUI README](../../linux-client-gui/README.md); background design and constraints are in the [design overview](README.md).

The installed Sentry privilege and lifecycle design is documented in [SENTRY_DESIGN.md](SENTRY_DESIGN.md). A manual development install of the managed service has passed a live DHCP address-acquisition check on one host. It is not packaged, and no route, DNS, or firewall protection is implemented.

## Current baseline

- **Done:** PySide6 interface with persistent safety dashboard, country/server browser, search, sorting, saved favorites with latest-catalog markers and personal notes, server details, and terminal-style activity log.
- **Done:** per-user INI settings, catalog cache, favorites, and log under XDG config/data paths.
- **Done:** VPN Gate CSV catalog refresh, plus HTML-page enrichment for SoftEther TCP port metadata.
- **Done:** per-user Sentry monitor and versioned local socket protocol with heartbeat/status reporting.
- **Done:** fixed SoftEther Client start/stop actions and one app-managed anonymous VPN Gate profile, including certificate fingerprint review and pinning.
- **Done:** profile setup/connect/disconnect uses unprivileged local `vpncmd`; a user test confirmed setup and connection after authorizing the service start.
- **Done:** preserve the selected SoftEther TCP port when starting the stopped service and resuming a queued connection.
- **Done:** serialize Sentry service/connect/disconnect actions so they cannot interleave changes to the shared profile.
- **Done:** run SoftEther command output with a fixed locale and check batch command success markers.
- **Done:** report the VPN adapter's IPv4 state and current system default-route interface as read-only status when connected.
- **Done (source, UI, and live host check):** resolve the SoftEther adapter to its Linux TAP link using Cedar's `vpn_` plus lowercased adapter-name rule, verify that exact link is up, and display DHCP/address state separately from the SoftEther session. The user's connected-host check confirmed `VPNGate` maps to `vpn_vpngate`. The UI explicitly keeps routes and egress unverified. Linux `vpncmd NicGetSetting` is unsupported, so its Windows-only MAC output is not used.
- **Managed Sentry live check (one host):** after a manual development install, the GUI connected to the system Sentry socket and Sentry acquired/applied `10.239.96.44/16` on `vpn_vpngate` from relay `219.100.37.104` with a 3600-second lease. The card reported the IPv6 link-local address, no IPv6 default route, and the system default route via `eno1`. After GUI disconnect, the IPv4 address was gone and the default route remained via `eno1`. Routes and DNS were not changed. The supplied terminal output does not separately confirm remote DHCPRELEASE. Timed renewal and abrupt-exit recovery remain to be validated.
- **Verified on one VPN Gate relay:** `vpn_vpngate` received a DHCP ACK for `10.211.1.152/16`, gateway `10.211.254.254`, DNS `10.211.254.254` and `8.8.8.8`, with a 3600-second lease. The diagnostic used `/bin/true`, so it observed the lease without applying address, route, or DNS configuration; other relays may differ.
- **Done (manual address-only validation on one relay):** on relay `115.179.206.241`, DHCP ACKed `10.211.2.4/16`; the gateway replied to 3/3 pings through `vpn_vpngate`; release removed the address. The default route stayed on `eno1`, DNS was unchanged, and Linux created/removed the connected `10.211.0.0/16` adapter route with the address. AppArmor denied the dhclient hook from the checkout, so the hook remains an experiment, not the product backend.
- **Built-in DHCP core implemented; address apply, immediate renewal, and release live-validated on two relays:** `sentry/dhcp_packet.py` encodes/decodes a bounded DHCPv4 subset; `sentry/dhcp_client.py` sends on an interface-bound `AF_PACKET` raw socket using source `0.0.0.0` and receives on a cooked packet socket. On relay `219.100.37.118`, live tests confirmed Discover/Offer, no packets on `eno1`, full ACK/Release, then applied and verified `10.240.89.118/16`, released the lease, and removed the journaled address. Immediate renewal also succeeded on that relay and on `219.100.37.104`, where `10.239.223.224/16` was applied, renewed, released, and removed. The default route and DNS were unchanged; Linux may add a connected subnet route while the address is present. The DHCP router option is parsed and validated as metadata only, with no route installation. A false overlap with the VPN adapter's own connected route was fixed by excluding only a connected route that exactly matches an address on that adapter; other routes remain checked. Fake-socket/fake-runner/fake-clock and fuzz-style checks cover protocol and lifecycle behavior. Live timed T1/T2 behavior, rebind, unclean expiry, installed-service sandbox/capability checks, and integration into installed Sentry remain outstanding.
- **Done (read-only IPv6 diagnostics):** when a session is connected, status reports the VPN adapter's IPv6 addresses and the system IPv6 default-route interface separately from IPv4. This is diagnostic only; IPv6 is not routed or blocked by the prototype and is not protected.
- **Done (route plan only):** `sentry/route_plan.py` validates inputs and describes a pinned physical `/32` route for the VPN relay plus two tunnel `/1` routes through the DHCP-advertised gateway. It preserves the existing default route and performs no system changes. Route application, journaling, rollback, DNS, IPv6, and egress verification remain outstanding.
- **Done:** optional verbose debug logging for GUI actions, Sentry messages, SoftEther command output, and connection probes.
- **Done:** fixture-based tests for SoftEther `vpncmd` status/table parsing and VPN Gate HTML port extraction, with pytest, Ruff, and mypy checks in GitHub Actions.
- **Done:** initial Sentry request, connection, service-control, action-lock, and disconnect tests; peer-credential checks now fail closed when unavailable.
- **Done (WP5 dashboard phase rendering):** the safety protection card renders from `ConnectionPhase`; phase changes are logged once in the terminal-style activity log, with source and state details added in Debug mode. The state machine derives connected state from the observed VPN status, uses a `ConnectionAction` enum, and rejects overlapping or phase-invalid operations. All dashboard phases have offscreen presentation coverage.
- **Done:** VPN Gate certificate probing can read legacy relay certificates for fingerprint display; SoftEther still performs certificate verification against the approved pin during connection.
- **Done (WP2 log rotation):** the GUI-launched Sentry monitor rotates `sentry-process.log` at 1 MiB and keeps one backup, bounding the per-user process output to about 2 MiB.
- **Not implemented:** verified system routes, DNS, egress path, firewall lockdown, distributable managed-Sentry package, or kill-switch behavior. A manually installed managed Sentry passed one host DHCP acquisition check; broader lifecycle and target-system validation remain.
- **Done (design only):** [Sentry installed-service design](SENTRY_DESIGN.md), including the one-time installation authorization goal and the unresolved SoftEther management-password boundary. No system service has been installed by this design work.

## Next: validate connection behavior across Linux installations

- Keep CSV catalog freshness distinct from endpoint reachability and successful session establishment.
- Preserve useful Sentry and SoftEther failure details in the UI without flooding normal mode with debug output.
- Extend parser fixtures across more SoftEther versions and VPN Gate page variants; handle absent or changed markup without silently implying that a port was found.
- Make server selection and saved favorite behavior clear when a server is no longer listed.

## Offline robustness follow-up

- **Done (WP2 stale-monitor cleanup and GUI identity):** on GUI startup, inspect only versioned Sentry sockets in the current user's private runtime directory. Each GUI launch sends a unique marker; Sentry pairs it with the PID received from Unix-socket peer credentials and the process start time. Reuse the current monitor, keep another version with a live or not-yet-used GUI heartbeat, remove an owned socket only when it has no responder and no matching monitor process, and send `SIGTERM` only to a same-UID process whose exact monitor script and socket arguments match an obsolete monitor reporting a lost heartbeat and exited GUI. Leave uncertain, differently owned, or unverified processes and paths untouched. Other users' runtime directories and applications are never scanned. The GUI does not stop Sentry on normal shutdown.
- **Done (WP9 settings extraction):** moved the typed QSettings/INI adapter into `linux-client-gui/settings_store.py`. The per-user file path, keys, defaults, and saved values remain the same; persistence behavior is covered by focused tests.
- **Done (WP9 favorites extraction):** moved favorite loading, toggling, server snapshot updates, and resolution into `linux-client-gui/favorites.py`. A refreshed catalog updates details for listed favorites but never deletes a saved favorite just because it is absent from that refresh. The detail panel identifies it as **Not in latest list**.
- **Done (favorite presence indicator):** the Favorites tree shows a green check for entries present in the latest catalog and a gray circle for saved entries not currently listed. Tooltips explain that the gray state is not an endpoint-down result.
- **Done (favorite notes):** saved favorites have an editable multiline personal note in the details panel. Notes persist through catalog refreshes and remain attached to favorites missing from the latest list.
- **Done (WP9 controller result flow):** SentryController classifies VPN Gate action outcomes and completes or clears the connection state before emitting a typed result. The main window remains responsible for showing logs, prompts, and status text. Splitting the Sentry monitor module remains later work.
- **Deferred structure guard:** `main.py` is about 990 lines. Pause unrelated GUI features until address handling is integrated into installed Sentry; for any later main-window refactor, use a review target below 700 lines and extract behavior in tested slices.

## Managed Sentry service wiring

- **Done (component):** `sentry/network_session.py` composes one DHCP client, address journal, and lease lifecycle behind start, poll, stop, and startup-recovery methods. `sentry/network_state.py` provides read-only adapter MAC and IPv4 subnet/route inspection.
- **Done (Sentry path):** `MonitorState` and `SentryServer` accept an injected owner. Sentry starts DHCP after SoftEther confirms a session, stops and cleans up DHCP before disconnect, exposes lease status separately, and polls renewal/expiry on a worker thread. Protocol/socket v17 carries DHCP status and forces the corrected Linux adapter resolver into a fresh monitor process.
- **Initial source wiring done:** `sentry/system_service.py` instantiates the DHCP session owner with a root-owned journal, creates a dedicated-group system socket, and authorizes peers from kernel-provided Unix-socket credentials. The GUI selects that socket if the unit is installed and does not fall back to launching a per-user monitor.
- **Unit template added:** `systemd/softether-sentry.service` describes the root-owned service, SoftEther tool search path, required `AF_NETLINK`/`AF_PACKET` socket families, and restricted capability/filesystem profile. Its install path and group creation are package assumptions.
- **Still needed:** package the unit and `softether-sentry` group setup; validate remote DHCPRELEASE, renewal, and abrupt-exit recovery on the host. One manually installed systemd run started successfully, accepted GUI requests over the group-owned socket, acquired/applied a live address, and removed it from the adapter after GUI disconnect. Managed-service source refuses to expose its socket when DHCP journal recovery fails, and orderly shutdown attempts DHCP/address cleanup. DHCP session operations serialize poll/start/stop under one lock. The per-user preview still supplies no DHCP owner and leaves adapter, routes, and DNS untouched.
- Live immediate renewal is confirmed on two relays. Timed T1/T2 behavior, rebind, unclean Sentry exit/address-expiry behavior, and installed-service sandbox/capability checks still need hands-on validation.
- Keep routes and DNS untouched until address ownership is integrated and validated in the managed service.

## Address-stage acceptance details

- **Address-only work is prototyped and manually exercised on two relays.** Do not route user traffic through it yet. Remaining address-stage checks are:
  1. **Done on the tested Linux host:** confirm `VPNGate` maps to the up `vpn_vpngate` TAP link using Cedar's Linux naming rule. Linux `NicGetSetting` is unsupported. Other adapter names still require deriving and checking the corresponding TAP name.
  2. Use the Windows Client Manager in `src/Cedar/CM.c` and its `src/vpncmgr/` launcher as a comparison for account, server, and virtual-adapter selection. On a connected Windows client, compare those settings with the adapter's `ipconfig /all` output, DHCP state, and routes (or a packet trace) to learn whether Windows networking performs address acquisition automatically. Do not assume the Windows GUI itself sends a DHCP command.
  3. Follow SoftEther's [Linux client guidance](https://www.softether.org/%40api/deki/pages/252/pdf#page=2): the Linux client does not automatically rewrite routes, and its TAP device needs a properly configured DHCP client daemon. Confirm the remote hub actually offers DHCP; a client-side daemon cannot obtain a lease from a hub with no DHCP server.
  4. DHCP was confirmed on the tested relay: `10.211.254.254` ACKed `10.211.1.152/16` and supplied gateway/DNS options. Treat the remembered `10.10.10.10` address as a hypothesis; do not configure a fixed address manually.
- **Backend selected:** use the built-in DHCPv4 client in managed Sentry, not NetworkManager or an external hook. The manually installed service acquired/applied a lease on one host, confirming basic DHCP socket capabilities. Broader sandbox compatibility and lease lifecycle checks remain.
- **Still requires hands-on validation:** timed T1/T2 lifecycle behavior, rebind, and unclean Sentry exit/address-expiry behavior. Immediate renewal ACKs were confirmed on two relays. No extra dhclient processes should be launched for these tests.
- **Integration acceptance:** correlate the SoftEther adapter without assuming its Linux interface name; expose address/lease status separately from session status; distinguish DHCP failure from VPN session failure; remove only the journaled address on disconnect/recovery; do not alter system default route or DNS in this milestone.
- Linux may add a connected subnet route while the address is applied. Do not add a gateway/default route or change DNS in this milestone. Route and DNS changes require their own design and rollback plan.
- After address assignment is understood, inspect DNS behavior and define how the tunnel route should be installed.
- Preserve a physical route to the VPN endpoint before changing a default route, and define rollback behavior for disconnect or failure.
- Add an explicit egress verification result. A SoftEther session alone must remain labeled **connected, routing unverified**.
- Document and test route/DNS behavior on the supported Linux distributions before adding a protection claim or automatic route changes.

## Then: implement managed Sentry and lockdown

- Replace the prototype per-user process with a systemd-managed Sentry service and a narrow authenticated local API.
- Use a dedicated authorization policy (D-Bus/Polkit or an equivalent reviewed design) so setup grants scoped service control without storing passwords or running the GUI as root.
- Design Sentry-owned firewall rules that coexist with UFW, firewalld, and existing nftables policies; never flush or disable user rules.
- Apply lockdown before establishing a protected connection, allow only required VPN/bootstrap traffic, and fail closed on tunnel loss or uncertain health.
- Add recovery, crash, restart, suspend/resume, and explicit protection-release behavior before presenting the feature as a kill switch.

## Package the Linux release

Packaging is deferred until the connection path, DHCP service behavior, routes,
and DNS are implemented and validated. The agreed first-package goal below is
retained for the later release phase.

- **Agreed first package goal:** one `softether-gui` `.deb` for `amd64`, containing the GUI with a bundled Python/PySide runtime, the managed Sentry service, and SoftEther's existing Client, `vpncmd`, and common required files. Build-time CMake, compiler, and headers stay on the package builder. Declare host runtime-library dependencies for APT.
- **Candidate validation matrix:** Debian 12/13, Ubuntu 22.04/24.04, and corresponding Linux Mint releases. These are proposed targets, not support claims, until build and install tests pass.
- Implement package staging and install/uninstall hooks for the GUI launcher, Sentry unit, SoftEther Client files/unit, and dedicated `softether-sentry` group. Define how the installer grants the chosen desktop user access without repeated authorization prompts.
- Build and validate the Debian package first; later host a signed APT repository if release and update distribution is desired.
- Keep other architectures and Linux package formats as later builds. An `amd64` package will not run on ARM systems or every Linux distribution.
- Keep configuration and user data in per-user XDG locations and add clean install/uninstall behavior.

## Later work

- Add custom server profiles, custom ports/hubs/usernames, and password authentication.
- Store passwords through the Linux desktop Secret Service (such as GNOME Keyring or KWallet), never the ordinary INI file.
- Consider Windows and macOS only after the Linux design and service boundary are stable; each platform needs its own Sentry, firewall integration, and installer.

## Release gates

Do not call the application protected until Sentry can independently verify the tunnel, routes, DNS, and actual egress and can enforce the firewall policy across GUI/service failures. Keep the current prototype wording explicit that it does not provide a kill switch.
