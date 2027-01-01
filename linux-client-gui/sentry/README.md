# SoftEther VPN Sentry for Linux

## Managed-service wiring status

An initial managed-service skeleton exists in `system_service.py` and
`systemd/softether-sentry.service`. If a standard systemd unit file is present,
the GUI selects `/run/softether-sentry/control.sock` and does not silently
start its per-user preview monitor. The service entry point runs as root,
authorizes root or members of the dedicated `softether-sentry` group using
socket peer credentials, and instantiates the DHCP session owner with
root-owned address, route, and DNS journals.

The unit template assumes package installation under `/usr/lib/softether-gui`
and creation of the service group. A manual development install has been
validated on the user's host and in a Linux Mint client VM. On the host, live
checks confirmed an applied DHCP lease, route selection through `vpn_vpngate`,
VPN-link DNS, public IPv4 egress, and Radiko playback. In the VM, the managed
service and GUI worked after reboot, connected to a VPN Gate relay, configured
IPv4 routes and DNS, and reported public egress. Clicking **Stop** removed the
VPN adapter and Sentry-owned route state, after which route lookup used the VM
NAT adapter. This is orderly cleanup, not firewall protection. The package and
setup flow is not implemented. A live T1 renewal and firewall apply/release,
crash/restart, and tunnel-loss checks have passed in the client VM. Missing-link
DNS recovery, DHCP T2/rebind/expiry, DNS leak/failure checks, broader failure
injection, IPv6 policy, firewall-manager coexistence, and target-distribution
sandbox behavior still need validation.
When no system unit is installed, the GUI uses its per-user socket and does not
configure the adapter.

The managed service now performs a read-only check of its own nftables table
and root-owned journal. The safety card reports active, inactive, or unknown
ownership state. An inactive Sentry table warns that direct traffic may leave
outside the VPN, while noting that other firewall rules are not assessed. The
per-user preview reports that firewall state is not managed. The managed UI
offers fixed Enable and Release actions after Sentry verifies the connected
VPN, DHCP lease, route, DNS, account, relay, and interface state.

SoftEther VPN Sentry is the privileged companion service for the Linux Client GUI. Its managed-service source accepts fixed operations for the existing SoftEther VPN Client and an opt-in connected-state firewall policy. It does not implement a VPN protocol or replace `vpnclient`. A distributable installer and boot-time lockdown are not implemented.

Planned Linux names:

- Display name: **SoftEther VPN Sentry**
- Executable: `softether-sentry`
- systemd unit: `softether-sentry.service`
- Package: `softether-sentry`

The current prototype starts one per-user Sentry monitor process from the GUI. It exchanges versioned heartbeats over a permission-restricted Unix domain socket and accepts fixed service, VPN Gate, and VM-lab debug actions. The optional lab action is restricted to the already-created `lab-ipv6` account at `192.168.77.1:443`, hub `IPV6LAB`, and adapter `lab6`. Before connecting, Sentry checks the stored account endpoint and refuses a mismatch or any other active SoftEther profile. Lab actions do not create or modify the profile, manage its credentials, or change routes, DNS, or firewall state. The app-managed VPN Gate action validates the selected IPv4 address and TCP port, uses the fixed account `SoftEtherGUI` on hub `VPNGATE` with username `vpn` and anonymous authentication, creates a virtual adapter when absent, disables automatic retries and startup connection for that profile, and enables SoftEther encryption and certificate verification. It checks whether the existing SoftEther Client service and app-managed VPN Gate profile are active; the fixed service buttons and VPN actions can request start/stop or connect/disconnect separately. These checks and VPN account/profile operations use unprivileged `vpncmd` calls; starting or stopping the client service uses `pkexec` in this development preview. It does not yet install a persistent Sentry privilege policy. Sentry never accepts an arbitrary executable, command line, account name, endpoint, or SoftEther command from the GUI. Requests are newline-delimited JSON and the server checks the peer UID where Linux supports peer credentials. Each GUI launch sends a random 128-bit instance ID with its hello and heartbeat messages. Sentry pairs that marker with the PID from Linux socket peer credentials and the process start time from `/proc`, so status can distinguish a live GUI from a vanished process without trusting a PID supplied in the request. The socket is placed under `$XDG_RUNTIME_DIR/softether-sentry/monitor-v22.sock` (or a private per-UID temporary directory when no usable runtime directory exists). The versioned socket name ensures a GUI update starts a monitor that understands the current request set instead of reusing an older process. Sentry includes detailed command and status events in the heartbeat response; the GUI shows `DEBUG` events when its Debug toggle is enabled and keeps routine status/error messages visible when disabled. Monitor process output is also appended to the per-user `sentry-process.log` data file.

