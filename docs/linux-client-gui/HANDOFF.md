# Linux GUI development handoff

Updated: 2026-12-29

This is a short current-status handoff. The root [Agent Guide](../../AGENTS.md)
remains the standing rules and file map; the [fix log](FIX_LOG.md) is the
chronological record.

## Current state

- **Localization update:** the GUI now has Qt Linguist catalogs and a Language
  menu for system language, English, French, and Japanese. The selected value
  persists in the per-user INI and is applied after restart. Japanese covers
  all extracted app-owned strings; French is partial and falls back to English
  for unfinished entries. The catalog contributor workflow is documented in
  [`translations/README.md`](../../linux-client-gui/translations/README.md).
  Future translated quick-reference guides are tracked in the roadmap.

- The GUI and managed Sentry provide VPN Gate browsing, per-user favorites and
  labels, connection/service controls, DHCPv4, IPv4 routes, and per-link DNS.
  The GUI remains unprivileged. The installed service is manually installed
  for development; there is no distributable package yet.
- **Host validation:** managed Sentry acquired a VPN Gate lease, installed
  Sentry-owned IPv4 routes and VPN-link DNS, routed public traffic through the
  tunnel, and produced public egress `219.100.37.239`. The user confirmed
  Radiko playback. Explicit disconnect restored the ordinary host route and
  removed the VPN address. This is not firewall protection; IPv6 is unmanaged.
- **VM validation (2026-12-27):** two Linux Mint 22.3 VMs now provide a
  controlled SoftEther Server/client lab on an isolated VirtualBox internal
  network. The LAB hub, SecureNAT, client account, DHCP lease, gateway
  reachability, manual route/DNS/HTTPS test, and cleanup were verified. The
  server unit and client network configuration survived reboot. Managed Sentry
  and the GUI also reconnected through public VPN Gate in the client VM after
  reboot. GUI **Stop** removed the VPN adapter and owned routes, returning the
  VM to NAT routing. There is no kill switch, so this cleanup permits ordinary
  internet access again.
- **Direct underlay failover (2026-12-29):** the client VM has a second
  VirtualBox NAT network on adapter 3 using VirtIO. Its `enp0s9` interface
  received `10.0.4.10/24`. A ten-check rollback-protected test passed with the
  VPN disconnected and Sentry firewall inactive. It confirmed direct HTTPS
  egress through `enp0s9` before and while `enp0s8` was down, then restored
  the preferred primary route. This does not test VPN reconnect or Sentry
  firewall failover. The E1000 model's first boot showed RCU stalls; the cause
  remains unconfirmed. Diagnostic scripts are
  `linux-client-gui/test_underlay_adapter.sh` and
  `linux-client-gui/test_underlay_failover.sh`.
- **VPN over backup underlay (2026-12-29):** `test_vpn_backup_underlay.sh`
  passed all ten checks. With Sentry available, VPN disconnected, and the
  firewall table absent, it connected VPN Gate after taking primary `enp0s8`
  down. The relay route used backup `enp0s9`, public HTTPS used
  `vpn_vpngate`, and restoring `enp0s8` left the VPN session and tunnel route
  active. Firewall behavior on the backup link is still untested.
- The live DHCP renewal test completed with the Sentry firewall active. A
  renewal event was observed while the VPN route, DNS, and firewall remained
  active. T2/rebind and lease-expiry behavior remain outstanding.
- The **VM Lab Debug** menu was installed and tested through the client VM.
  Sentry connected the pre-created `lab-ipv6` profile at `192.168.77.1:443`
  on hub `IPV6LAB` and adapter `lab6`. The first update omitted the paired
  `vpncmd_parsers.py` helper and caused an incomplete request. Installing the
  parser and monitor modules together fixed it. With the GUI lab connection
  active, a manual client address `fd77:77::2/64` and route for
  `fd88:88::/64` via `fd77:77::1` produced 3/3 successful pings to a second
  isolated namespace at `fd88:88::2` with TTL 63. The temporary route and
  address were removed after testing. This validates static IPv6 transport
  through one lab router, not Sentry-managed IPv6 or public IPv6 egress. The
  server VM's `curl -6` test failed. The fixed lab actions still do not change
  routes, DNS, or firewall state and refuse to connect while another SoftEther
  profile is active.
