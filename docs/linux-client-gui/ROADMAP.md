# Linux Client GUI Roadmap

This roadmap tracks the Linux-first GUI and Sentry prototype. It has no target dates. The current behavior is described in the [GUI README](../../linux-client-gui/README.md); background design and constraints are in the [design overview](README.md).

The planned installed Sentry privilege and lifecycle design is documented in [SENTRY_DESIGN.md](SENTRY_DESIGN.md). It is a design document; the current preview remains a per-user monitor and does not provide firewall protection.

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
- **Verified on one VPN Gate relay:** `vpn_vpngate` received a DHCP ACK for `10.211.1.152/16`, gateway `10.211.254.254`, DNS `10.211.254.254` and `8.8.8.8`, with a 3600-second lease. The diagnostic used `/bin/true`, so it observed the lease without applying address, route, or DNS configuration; other relays may differ.
- **In progress (manual address-only validation):** on relay `115.179.206.241`, a DHCP ACK supplied `10.211.2.4/16`, gateway `10.211.254.254`, DNS `10.211.254.254` and `8.8.8.8`, and a 3600-second lease. The helper was invoked directly through Python because AppArmor denied dhclient execution of the hook from the checkout and denied its explicitly selected `/tmp` lease/PID files. It applied `10.211.2.4/16`; the gateway replied to 3/3 pings through `vpn_vpngate`; release removed the address. The default route stayed on `eno1`, DNS was unchanged, and Linux automatically created/removed the connected `10.211.0.0/16` adapter route with the address. `sentry/lease.py` now contains reusable lease validation with mandatory relay input, a five-minute minimum, a 24-hour lifetime cap, overlap checks, and rejection of stale `REBOOT`/`TIMEOUT` hook events. Another-relay validation remains unverified; the ISC hook is retained as an experiment, not the product backend.
- **In progress (WP4 DHCP core):** `sentry/dhcp_packet.py` encodes/decodes a bounded DHCPv4 subset; `sentry/dhcp_client.py` sends using an interface-bound `AF_PACKET` raw socket that constructs the full Ethernet/IPv4/UDP frame with source `0.0.0.0`, and receives on a separate cooked packet socket. Live test confirms Discover/Offer on `vpn_vpngate`, no packets on `eno1`, and successful app-level Offer parsing after fixing a double byte-order conversion in the AF_PACKET tuples. Relay `219.100.37.118` offered `10.240.244.238/16` in offer-only mode, then `10.240.73.204/16` in a full acquire/release test. The opt-in `--apply-address` mode was live-tested on that relay: it applied and verified `10.240.89.118/16`, sent DHCPRELEASE, and removed the journaled address. No default route or DNS change was requested; Linux may add a temporary connected subnet route with the address. Live testing of renewal, a second relay, and unclean expiry remains outstanding. The address handling is not wired into the GUI or per-user monitor. Installed-Sentry integration remains outstanding.
- **Done:** optional verbose debug logging for GUI actions, Sentry messages, SoftEther command output, and connection probes.
- **Done:** fixture-based tests for SoftEther `vpncmd` status/table parsing and VPN Gate HTML port extraction, with pytest, Ruff, and mypy checks in GitHub Actions.
- **Done:** initial Sentry request, connection, service-control, action-lock, and disconnect tests; peer-credential checks now fail closed when unavailable.
- **Done (WP5 dashboard phase rendering):** the safety protection card renders from `ConnectionPhase`; phase changes are logged once in the terminal-style activity log, with source and state details added in Debug mode. The state machine derives connected state from the observed VPN status, uses a `ConnectionAction` enum, and rejects overlapping or phase-invalid operations. All dashboard phases have offscreen presentation coverage.
- **Done:** VPN Gate certificate probing can read legacy relay certificates for fingerprint display; SoftEther still performs certificate verification against the approved pin during connection.
- **Done (WP2 log rotation):** the GUI-launched Sentry monitor rotates `sentry-process.log` at 1 MiB and keeps one backup, bounding the per-user process output to about 2 MiB.
- **Not implemented:** verified system routes, DNS, egress path, firewall lockdown, installed system Sentry, or kill-switch behavior.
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

## Then: verify traffic path before claiming protection

- **Resolve VPN adapter IPv4 assignment before changing routes:**
  1. Identify which OS TAP interface belongs to the app-managed SoftEther adapter. This was `vpn_vpngate` for the current `VPNGate` adapter; keep correlating `vpncmd` adapter output with Linux link data instead of assuming the name on other installations.
  2. Use the Windows Client Manager in `src/Cedar/CM.c` and its `src/vpncmgr/` launcher as a comparison for account, server, and virtual-adapter selection. On a connected Windows client, compare those settings with the adapter's `ipconfig /all` output, DHCP state, and routes (or a packet trace) to learn whether Windows networking performs address acquisition automatically. Do not assume the Windows GUI itself sends a DHCP command.
  3. Follow SoftEther's [Linux client guidance](https://www.softether.org/%40api/deki/pages/252/pdf#page=2): the Linux client does not automatically rewrite routes, and its TAP device needs a properly configured DHCP client daemon. Confirm the remote hub actually offers DHCP; a client-side daemon cannot obtain a lease from a hub with no DHCP server.
  4. DHCP was confirmed on the tested relay: `10.211.254.254` ACKed `10.211.1.152/16` and supplied gateway/DNS options. Treat the remembered `10.10.10.10` address as a hypothesis; do not configure a fixed address manually.
  5. **Backend selected:** use the built-in DHCPv4 client in installed Sentry, not NetworkManager or an external DHCP hook. Confirm its socket transport and required scoped privileges on supported distributions; the current test machine reports the SoftEther TAP interfaces as NetworkManager-unmanaged.
  6. **Manual experiment complete on one relay:** the helper's apply and release paths and gateway reachability were validated after AppArmor prevented `dhclient` from executing the checkout hook. Keep the hook as an experiment; do not solve its AppArmor placement for product use. Product validation now belongs to the built-in client: confirm socket/capability behavior and no DHCP egress on the physical interface, then test renew/rebind/release across multiple relays and unclean expiry.
  7. Verify the acquired address and tunnel reachability while leaving the system default route unchanged in this milestone. Linux automatically creates a connected subnet route when the address is applied; do not add a gateway/default route or change DNS in this milestone. Route and DNS changes require their own design and rollback plan.
- **Acceptance:** the connected adapter is identified without a hard-coded interface name; the app can report whether an address came from the remote DHCP service; lease/address details are visible; a failed DHCP attempt is clearly distinguished from a failed VPN session; disconnect cleans up any address state created by the app; no global routes or DNS settings are changed.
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