The GUI-to-Sentry `lab-ipv6` connection was validated in the client VM after the installed `monitor.py` and `vpncmd_parsers.py` were updated together. The first partial copy omitted the parser helper and caused the request handler to close before returning a complete result. With both files installed, the GUI connected to the expected SoftEther account. A separate manual test assigned `fd77:77::2/64` to `vpn_lab6` and added a route for `fd88:88::/64` via `fd77:77::1`; three pings to isolated destination `fd88:88::2` succeeded with TTL 63. Those temporary address and route entries were removed. This demonstrates static IPv6 forwarding across the lab tunnel, while Sentry remains uninvolved in IPv6 address and route setup. The server VM did not have working public IPv6 egress.

Sentry can start and stop the SoftEther client service, connect and disconnect the one VPN Gate profile managed by this app, and wait up to 45 seconds for SoftEther to report an established session. The separate VM Lab Debug actions can connect/disconnect only the fixed pre-created lab profile and wait up to 30 seconds for its session status. In the managed-service source, `network_session.py` composes DHCP address acquisition with `network_configurator.py`. That owner applies a physical `/32` route to the selected relay, two IPv4 `/1` routes through the VPN DHCP gateway, and per-link systemd-resolved DNS settings from the validated lease. `route_manager.py` and `dns_manager.py` each persist an exact root-owned rollback journal. After route installation, Sentry now checks that relay lookup selects the physical interface and a public IPv4 lookup selects the tunnel interface, rolling back if either path mismatches. Your manual host run separately confirmed the route, DNS configuration, changed public egress, and working Radiko playback. The new source checks have fake-runner coverage and passed during the latest normal host connection. Sentry refuses pre-existing exact routes, does not replace the original default route, and requires an explicit Disconnect to restore settings. On VPN loss it retains the route/DNS guard until explicit cleanup. On an orderly Sentry service shutdown, the managed reset path disconnects and stops the app-managed VPN client, restores journaled network settings, and removes project-labeled firewall tables. If restoration cannot be verified, cleanup reports the failure and keeps the firewall in place. A forced process kill cannot run this cleanup. IPv6 is not routed. Independent egress verification is not implemented in Sentry. The managed service has a separate opt-in connected-state firewall action described below. DNS recovery clears a journal when `ip` confirms its interface disappeared; if interface inspection fails, the journal remains for retry. The account/profile commands are attempted without elevation to avoid a Polkit prompt for each VPN action; if the installed SoftEther service denies those operations, Sentry reports the management error. The pre-connect TLS probe reads the leaf certificate with verification disabled only to obtain a fingerprint for user review; it sends no application data. The actual SoftEther connection keeps certificate verification enabled and enforces the approved certificate pin. This is trust-on-first-use, so it does not independently authenticate the first certificate. Treat public relays as untrusted: assume their operators can observe or log destinations and traffic that is not protected end-to-end (such as by HTTPS). Sentry does not disconnect arbitrary manually configured SoftEther accounts or provide boot-time lockdown. The connected-state firewall is opt-in.

The GUI-side `SentryController` classifies VPN Gate action results into typed outcomes and updates the connection state before the window handles presentation. The GUI still owns status text, activity-log entries, and certificate/service/refresh dialogs.