- The repository is shared read-only to `SoftEther-Lab-Client` as
  `SoftEtherGUI`, mounted at `/mnt/softether-gui`. The guest user is in `vboxsf`
  and can read the source. `vm-lab/share_project.sh` manages that host-side
  share. Updated firewall status modules and dependencies have been installed
  into the VM's managed Sentry service and checked after a service restart.
- A new `SOFTETHER_SENTRY_DISABLE_ROUTE_DNS=1` systemd environment switch is
  implemented and unit-tested. It disables only managed routes and VPN DNS,
  keeps DHCP/address handling active, and defaults to the existing routed
  behavior. The client VM confirmed the disabled mode, then removed the
  test-only systemd drop-in and verified that public IPv4 uses `vpn_vpngate`,
  the selected relay stays on the NAT underlay, and DNS is assigned to the VPN
  link.
- The GUI now has a per-user single-instance lock and activation socket. The
  user verified in the client VM that a second launch focuses the existing
  window instead of creating another instance. The repo includes
  `linux-client-gui/run_gui.sh` for starting with `.venv`.
- The workspace now gives the activity log a larger default share and a
  thicker draggable divider. Both browser and server-details columns use
  scroll areas. The server sort selector supports ascending/descending order
  through a direction button or by selecting the active option again. Sort
  direction and splitter sizes are per-user settings. This layout change
  passed local tests but has not yet been visually checked in the client VM.
- Firewall work includes an opt-in connected-state nftables policy wired to
  managed Sentry and the safety-card Enable/Release buttons.
  The client VM validated the generated syntax, then applied it with a
  five-minute systemd rollback timer. While active, VPN egress succeeded with
  public IP `219.100.37.240`, and a request explicitly bound to underlay
  `enp0s8` timed out as expected. The table was deleted and the timer stopped.
  Before this run, the VM had no nftables tables and UFW was inactive. The
  policy still lacks catalog bootstrap rules and is not a boot-lockdown
  implementation. Coexistence with active firewall managers and crash/restart
  behavior remain untested. In a later temporary run,
  disconnect restored NAT routing and cleared VPN DNS while the firewall
  blocked public egress. The first snapshot still showed the tunnel IPv4
  address, though a later snapshot showed it gone after the rollback timer
  expired. The Sentry state directory was empty afterward. Immediate
  address-cleanup timing remains unresolved. A read-only offline preflight now
  refuses known nftables/UFW/firewalld/iptables state and inspection errors.
  Run it in the VM with
  `sudo .venv/bin/python -m sentry.manual_firewall_preflight`. The managed
  action path reruns this check before apply. It still cannot claim
  compatibility with every firewall implementation. The client VM preflight
  passed with all four known checks clear. The service now accepts fixed
  enable/release actions, checks the active route, DNS, DHCP lease, VPN account,
  relay, and interface state before applying, and deletes only its journaled
  table. The first GUI-to-service VM test passed. Enable installed the table
  for relay `219.100.37.118`, public egress through the tunnel returned
  `219.100.37.240`, and the underlay-bound request on `enp0s8` timed out.
  Release removed the table and the card returned to Inactive. This policy
  affects locally generated and received traffic for the whole computer.
  There is no boot ordering or catalog bootstrap. A service/process failure can
  leave the table active for recovery after the managed service returns.
- A combined read-only firewall preflight and syntax checker is available in
  source. In the client VM, use the current connected relay address:

  ```bash
  sudo .venv/bin/python -m sentry.manual_firewall_check \
    --underlay enp0s8 --tunnel vpn_vpngate --relay <connected-relay-ip> --port 443
  ```

  It checks known firewall state and runs `nft --check`; it never applies
  rules.