The managed Sentry service accepts fixed `enable_firewall`, `repair_firewall`, `release_firewall`, and `reset_managed_state` actions. Enable requires a live app-managed VPN session, active managed DHCP lease, IPv4 route and VPN DNS state, a matching fixed account endpoint, and route lookups that still select the expected physical and VPN interfaces. Sentry leaves unrelated nftables and iptables rules intact, refuses active UFW/firewalld managers, validates its policy with `nft --check`, journals ownership before apply, and verifies its unique table marker and canonical fingerprint of the live rules. The TCP and UDP relay exceptions include `meta skuid 0`, so ordinary-user processes cannot use the relay bootstrap allowance. This identifies the root UID, not the `vpnclient` process specifically. Table and chain policy, expected rule counts, and the relay UID matches are checked through `nft --json list table`; the complete rule fingerprint is still compared with normalized text output. New table comments carry the key/value label `owner=SoftEtherVPN-GUI; component=Sentry; instance=<32 hex digits>`. Repair can remove all orphaned `inet` tables with this exact project marker, including those left by older instances, then apply one fresh policy after the VPN path is verified. If the VPN path is not verified, Repair only clears the labeled orphan tables and reports that the firewall is inactive. It never clears tables without a recognized project label. It can also restore a journaled table that went missing. The GUI's **Shutdown & Clean Up** action disconnects the app-managed VPN, restores journaled Sentry address/routes/DNS, stops the SoftEther Client service, removes all labeled Sentry firewall tables, stops Sentry, and closes the GUI. The window close button uses the same flow when managed Sentry is installed. It does not stop unrelated services or alter unmarked firewall tables. If network cleanup cannot be verified, it keeps the Sentry firewall active, leaves Sentry available for recovery, and reports what failed. Status is Active only while the journal, marker, structural checks, and fingerprint match. A matching owned table with altered rules or a legacy journal without a fingerprint reports Unknown, with Release available for explicit removal. The policy affects locally generated and received traffic for the whole computer. It is opt-in after connection, has no boot-time installation or catalog-fetch exception, and does not route IPv6. A forward-hook chain drops all forwarded traffic while active. This can interrupt network sharing, containers, and virtual machines that route traffic through the client. Disconnect cleans up the VPN address, routes, and DNS while retaining the firewall, so direct traffic stays blocked until explicit Release. Other firewall rules may impose additional blocks. On service startup, Sentry checks a root-owned firewall journal against the live table marker and complete rule fingerprint. A matching interrupted apply is promoted to Active without changing rules. Missing, changed, or uninspectable state remains Unknown for explicit recovery. Source tests simulate crashes before and after nft apply.

An isolated manual DHCP experiment helper, `dhclient_address_hook.py`, is evaluated separately from the monitor and is not enabled by the GUI. Its lease rules are in the backend-independent `lease.py` module. It requires a relay address, rejects local/relay subnet overlap and stale `REBOOT`/`TIMEOUT` lease events, rejects leases shorter than five minutes, and caps applied address lifetime at 24 hours. It changes only the VPN adapter address and ignores DHCP routes and DNS. One relay's address apply, gateway ping, and release were validated manually. Actual dhclient hook integration was not completed because the installed AppArmor profile denied the checkout path; the selected product backend is the built-in Sentry client described below.

The built-in DHCPv4 core is in `dhcp_packet.py` and `dhcp_client.py`. It encodes and parses a strict DHCP subset, including shorter unpadded server replies. The current transport uses an `AF_PACKET` raw socket to send a full Ethernet/IPv4/UDP Discover frame with source `0.0.0.0`, plus a separate cooked packet socket to receive IPv4 frames on the same adapter. Live capture confirmed Discover/Offer on `vpn_vpngate` and no DHCP packets on `eno1`. The offer-only probe reported `10.240.244.238/16` from `10.240.254.254` through relay `219.100.37.118`. Full acquire/release and address apply/release succeeded on that relay. Immediate renewal/apply/release succeeded on relays `219.100.37.118` and `219.100.37.104`. Default route and DNS were not changed; Linux may create a connected subnet route while the address is present. Fake-socket tests cover acquire, NAK/timeout, invalid-offer rejection, DHCPDECLINE after an unusable acknowledged lease, renewal, rebind, and release. The receive path bounds unrelated frames, checks reply source IP and port against the DHCP server identifier, and retries discovery within a bounded wait. After a DHCPNAK, acquisition restarts once with a fresh transaction ID before reporting failure. Lease T1/T2 timing starts when the ACK is accepted. Deterministic fuzz-style tests feed arbitrary and mutated packets to the decoder. `dhcp_address.py` applies only the validated address to the selected adapter, verifies it with `ip`, and records write-ahead recovery state in an atomic mode-0600 journal. During startup recovery, an exact `ip` response that the recorded adapter does not exist means the journaled address cannot remain and can be cleared. Other inspection failures remain errors. `dhcp_lifecycle.py` schedules renewal at T1, rebind at T2, bounded retries, and local address removal at expiry using an injected clock. `network_session.py` composes the DHCP client, journal, and lifecycle behind one service-owned start, poll, stop, and startup-recovery boundary. It rejects inverted/noncontiguous masks. If lifecycle cleanup fails, it retains the exact journal recovery path and retries local address removal. Managed Sentry also removes that address when SoftEther reports the app-managed tunnel disconnected or the client stopped, without attempting remote DHCPRELEASE over a lost tunnel. Unknown SoftEther state does not trigger cleanup. `network_state.py` reads one exact adapter's MAC and local IPv4 snapshot. `MonitorState` and `SentryServer` accept an injected session owner for connect, disconnect, status, and background renewal/expiry polling. The default per-user preview supplies no owner. Live testing confirmed one T1 renewal with the firewall active and confirmed that the firewall remains active after tunnel loss. T2/rebind/expiry, comprehensive route/DNS failure injection, and installed-service sandbox/capability testing remain future steps.

For a manual transport probe, `manual_dhcp_transport_probe.py` sends one DHCPDISCOVER and validates the returned DHCPOFFER on exactly the named `vpn_*` adapter. The default mode does not send DHCPREQUEST. It requires `CAP_NET_RAW` (the documented `sudo` command provides it) and uses interface-bound `AF_PACKET` sockets. It does not modify routes, DNS, firewall, or interface configuration. Use it only while the selected SoftEther session is connected. A capture confirmed Discover source `0.0.0.0`, a matching Offer on the VPN adapter, and no DHCP packets leaving `eno1`.

To test the complete built-in exchange without assigning the address, use the opt-in `--acquire-release` mode. It sends DISCOVER/OFFER/REQUEST/ACK, validates the acknowledged lease, then sends DHCPRELEASE. The lease is briefly granted by the server, but no address, route, or DNS is configured locally. Run from `linux-client-gui/`:

```bash
sudo .venv/bin/python -m sentry.manual_dhcp_transport_probe \
  --interface vpn_vpngate --relay 219.100.37.118 --acquire-release
```

If DHCPRELEASE fails, the address is still not applied locally; the server's reservation will expire according to its lease timer.

To exercise the live renewal exchange once before releasing, add
`--renew-once` to the same command. A first live run found that overlap checking
counted the VPN adapter's own connected route after address application; the
probe now excludes only the matching connected route for the address on that
adapter, while continuing to check other routes on it and all routes on other
interfaces. The corrected command succeeded live: it received a renewal ACK
for `10.240.136.178/16`, released the DHCP lease, and removed the journaled
address. This checks a renewal REQUEST/ACK immediately; it does not wait for
the real lease T1 timer. T1/T2 scheduling remains covered by fake-clock tests
and still needs installed-service integration.

```bash
sudo .venv/bin/python -m sentry.manual_dhcp_transport_probe \
  --interface vpn_vpngate --relay 219.100.37.118 \
  --acquire-release --renew-once
```

For a bounded live T1 check on a controlled lab hub, use
`--wait-for-t1 --apply-address` with a lease of 600 seconds or less. The probe
checks an offer first and refuses a longer lease before applying an address.
It then uses `DhcpLeaseLifecycle` to acquire and apply the lease, waits for the
real T1 deadline, verifies a renewal ACK, and releases the lease and exact
journaled address. It does not configure routes or DNS. This exercises the
lease lifecycle code directly, not Sentry's service event loop or the firewall.
On a 300-second lab lease, T1 is about 150 seconds.

```bash
sudo .venv/bin/python -m sentry.manual_dhcp_transport_probe \
  --interface vpn_lab6 --relay 192.168.77.1 \
  --acquire-release --apply-address --wait-for-t1
```

To exercise T2, use `--wait-for-t2` with the same short lab lease. This mode
deliberately simulates timed-out T1 renewals inside the probe, then sends a
real broadcast DHCP rebind at T2 and checks the ACK. On a 300-second lease,
the lifecycle reaches T2 at about 262 seconds and may retry until about 270
seconds before the next scheduled attempt. It then releases the lease and
removes the exact journaled address. The simulated T1 timeouts do not represent
packet loss on the wire.

```bash
sudo .venv/bin/python -m sentry.manual_dhcp_transport_probe \
  --interface vpn_lab6 --relay 192.168.77.1 \
  --acquire-release --apply-address --wait-for-t2
```

For local expiry cleanup, `--wait-for-expiry` intentionally withholds renewal
and rebind results in the probe until the short lease expires. The lifecycle
must remove its journaled adapter address at expiry. The server lease also
expires naturally; the test does not send DHCPRELEASE after expiry. On a
300-second lease, this takes about five minutes.