- An interactive wrapper, `test_firewall_and_disconnect.sh`, runs the
  connected read-only check, pauses for GUI disconnect and records cleanup
  state, then asks for reconnection before the temporary firewall test. It
  validates VPN egress, checks a baseline underlay-bound request, arms a
  five-minute systemd rollback, applies the connected-state table, tests
  tunnel egress and underlay blocking, then asks for disconnect while the
  table remains active. It checks cleanup and continued blocking before
  removing the table and verifying egress resumes. If the script exits
  unexpectedly after arming rollback, the timer remains active. The underlay
  baseline deliberately contacts `api.ipify.org` directly. Run it from the VM
  project copy while connected:

  ```bash
  ./test_firewall_and_disconnect.sh <connected-relay-ip> [relay-tcp-port]
  ```

  It writes terminal output to `/tmp/softether-firewall-disconnect-*.log`.
  Include the GUI's disconnect/DHCP lines when sharing the report, since those
  are not guaranteed to appear in the system service journal. The temporary
  policy affects the entire client VM and is not a boot-lockdown test.
- The next standalone recovery check is `test_firewall_rollback.sh`. Copy it
  into the VM project folder and run it while connected:

  ```bash
  ./test_firewall_rollback.sh 219.100.37.118 443
  ```

  It arms the five-minute systemd timer, applies the connected-state table,
  waits without manually removing it, and checks tunnel egress after expiry.
  The user ran it successfully. The timer service journal recorded successful
  execution, the table disappeared, and VPN egress remained
  `219.100.37.240`.
- The user ran all four stages successfully in the client VM. With the table
  active, VPN egress succeeded as `219.100.37.240` and an underlay-bound
  request timed out. The user disconnected while the table remained active.
  GUI and terminal output confirmed DHCP/address cleanup, no protocol-200
  routes, no VPN-link DNS scope, and blocked public egress. After table
  removal, ordinary underlay egress resumed as `66.220.205.5`. The temporary
  table was absent afterward. This is one VM test on an initially
  empty/inactive firewall baseline. The post-disconnect request timed out
  during DNS resolution, so a direct numeric-IP probe after disconnect remains
  useful. Automatic timer expiry, IPv6 behavior, boot lockdown, crash/reboot,
  and coexistence remain untested.
- The first manual safety-card enable/release test succeeded, then the user
  saw `QThread: Destroyed while thread '' is still running` and the GUI
  aborted. Sentry's later status was inactive and the nftables table was
  absent, confirming release had completed. The source now retains action
  threads until Qt signals completion and briefly blocks window close if an
  action is still running. Local full tests, Ruff, and configured mypy pass.
  The user then tested the updated GUI in the client VM, reconnecting, enabling,
  and releasing the firewall without another abort. The log reported successful
  release and `sudo nft list tables` returned no tables.
- The source now retains the DHCP/address cleanup detail in the disconnect
  status alongside route/DNS restoration, and the user confirmed the full
  cleanup detail in the VM GUI log.
- The server VM's systemd unit was created manually for the lab and is not a
  product installer component. The future server-management UI remains an
  exploration track.
- Work locally. Never push to `origin`; push to `myfork` only when the user
  explicitly asks.

## Important limits

- A connected SoftEther session does not mean that the VPN adapter is fully
  configured, system routes or DNS use the tunnel, or traffic egress is
  protected.
- Immediate renewal REQUEST/ACK, DHCPRELEASE, and journaled address cleanup
  have succeeded live on two relays. Timed T1/T2 behavior, rebind, unclean
  Sentry exit/lease expiry, and full target-distribution sandbox behavior
  remain unverified. One live managed-service run acquired/applied a DHCP
  address under the current unit.
- Route/DNS selection and public IPv4 egress were live-checked on one host.
  A user-run DNS query used `vpn_vpngate`, but DNS leak behavior and Sentry's
  independent query/egress verification remain unverified. Cleanup under
  failure injection and IPv6 routing/blocking remain unverified. A
  connected-state firewall policy was manually tested in the client VM,
  including disconnect while active, but startup lockdown, active
  firewall-manager coexistence, and firewall behavior on crash or restart
  remain unimplemented or unverified. Keep
  the status text explicit about
  these limits. On the tested host, `ip -6 route` had only link-local routes
  and a public IPv6 route lookup returned unreachable. That is a host-specific
  observation, not IPv6 tunnel or leak protection.
- The first connected-firewall hardening change is tested in the client VM.
  Tunnel input now allows established/related traffic and IPv6 neighbor
  discovery, with invalid conntrack packets dropped. VPN traffic, VPN-link
  DNS, and public egress worked. With the table active, disconnect/reconnect
  to relay `219.100.37.118` acquired a new `10.240.222.78/16` lease and
  restored routes and DNS. Release removed the table. DHCP renewal while the
  firewall is active and inbound traffic remain to be tested. The broad relay
  UDP acceleration allowance is unchanged.