```bash
sudo .venv/bin/python -m sentry.manual_dhcp_transport_probe \
  --interface vpn_lab6 --relay 192.168.77.1 \
  --acquire-release --apply-address --wait-for-expiry
```

Do not use the two-hour default lab lease for this mode. Change only the
isolated `IPV6LAB` hub's DHCP lease duration to 300 seconds for the test, then
restore it to 7200 seconds afterward. Keep the lab VPN connected and Sentry's
firewall inactive. These modes exercise the lifecycle code directly, not
Sentry's service event loop or firewall. The 300-second T1, T2/rebind, and
expiry checks passed live in the lab. T2 intentionally simulated failed T1
renewals before a real broadcast rebind. Expiry intentionally simulated failed
renewals and rebind until local address cleanup at the lease deadline. These
injected timeouts do not represent packet loss observed on the wire.

To also test address application, add `--apply-address`:

```bash
sudo .venv/bin/python -m sentry.manual_dhcp_transport_probe \
  --interface vpn_vpngate --relay 219.100.37.118 \
  --acquire-release --apply-address
```

This requires `sudo`. It recovers any previous journaled address from this
manual helper, completes the DHCP handshake, journals and applies the validated
IPv4 address with its lease lifetime, then sends DHCPRELEASE and removes exactly
that journaled address. It was validated on relay `219.100.37.118`; the address
was applied and verified, DHCPRELEASE succeeded, and the address was removed.
Linux may add a connected subnet route while the address is present; the helper
does not change the default route or DNS. It cleans up the address even if
DHCPRELEASE fails. If local cleanup itself fails, the root-owned journal remains
for recovery and the address has its lease-time expiry.

For offer-only mode, omit both options:

```bash
sudo .venv/bin/python -m sentry.manual_dhcp_transport_probe \
  --interface vpn_vpngate --relay 115.179.206.241
```

Replace the relay with the IPv4 address of the server currently connected in the GUI. Do not run the probe while another DHCP client is bound to port 68 for `vpn_vpngate`.

When the GUI starts this preview monitor, stdout and stderr are redirected to the per-user `sentry-process.log`, which rotates at 1 MiB and retains one backup. This bounds process-output storage to roughly 2 MiB. Startup output is captured there even before the monitor's logger initializes. The GUI waits briefly for the control socket before beginning heartbeats and reports a child-process exit or socket startup timeout with the process-log location.

The GUI detects Sentry loss when its status heartbeat fails. Sentry detects a lost GUI heartbeat and reports the GUI's instance marker, peer PID, and whether that PID still has the same process start time; this helps distinguish a GUI that is alive from one that exited or was killed. At GUI startup, the controller checks versioned monitor sockets only inside the current user's private runtime directory. It reuses the current monitor, preserves other monitors with a live or not-yet-used GUI heartbeat, removes an owned socket only when no monitor responds and no matching monitor process exists, and signals only an obsolete same-user monitor whose heartbeat is lost, GUI process is confirmed gone, and exact script/socket process arguments are verified. When GUI liveness is unknown, the monitor is preserved. Uncertain processes and other users' applications are left untouched. Closing the GUI does not stop the reusable monitor.

For the installed product, Sentry should run as a systemd-managed service and accept only fixed actions over a group-restricted Unix socket under `/run`, with peer-credential checks and per-request authorization. Installation should request administrator authorization once and grant selected local users access through a dedicated group. That lets authorized users start or stop the service without an authentication prompt each time; it does not save or reuse an administrator password. Sentry must never accept arbitrary commands, add broad passwordless sudo rules, or require the GUI to run as root. The current per-user `pkexec` mechanism is only a development bridge until this managed service is packaged.

The installed-service security boundary, one-time setup authorization, API, state ownership, crash recovery, and packaging behavior are described in the [Sentry design](../../docs/linux-client-gui/SENTRY_DESIGN.md). These are planned behaviors and do not describe the current per-user preview as an installed system service.

Sentry should be packaged as a companion component with the GUI in this repository, not developed as an unrelated Git repository. The eventual GUI package may depend on the Sentry package and the existing SoftEther VPN Client package.

For a manual smoke check, run `python3 monitor.py` from this directory in one terminal. The GUI will connect automatically. The GUI also starts the monitor automatically when it is absent. Use **Start** or **Stop** in the SoftEther Client safety card for service control. Select a current VPN Gate entry and click **Connect** to try the default anonymous profile; the GUI offers to start the service when it is stopped and offers a catalog refresh when no standard listener can establish a session.