- On 2026-12-28, the user captured the full live nftables ruleset while the
  VPN and Sentry firewall were active. It contained only the owned Sentry
  table, with the expected drop-by-default chains and current rules. The
  installed `vpncmd` help does not include `DISABLEUDP` for
  `AccountDetailSet`; that attempted change was rejected and the session
  stayed UDP-accelerated. Capture showed traffic on negotiated relay port
  `40003`, so do not hardcode that observed port. Current policy still allows
  UDP to any port on the selected relay.
- VPN Gate relays are untrusted and may observe traffic not protected
  end-to-end. Certificate pinning is trust-on-first-use.

## Next work

1. The client-VM namespace test passed: its routed flow worked before Enable,
   stopped while the Sentry table was active, and worked again after Release.
   Disconnect with the table active also kept direct traffic blocked until
   Release. `test_firewall_stop.sh` also passed. After GUI Stop, the table
   stayed active and direct numeric-IP egress remained blocked. Release removed
   the table and direct egress resumed. Source tests simulate crashes before
   and after nft apply. The VM Sentry crash/restart test passed after
   installing updated `dhcp_address.py`, `network_session.py`, `monitor.py`,
   and `system_service.py`. The table survived the crash and underlay egress
   stayed blocked. The SoftEther Client service was stopped after restart, so
   the user used Stop instead of the unavailable Disconnect action. Sentry
   restored route/DNS state, and Release restored direct egress. The test
   script now allows that Stop path. A normal GUI Disconnect test also passed
   with the firewall active. Address, Sentry routes, and VPN DNS were removed,
   underlay egress stayed blocked, and direct numeric-IP egress resumed after
   Release. The live DHCP renewal test later observed a T1 renewal with
   protection intact. T2/rebind and lease expiry remain outstanding.
2. Revisit UDP narrowing after identifying a supported way to constrain the
   negotiated acceleration endpoint or disable acceleration. Until then,
   document that any UDP port to the selected relay is allowed.
3. Test Sentry firewall behavior over the backup NAT adapter, then test VPN
   recovery after loss of both underlays. The VPN-over-backup session and
   primary restoration passed with the firewall inactive. Keep this separate
   from production IPv6 address/route management.
4. Exclude VM Lab Debug and route/DNS test switches from packaged builds,
   review firewall preflight portability, and stabilize any reproducibly flaky
   asynchronous tests. Return to the GUI layout visual check when convenient.
6. Package only after the firewall and route/DNS lifecycle behavior has a
   tested failure and recovery story. Keep future server-management UI
   exploration separate.

## Current tunnel-loss test finding

An external `AccountDisconnect` test in the client VM confirmed that the
connected firewall blocked direct underlay egress. The VPN adapter address
disappeared, `ip -4 route show proto 200` was empty, and public traffic selected
`enp0s8`, while Sentry still described its journaled route/DNS guard as
retained. Source status now verifies journaled routes and marks routing unknown
when they are absent or cannot be inspected. The client-VM retest showed this
warning, confirmed the firewall remained active, then used Stop and Release to
restore normal networking. The rollback timer was stopped. A later live DHCP
renewal test confirmed one T1 renewal while the VPN and Sentry firewall
remained active. T2/rebind and lease-expiry behavior are still outstanding.

## Development commands

From `linux-client-gui/`:

```bash
. .venv/bin/activate
QT_QPA_PLATFORM=offscreen python -m pytest -q
python -m ruff check .
python -m mypy
```

Run the preview with `python main.py` after installing its runtime dependencies.
Check `git status` before editing or committing. Work locally; do not access
GitHub or push unless the user explicitly asks.

## Read first

- [Prototype usage](../../linux-client-gui/README.md)
- [Product and architecture overview](README.md)
- [Roadmap](ROADMAP.md)
- [Fix log](FIX_LOG.md)
- [Sentry design](SENTRY_DESIGN.md)
- [Sentry prototype notes](../../linux-client-gui/sentry/README.md)
