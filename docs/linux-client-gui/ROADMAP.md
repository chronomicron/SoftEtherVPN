# Linux Client GUI Roadmap

This roadmap tracks the Linux-first GUI and Sentry prototype. It has no target dates. The current behavior is described in the [GUI README](../../linux-client-gui/README.md); background design and constraints are in the [design overview](README.md).

The installed Sentry privilege and lifecycle design is documented in [SENTRY_DESIGN.md](SENTRY_DESIGN.md). Managed Sentry has passed live DHCP, IPv4 route, VPN-link DNS, and public-egress checks on the user's host and in a Linux Mint client VM. The user confirmed Radiko playback through a Japan-based VPN egress on the host. The two-VM lab also validated a controlled SoftEther client/server connection, SecureNAT traffic, the GUI-to-Sentry lab connection, and static IPv6 lab routing. Explicit disconnect and client-service Stop cleanup have been observed. The opt-in connected-state firewall path has passed GUI-to-service testing in the client VM. Its forwarding drop policy was also validated through a disposable routed namespace. Boot-time lockdown and production IPv6 routing remain unimplemented.

## Current baseline

- **Done:** PySide6 interface with persistent safety dashboard, country/server browser, search, sorting, saved favorites with latest-catalog and active-connection markers, per-favorite location labels and notes, server details, terminal-style activity log, and a custom RJ45-plug application/window icon.
- **Done (translation infrastructure):** Qt Linguist `.ts` catalogs, the Language menu, and per-user INI persistence support system language, English, French, and Japanese. Japanese is complete for extracted source strings; French is partial and falls back to English for unfinished entries. App-authored messages translate templates before formatting, GUI-generated status labels are localized, and internal state comparisons use untranslated identifiers. The language prompt offers **Restart now** or **Cancel**. Restart now relaunches only the GUI. An AST regression test checks translation call order and a runtime test verifies a Japanese status message. Raw server/protocol output and inserted diagnostic details remain in their original language. See [`translations/README.md`](../../linux-client-gui/translations/README.md) for contributor workflow.
- **Done (About and release checks):** the About menu identifies the GUI as an independent community companion, links to official SoftEther project information, credits Linux GUI development to `chronomicron`, displays the repository's Apache License 2.0, and checks latest published GitHub release metadata for the official repository and the GUI development fork. The check is informational and does not install code. Automatic installation remains future work until versioned, verified release artifacts and a safe Sentry/GUI update flow exist.
- **Done (localized control guidance):** short hover tooltips explain primary menu actions, all four safety-card headings, VPN and service controls, firewall actions, automatic-firewall preference, server search/sorting and catalog fields, favorites, and activity-log actions. The automatic-firewall checkbox uses light text on its dark-blue card. Tooltip strings use Qt translation calls and are translated in the Japanese catalog and the new safety-card French entries; the broader French catalog remains partial with English fallback.
- **Done:** per-user INI settings, catalog cache, favorites, and log under XDG config/data paths.
- **Future:** package and sign versioned GUI/Sentry release artifacts, then design a user-confirmed updater with integrity verification, rollback, and service-safe Sentry installation. Do not update the SoftEther Client engine as part of GUI self-update.
- **Done:** VPN Gate CSV catalog refresh, plus HTML-page enrichment for SoftEther TCP port metadata.
- **Done:** per-user Sentry monitor and versioned local socket protocol with heartbeat/status reporting.
- **Done:** fixed SoftEther Client start/stop actions and one app-managed anonymous VPN Gate profile, including certificate fingerprint review and pinning.
- **Done in source and validated through the client VM:** a separate `VM Lab Debug` menu reports and connects only the pre-created `lab-ipv6` profile at `192.168.77.1:443` on hub `IPV6LAB` and adapter `lab6`. The fixed actions reject account endpoint mismatch and any other active SoftEther profile, do not create or edit the account, and do not manage routes, DNS, or firewall rules. The first VM update omitted `vpncmd_parsers.py`, causing the monitor action to close with an incomplete response. Installing the parser and monitor modules together fixed the issue; the GUI then connected to the lab account successfully.
- **Done:** profile setup/connect/disconnect uses unprivileged local `vpncmd`; a user test confirmed setup and connection after authorizing the service start.
- **Done:** preserve the selected SoftEther TCP port when starting the stopped service and resuming a queued connection.
- **Done:** serialize Sentry service/connect/disconnect actions so they cannot interleave changes to the shared profile.
- **Done:** run SoftEther command output with a fixed locale and check batch command success markers.
- **Done:** report the VPN adapter's IPv4 state and current system default-route interface as read-only status when connected.
- **Done (source, UI, and live host check):** resolve the SoftEther adapter to its Linux TAP link using Cedar's `vpn_` plus lowercased adapter-name rule, verify that exact link is up, and display DHCP/address state separately from the SoftEther session. The user's connected-host check confirmed `VPNGate` maps to `vpn_vpngate`. Managed Sentry reports IPv4 route and DNS configuration state. A user-run `resolvectl query example.com` returned results via `vpn_vpngate`. DNS leak/failure behavior and Sentry's independent query verification remain outstanding. The per-user preview does not manage routes or DNS. Linux `vpncmd NicGetSetting` is unsupported, so its Windows-only MAC output is not used.
- **Managed Sentry live check (one host):** after a manual development install, the GUI connected to the system Sentry socket and Sentry acquired/applied `10.239.96.44/16` on `vpn_vpngate` from relay `219.100.37.104` with a 3600-second lease. The card reported the IPv6 link-local address, no IPv6 default route, and the system default route via `eno1`. After GUI disconnect, the IPv4 address was gone and the default route remained via `eno1`. Routes and DNS were not changed. The supplied terminal output does not separately confirm remote DHCPRELEASE. Timed renewal and abrupt-exit recovery remain to be validated.
- **Two-VM lab validated (2026-12-27):** Linux Mint 22.3 client and server VMs use an isolated VirtualBox internal network. A SoftEther Server `LAB` hub with SecureNAT accepted the client account. The client completed DHCP and, during a manual lab-only test, used the assigned address, gateway, default route, and DNS to reach the gateway, `1.1.1.1`, and `https://example.com`; the address, route, and resolver state were then removed and NAT routing restored. Persistent internal addresses, the server's manually installed systemd unit, and a client SoftEther account survived VM reboot. Managed Sentry and the GUI also ran in the client VM after reboot, connected to a public VPN Gate relay, configured VPN IPv4 routes/DNS, and reported public egress. GUI **Stop** removed the adapter and Sentry-owned route state, returning route lookup to the VM NAT adapter. A separately generated connected-state nftables table was manually applied with a timed rollback, passed tunneled egress, and blocked a request bound to the underlay. On disconnect while the table was active, route and DNS cleanup occurred and public egress stayed blocked. The first snapshot still showed the tunnel IPv4 address; a later snapshot after the timer expired showed it gone, so immediate address-cleanup timing needs follow-up. This confirms only a temporary policy on this VM with no existing nftables tables and UFW inactive. Startup lockdown, firewall-manager coexistence, crash/restart behavior, broader failure injection, and packaging remain outstanding.
- **IPv4 underlay fallback validated (2026-12-29, disposable client VM):** a second VirtualBox NAT network was attached as adapter 3 using VirtIO. Linux received `10.0.4.10/24`; its default route was secondary to the existing `enp0s8` NAT route. A ten-check rollback-protected script confirmed that, with the VPN disconnected and Sentry firewall table absent, numeric-IP HTTPS worked through `enp0s9` before and while `enp0s8` was down. Re-enabling the primary connection restored the preferred route. The first VM boot with adapter 3 using the E1000 model stalled; a later boot with adapter 3 disabled was normal, and the VirtIO adapter booted normally. This correlation does not establish the cause. The initial DHCP pool overlapped VirtualBox's DNS proxy address `10.0.4.3`; moving the pool start to `.10` and clearing the stale lease resolved the address conflict. This validates direct IPv4 route failover only. VPN reconnection and failover with the Sentry firewall active remain untested. The diagnostic and failover scripts are `linux-client-gui/test_underlay_adapter.sh` and `linux-client-gui/test_underlay_failover.sh`.
- **VPN connection over backup underlay validated (2026-12-29, disposable client VM):** `test_vpn_backup_underlay.sh` passed all ten checks. With the firewall table absent, the test took primary `enp0s8` down, connected VPN Gate through backup `enp0s9`, verified the relay route used `enp0s9` and public HTTPS used `vpn_vpngate`, then restored `enp0s8` while the VPN session and tunnel route remained active. This did not test the Sentry firewall on the backup link or recovery after losing both underlays.
- **Firewall-on backup-underlay reconnect validated (2026-12-30, disposable client VM):** the final `test_firewall_backup_reconnect.sh` run passed every check. The existing session dropped after primary `enp0s8` went down; direct backup-bound HTTPS stayed blocked. A fresh GUI reconnect over backup `enp0s9` passed tunneled HTTPS while direct backup HTTPS remained blocked. After GUI Disconnect, the 20-second retry confirmed the relay route returned to primary `enp0s8`; GUI Release removed the Sentry table and both rollback timers were stopped. The host capture covered the run: 205 relay packets on primary, 258 on backup, and no direct `1.1.1.1:443` packets on any NIC. A preceding run still failed its route restoration check after 20 seconds, so the final pass verifies the recovery path in this run but does not establish that route restoration is deterministic across every run. Packet capture timestamps are offset and are not used to align against GUI log times.
- **Reconnect-test preflight stopped safely (2026-12-30):** a later attempt started while the VPN profile was disconnected (`vpncmd` error 37), the public route used backup `enp0s9`, DNS failed, and the Sentry table remained active. The test stopped at its baseline HTTPS check before changing links or arming timers. In a subsequent GUI attempt the VPN connected and the firewall was enabled, then SoftEther disconnected about 51 seconds later. A Connect attempt while guarded was refused; GUI Disconnect completed route/DNS cleanup. Host capture from that attempt showed relay traffic using backup source `10.0.4.10`, then a TCP reset from relay `219.100.37.118` for a connection attempt sourced through primary `10.0.3.15`; the backup-side connection later also received a reset. No `1.1.1.1:443` packets appeared. This was setup/recovery activity, not a completed failover test, and the capture does not establish why the relay reset the connections. The script now explains its preconditions and guarded-state recovery, prints a baseline failure snapshot, and reports the DNS and firewall-table checks.
- **Client-NIC capture during firewall-on tunnel loss (2026-12-29, disposable client VM):** after external `AccountDisconnect` with the Sentry firewall active, the VirtualBox NAT NIC capture contained 71 IPv4 packets, all to or from relay `219.100.37.118` (42 TCP and 29 UDP). No other IPv4 or DHCP packets appeared. The internal NIC showed ARP only and the backup NAT-network NIC showed no traffic. The guest still had the Sentry table and an underlay-bound HTTPS request timed out. This closes the requested packet-capture observation for this scenario, not every interface or firewall state. VirtualBox PCAP timestamps rendered near the Unix epoch and could not be aligned directly with the GUI activity-log clock.
- **Existing-firewall preflight refusal (2026-12-30, disposable client VM):** while the VPN, DHCP, routes, and DNS were active and the Sentry firewall was inactive, `test_firewall_coexistence_preflight.sh` created an empty, non-filtering nftables table with a five-minute rollback. GUI Enable was refused with “Existing nftables tables were found; coexistence is not validated.” Sentry remained inactive and left the unrelated empty table present. A separate live test enabled UFW under a five-minute rollback while VPN Gate was connected. GUI Enable was also refused. The user disabled UFW and stopped the timer. This recorded behavior was overly restrictive for unrelated tables and has been replaced by additive coexistence in source. Active firewalld, Docker-created rules, and an IPv6-capable underlay remain untested.
- **Isolated lab-server firewall policy and client-NIC capture (2026-12-30):** in the two-VM lab, the client at `192.168.77.2/24` kept its `lab-ipv6` session to the server at `192.168.77.1:443`. `test_firewall_lab_server.sh` applied a separate temporary default-drop table, allowed a new relay TCP connection, preserved the existing lab session, and blocked direct numeric-IP HTTPS over the NAT underlay. Its five-minute rollback was stopped after removing only the probe table. A host capture recorded traffic on all three client NICs; there were no packets to `1.1.1.1:443` on any capture. A first invocation stopped safely because the lab profile was disconnected. The successful run does not exercise the GUI-managed Sentry firewall.
- **Sentry firewall tunnel-loss capture (2026-12-30):** with VPN Gate relay `219.100.37.118` connected and the GUI-managed firewall Active, an external `AccountDisconnect` dropped the VPN session. The Sentry table remained present, a direct HTTPS request bound to `enp0s8` timed out, and GUI Release completed. The VirtualBox NAT NIC capture had no packets to `1.1.1.1:443`. The client-side five-minute rollback timer was stopped after Release. This verifies one numeric IPv4 destination and one capture window. It does not establish general IPv4 or IPv6 leak protection.
- **VirtualBox guest boot instability (2026-12-30):** both Mint guests showed kernel RCU stall warnings while starting systemd services under kernel `7.0.0-56-generic`. The server root filesystem `/dev/sda3` required one manual fsck repair after an unclean or incomplete shutdown; it then booted read/write with free space and no current I/O errors. The prior guest journal records that shutdown was requested but does not show its final completion. Cause of the RCU stalls and filesystem inconsistency remains undetermined. Treat these as lab environment issues, separate from firewall test results.
- **IPv6 lab transport and routed path validated (2026-12-28):** a separate `IPV6LAB` hub bridged to a SoftEther-created TAP carried IPv6 neighbor discovery and static-address traffic. Through the GUI's fixed `lab-ipv6` connection, the client VM manually added `fd77:77::2/64` to `vpn_lab6` and a route for `fd88:88::/64` through `fd77:77::1`. It reached the first isolated server-side namespace at `fd77:77::1` and a second namespace at `fd88:88::2` with 3/3 successful pings and TTL 63. The temporary client address and route were then removed. This confirms static IPv6 transport and one routed hop inside the lab. It does not validate Sentry-managed IPv6 address/route setup or public IPv6 egress. The server VM's `curl -6` egress test failed, and automatic address configuration remains unverified.
- **Firewall development preflight and recovery (source/tests and focused live checks):** unrelated nftables and iptables tables are preserved and no longer block additive Sentry activation. A client-VM test confirmed Sentry Enable and Release preserved an unrelated empty nftables table and the test removed only its own table. Active UFW and firewalld remain refused. New table comments identify `owner=SoftEtherVPN-GUI`, `component=Sentry`, and a random instance ID. Repair can remove all orphaned `inet` tables with the exact project marker, then apply one fresh policy after verifying the live VPN path. It leaves every unmarked table untouched. Automated tests cover multiple orphaned tables, legacy labels, and unrelated tables. Coexistence with active foreign chains remains unverified.
- **Firewall lifecycle prototype (source/tests and client-VM checks):** managed Sentry accepts fixed Enable, Repair, and Release actions. Enable requires an active managed lease, SoftEther connection, owned IPv4 route/DNS state, matching relay/account settings, and verified active route lookups. The manager runs coexistence preflight and `nft --check`, writes a root-owned journal, applies its owned table, and verifies its marker. Release removes only a table matching Sentry's journal and marker. Client-VM checks confirmed VPN egress through the tunnel, blocked underlay-bound traffic, fail-closed Disconnect behavior, and explicit Release. A Sentry process/service failure can leave the table in place for recovery through the managed service.
- **Firewall status and controls (source/tests and initial VM check):** managed Sentry reports `active`, `inactive`, `unknown`, or `not_managed`. The safety card's Repair action now handles an inactive VPN-verified firewall, a journaled missing table, or orphaned project-labeled tables. Active UFW/firewalld and other kernel integrations remain subject to live validation.
- **Managed shutdown cleanup (live VM clean-path check passed):** the confirmed shutdown flow disconnected the VPN, stopped the SoftEther Client and Sentry, left the Sentry table absent, restored both default routes, and left no rollback timers. Failure reporting and preservation of a firewall when route/DNS restoration cannot be verified still need failure-injection validation. The launcher also compares all checkout Sentry Python modules with installed modules, so a changed module is installed even when the protocol number is unchanged. The VM update successfully repaired the service group/restart settings and the GUI connected to the updated Sentry protocol.
- **Effective firewall status verification (source and client VM validated 2026-12-28):** the journal records a canonical fingerprint of the rules observed after apply. Status reports Active only when the live table fingerprint and ownership marker match the journal. In the client VM, an unaltered table reported Active. After a harmless loopback rule was added, the card reported Unknown and kept Release available. Release removed the table, and `nft list tables` was empty afterward. The five-minute rollback timer was stopped. A first apply exposed nft's removal of a redundant ICMPv6 protocol qualifier in rendered output; the normalizer was corrected and the subsequent clean apply passed. Tests also cover legacy records and recovery refusing a changed table.
- **Connected firewall live-ruleset review (2026-12-28):** while the GUI firewall was active, `nft -a list ruleset` showed only the owned `inet softether_sentry` table. Its input/output hooks, drop policies, and rules matched the generated policy in this snapshot. UDP capture showed acceleration traffic between local port `39055` and relay port `40003`. Those values are session observations, not safe constants. The installed `vpncmd` help does not expose `DISABLEUDP` for `AccountDetailSet`; the attempted command was rejected and UDP acceleration remained active. UDP narrowing is deferred until a supported way to constrain the negotiated endpoint or disable acceleration is established. This snapshot does not test coexistence with another host firewall.
- **Read-only firewall check (source/tests only):** one CLI now combines the known-firewall preflight with a generated connected-policy `nft --check`. It provides a single safe VM check before any further implementation. It never applies firewall rules.
- **Progressive client-VM firewall test (all four stages passed, 2026-12-27):** the connected preflight and syntax check passed. Disconnect cleanup removed the tunnel address/routes and VPN DNS. Under the temporary table, VPN egress continued as `219.100.37.240`, while underlay-bound requests timed out. The user then disconnected with the table still loaded. Address/routes/DNS cleanup completed and public egress remained blocked; after table removal, underlay egress resumed as `66.220.205.5`. The post-disconnect request failed during DNS resolution, so direct numeric-IP blocking in that state remains unverified. The table was confirmed absent after cleanup. This is one VM's initially empty-firewall baseline, not a boot-lockdown, IPv6, timer-expiry, crash/reboot, or coexistence test.
- **Automatic rollback test (passed in client VM, 2026-12-27):** `test_firewall_rollback.sh` armed a five-minute systemd timer before applying the temporary policy. The rollback service journal recorded successful execution, the table disappeared without manual deletion, the route remained on `vpn_vpngate`, and egress remained `219.100.37.240`. This verifies the temporary VM test timer. It does not establish reboot-persistent startup lockdown or crash recovery.
- **Verified on one VPN Gate relay:** `vpn_vpngate` received a DHCP ACK for `10.211.1.152/16`, gateway `10.211.254.254`, DNS `10.211.254.254` and `8.8.8.8`, with a 3600-second lease. The diagnostic used `/bin/true`, so it observed the lease without applying address, route, or DNS configuration; other relays may differ.
- **Done (manual address-only validation on one relay):** on relay `115.179.206.241`, DHCP ACKed `10.211.2.4/16`; the gateway replied to 3/3 pings through `vpn_vpngate`; release removed the address. The default route stayed on `eno1`, DNS was unchanged, and Linux created/removed the connected `10.211.0.0/16` adapter route with the address. AppArmor denied the dhclient hook from the checkout, so the hook remains an experiment, not the product backend.
- **Built-in DHCP core implemented; address apply, immediate renewal, release, controlled T1, T2 rebind, and expiry cleanup are live-validated:** `sentry/dhcp_packet.py` encodes/decodes a bounded DHCPv4 subset; `sentry/dhcp_client.py` sends on an interface-bound `AF_PACKET` raw socket using source `0.0.0.0` and receives on a cooked packet socket. On relay `219.100.37.118`, live tests confirmed Discover/Offer, no packets on `eno1`, full ACK/Release, then applied and verified `10.240.89.118/16`, released the lease, and removed the journaled address. Immediate renewal also succeeded on that relay and on `219.100.37.104`, where `10.239.223.224/16` was applied, renewed, released, and removed. In the isolated VM lab, a 300-second SecureNAT lease renewed at T1 after about 150 seconds. The T2 probe intentionally simulated failed T1 requests, then received a real rebind ACK around 270 seconds. The expiry probe simulated renewal/rebind timeouts and confirmed local journaled-address removal at the 300-second deadline. The server lease was restored to 7200 seconds. All three timed checks used the manual lifecycle probe, so they do not validate the installed Sentry service event loop or firewall. The route/DNS defaults were unchanged; Linux may add a connected subnet route while the address is present. The DHCP router option is parsed and validated as metadata only, with no route installation. A false overlap with the VPN adapter's own connected route was fixed by excluding only a connected route that exactly matches an address on that adapter; other routes remain checked. Fake-socket/fake-runner/fake-clock and fuzz-style checks cover protocol and lifecycle behavior. Installed-service sandbox/capability checks and timed behavior through the installed Sentry service remain outstanding.
- **Done (read-only IPv6 diagnostics):** when a session is connected, status reports the VPN adapter's IPv6 addresses and the system IPv6 default-route interface separately from IPv4. This is diagnostic only; IPv6 is not routed or blocked by the prototype and is not protected.
- **Live IPv6 check (one host and relay, 2026-12-26):** while connected to relay `219.100.37.104`, the host had only loopback and link-local IPv6 addresses, no IPv6 default route, and no route to a public IPv6 test address. A `curl -6` request also failed. No IPv6 egress was available in this test. This does not establish behavior on other networks; lockdown must still account for IPv6.
- **Implemented and live-checked on one manually configured host:** `sentry/route_plan.py` describes a pinned physical `/32` relay route plus two tunnel `/1` routes. `route_manager.py` journals owned routes, refuses pre-existing conflicts, and removes only routes matching its journal. It verifies that a relay lookup uses the physical interface and a public IPv4 lookup uses the VPN interface before reporting route setup success. After the user installed these changes, Sentry connected to `219.100.37.104`; the latest lease was `10.239.124.91/16`, and `1.1.1.1` selected `vpn_vpngate` through `10.239.254.254`. The relay lookup selected `eno1`. Sentry reported VPN-link DNS active, and a user-run `resolvectl query example.com` returned on `vpn_vpngate`. Earlier live output confirmed public egress `219.100.37.239`. Explicit disconnect restored both route lookups to `eno1`, removed marked routes, cleared active VPN DNS scopes, and removed the adapter IPv4 address. Tests cover route-path mismatch rollback and recovery when the VPN link has disappeared. Failure-injection, namespace, installed-service sandbox, DNS leak behavior, and Sentry-independent egress/query verification remain outstanding. Sentry retains route/DNS journals through startup/restart or tunnel loss until explicit Disconnect. The tested host had only link-local IPv6 routes and could not route to a public IPv6 address; IPv6 is not routed or blocked by Sentry.
- **Done:** optional verbose debug logging for GUI actions, Sentry messages, SoftEther command output, and connection probes.
- **Done:** fixture-based tests for SoftEther `vpncmd` status/table parsing and VPN Gate HTML port extraction, with pytest, Ruff, and mypy checks in GitHub Actions.
- **Done:** initial Sentry request, connection, service-control, action-lock, and disconnect tests; peer-credential checks now fail closed when unavailable.
- **Done (WP5 dashboard phase rendering):** the safety protection card renders from `ConnectionPhase`; phase changes are logged once in the terminal-style activity log, with source and state details added in Debug mode. The state machine derives connected state from the observed VPN status, uses a `ConnectionAction` enum, and rejects overlapping or phase-invalid operations. All dashboard phases have offscreen presentation coverage.
- **Done:** VPN Gate certificate probing can read legacy relay certificates for fingerprint display; SoftEther still performs certificate verification against the approved pin during connection.
- **Done (WP2 log rotation):** the GUI-launched Sentry monitor rotates `sentry-process.log` at 1 MiB and keeps one backup, bounding the per-user process output to about 2 MiB.
- **Still outstanding:** route/DNS cleanup under failure injection, independent Sentry DNS and egress verification, IPv6 behavior, firewall lockdown, a distributable managed-Sentry package, and kill-switch behavior. Basic route selection, VPN-link DNS, public IPv4 egress, and orderly cleanup have now been observed on the host and in the client VM. Target-system sandbox and broader lifecycle validation remain.
- **Done (design):** [Sentry installed-service design](SENTRY_DESIGN.md), including the one-time installation authorization goal and the unresolved SoftEther management-password boundary. The service has manual development installs on the host and in the client VM; no distributable package exists.

## Upcoming fixes and validation from the latest review

1. **Done: repair translation lookup order and add restart choice.** App-owned
   templates are translated before formatting, display-state labels are
   translated separately, and translated strings do not participate in state
   comparisons. The language prompt offers **Restart now** or **Cancel**.
   AST and Japanese runtime-catalog tests cover the translation path. Raw
   daemon/server details remain in their original language.
2. **Done for the current validation round.** The final live reconnect test
   passed backup VPN reconnection, tunneled HTTPS, direct-backup blocking,
   primary-route restoration, firewall Release, and rollback-timer cleanup.
   The host capture showed relay traffic on both underlays and no direct
   `1.1.1.1:443` packets. A prior run failed the delayed route-restoration
   check, so deterministic behavior across repeated runs remains a follow-up
   reliability item.
3. **Manual guarded-state recovery validated; guided recovery prompt remains.**
   In the final VM test, Disconnect/Clear Guard followed by Connect restored
   the VPN over backup while the firewall remained active. The future UI prompt
   should offer that recovery path, verify the session and network state before
   reporting success, and leave protection active if dismissed.
4. **Done: stabilize the single-instance test.** The test waits up to one
   second for the primary instance's activation signal instead of pumping the
   event loop once and assuming the socket event has arrived.
5. **Choose and document the SoftEther client pair before packaging.** The
   installed Stable 4.44 client did not expose `DISABLEUDP` in
   `AccountDetailSet`, and a separately built Developer 5.02 `vpncmd` could
   not manage that Stable client. Select and test matching `vpnclient` and
   `vpncmd` builds together, including VPN Gate connection and certificate
   behavior plus any supported UDP-acceleration setting. Keep the
   relay-scoped UDP allowance unless a supported control is demonstrated.
6. **Protection test matrix substantially validated.** DHCP T1, T2/rebind,
   and local lease expiry passed using the bounded manual lifecycle probe. An
   installed-Sentry T1 renewal passed with the firewall active. Active UFW and
   firewalld refusal checks passed in the client VM. Docker manager behavior
   remains optional follow-up coverage. The VM's no-firewall public IPv6 HTTPS
   baseline failed, so direct IPv6 blocking remains untested until an underlay
   with working public IPv6 is available. See
   [FIREWALL_TEST_PLAN.md](FIREWALL_TEST_PLAN.md) for scope and evidence.
7. **Prepare test tooling for release.** The firewall test plan now indexes
   prerequisites, rollback behavior, expected observations, and remaining
   environment needs. Keep lab-only and test-only controls out of release
   builds.

## Next: harden the connected-state firewall one change at a time

- **Implemented, awaiting full validation:** the safety dashboard offers an opt-in, per-user INI preference to enable the connected-state firewall after Sentry reports an established VPN session and active DHCP, IPv4 routes, and DNS. On VPN loss while the table is active, the GUI offers reconnect, firewall release, or keep protection active. Reconnect clears guarded VPN route/DNS state and reconnects the last VPN Gate server without releasing the firewall. This is connected-state protection and recovery. Boot-time lockdown, IPv6 VPN routing, and universal firewall-manager coexistence are not provided.
- **Implemented, awaiting host validation:** `run_gui.sh` checks for an existing GUI from this checkout and compares each Sentry Python module in the checkout with the installed module, so same-protocol fixes are updated too. One confirmation allows it to stop the GUI process, update installed Sentry Python modules when needed, and restart Sentry through systemd. It gives the GUI a brief termination period, then force-stops it if needed. Sentry is never force-killed. The Application menu also offers a clean GUI restart. If socket permissions remain denied, a Linux sign-out/sign-in may be needed to refresh desktop group membership.

Keep this work in the client VM with a rollback timer for every test that loads
rules. Each numbered item should be reviewed and tested before starting the
next. Do not test the experimental firewall on the daily-use host.

1. **Done (source and client-VM test): Narrow tunnel ingress.** The source now
   accepts established/related traffic and IPv6 neighbor discovery on the
   tunnel, drops invalid conntrack-state packets, and no longer accepts every
   new inbound tunnel connection. With the policy active, the user confirmed
   VPN routing and DNS, then disconnected and reconnected the same VPN Gate
   relay. Sentry acquired a new `10.240.222.78/16` lease and restored VPN
   routing and DNS. Release removed the table. The built-in DHCP client uses
   `AF_PACKET`; the successful reconnect is the live check that acquisition
   still works with this rule set. A later timed T1 renewal also passed with
   the table active. Manual T2/rebind and lease-expiry probes have since
   passed, though they do not exercise the installed Sentry event loop.
2. **Defer relay UDP narrowing.** Client-VM captures observed UDP acceleration
   to relay ports `40003` and `40001` across separate sessions, so a single
   observed port cannot be hard-coded. In a rollback-protected test, dropping
   UDP to the selected relay in both directions counted 19 inbound and 1
   outbound packet, then VPN egress failed and the session disconnected while
   the Sentry firewall continued blocking underlay egress. The installed
   Stable 4.44 `AccountDetailSet /HELP` does not expose `DISABLEUDP`. A
   separately built Developer Edition 5.02 `vpncmd` could not connect to the
   Stable client and must not be used to change its account. Keep the existing
   relay-scoped UDP allowance until a compatible, supported acceleration
   control or dynamic peer-port mechanism is available.
3. **Done — verify the effective ruleset in the client VM.** The matching
   table reported Active. A redundant loopback accept rule made status Unknown
   while Release remained available. Explicit Release removed the table, and
   the rollback timer was stopped. Source recovery tests also refuse to
   promote a changed table to Active.
4. **Forwarding and Stop behavior (source and client-VM tests done).**
   The connected policy now drops all forwarded traffic, which can interrupt
   network sharing, containers, and virtual machines that route through the
   client. `test_firewall_forwarding.sh` creates an isolated namespace path
   through the client and pauses for GUI Enable and Release. In the client VM,
   forwarding passed before Enable, was blocked while active, and passed again
   after Release. Disconnect and Stop with an active table retained the block
   until Release. The VM Stop test also confirmed direct numeric-IP egress
   resumes after Release. Source recovery tests now simulate crashes before
   and after nft apply. Sentry startup verifies an existing journal, promotes
   only an exact matching owned table, and leaves missing or changed state for
   explicit recovery. The client-VM Sentry crash/restart test passed. The
   table survived the process kill and systemd restart, and underlay egress
   remained blocked. After restart the SoftEther Client service was already
   stopped, so GUI Disconnect was unavailable. Stop triggered route/DNS
   cleanup, and Release restored direct egress. The test script now allows
   that Stop path. Source recovery treats the exact `ip`-reported missing
   adapter as already free of the journaled address. A post-fix cleanup
   restored the underlay route and normal DNS. SoftEther error 37 for an
   already-disconnected account is an idempotent success. A separate normal
   GUI Disconnect test passed with the firewall active. The tunnel address,
   Sentry routes, and VPN DNS were removed while direct egress remained
   blocked. Release removed the table, and a direct numeric-IP request then
   returned HTTP 301. An unexpected external `AccountDisconnect` also kept
   direct underlay egress blocked while the table was active. However, the
   client's `ip -4 route show proto 200` was empty and the public-IP route
   lookup selected the underlay before Sentry cleanup. The journal remained,
   but the live VPN route guard was absent. Source status now checks the
   journaled routes and reports route status as unknown if they are missing or
   cannot be verified. The client-VM retest showed the updated tunnel-loss
   warning, kept the firewall active, then restored networking after Stop and
   Release.
5. **Done for the current underlay test.** The interface-independent relay
   exception passed the live backup reconnect test, and client-NIC capture
   showed relay traffic on both NAT underlays with no direct probe packets.
   Keep future captures scoped to each scenario, including IPv6 only when the
   lab underlay can actually route it.
6. **Partially done: prepare for product boundaries.** Missing firewall
   inspection executables now produce an explicit fail-closed message, with
   tests for each required command. Keep VM Lab Debug and route/DNS test
   switches out of packaged builds.
7. **Refactor after policy behavior settles.** Split firewall control and
   fixed lab actions from the growing monitor module, with protocol and
   lifecycle tests for each. Packaging and lock-before-connect work follow
   after the connected policy has a tested failure and recovery story.

## Verified follow-ups from the latest independent review

Checked against `931b6a30` on 2026-12-31. The new review's overall assessment
matches the recorded test results. These items are open follow-ups, with their
scope kept separate from the already-completed client-VM rounds.

1. **Done in source; client-VM syntax/live check remains:** TCP and UDP relay
   exceptions now require `meta skuid 0`, in addition to the selected relay
   address and protocol/port. This blocks ordinary-user processes from using
   the bootstrap exception. UID 0 still includes every root-owned process, so
   this is not a per-process identity check. Keep the UDP allowance unless a
   supported acceleration control is demonstrated.
2. **Underlay migration and restoration:** relay rule matching works across
   an already-configured alternate interface, but Sentry's relay route and
   DHCP exceptions are still tied to the selected underlay. The final
   firewall-on reconnect test passed, though an earlier route-restoration
   check failed. During the next focused underlay investigation, capture route
   metrics, NetworkManager state, relay FIB lookup, and route-cache evidence
   before and after primary-link restoration. The observed relay resets are
   recorded as observations. Their cause has not been established.
3. **Done in source and fixtures; live version capture remains:** status,
   recovery, and apply verification now validate JSON table/chain structure,
   drop policies, rule counts, and root-only relay exceptions. The existing
   normalized-text policy fingerprint remains in place to check the complete
   live rules against the generated policy. Added representative JSON schema
   fixtures that vary metadata and handles. Capture actual output from target
   Mint/Debian versions before expanding supported-distribution claims.
4. **Preflight packaging decision:** missing firewall inspection tools
   currently produce an explicit refusal. Before packaging, decide whether
   these tools are required package dependencies or whether a confirmed
   absent manager may be treated as absent. Keep actual inspection errors
   fail-closed.
5. **Wire and service-loop lifecycle coverage:** an installed-Sentry T1
   renewal passed with the VPN, address, routes, DNS, and firewall active.
   Manual 300-second T1/T2/expiry checks passed in the isolated lab. T2 and
   expiry used injected timeouts, not dropped DHCP packets, and have not been
   exercised through the installed Sentry loop with the firewall active. A
   real managed lab profile and bounded server-side packet-loss tests are
   future integration work.
6. **Manager-specific coexistence:** an earlier client-VM inventory found
   UFW active, while the later unrelated-empty-table test passed its
   preflight, indicating UFW was inactive during that run. The empty-table
   check does not validate active foreign chains. Live firewalld and Docker
   behavior remains unobserved. Treat a clean disposable VM with one manager
   enabled as optional broader compatibility evidence, not as a reason to
   repeat existing client-VM rounds. Do not disable pre-existing manager
   policy.
7. **Lab and housekeeping:** the fixed `VM Lab Debug` connection intentionally
   skips managed DHCP, route, DNS, and firewall setup. A custom server profile
   that uses the full managed path would enable later tests against the
   controlled lab server. Script relocation, a test README, and moving the
   cumulative review file are housekeeping proposals and remain deferred.
   Current local branch refs and their unique commits must be inspected before
   any branch cleanup. Do not delete unmerged work based on the review's older
   branch names.

## Consolidated outstanding work from Claude and Qwen reviews

This checklist consolidates `SoftEtherVPN_Claude_comments.md` and
`SoftEtherVPN_Qwen_comments.md` against the current source and recorded test
results. Completed work is identified here so it is not repeated as a new
test round.

### Security and protection behavior

- **Empty-table coexistence — passed in the client VM.** Sentry enabled and
  released its own table while preserving an unrelated empty nftables table.
  The script then removed only its probe table and stopped its rollback timer.
  This does not validate coexistence with active foreign chains.
- **Relay TCP/UDP allowance — focused client-VM check passed once.** Both
  relay output exceptions require `meta skuid 0`. The installed table and
  rendered-policy/`nft --check` probe showed the UID match. With the firewall
  Active, `vpnclient` was UID 0, the VPN HTTPS probe succeeded, and the regular
  user’s direct relay request timed out. In-guest capture showed relay TCP on
  443 and bidirectional UDP acceleration on 40003. One repeat run could check
  repeatability if desired. UID 0 includes every root process and does not
  uniquely identify `vpnclient`.
- **SoftEther management-password boundary (Qwen).** In a snapshotted client
  VM, determine whether local users can currently manage `vpnclient` directly
  and test a separate random management password. Prove Sentry can pass it
  without process arguments, GUI/INI exposure, or logs, and that direct
  unauthorized `vpncmd` access is rejected. Confirm recovery from a protected
  configuration backup before adopting the mechanism. If no safe handoff is
  supported, document that Sentry cannot enforce exclusive local control.
  This is distinct from the Linux administrator password used for installation.
- **Independent egress verification (Claude).** Add a bounded, fail-closed
  check that tests actual tunnel egress before the UI claims routing is
  verified. Specify the endpoint, timeout, DNS behavior, and how IPv6 is
  represented. Current route lookups alone are not proof of public egress.
- **Automated recovery after loss (Claude).** Add one-click/automatic reconnect
  with bounded backoff while the firewall stays active. Keep the existing
  tested manual recovery path and show accurate status if reconnect fails.
- **Lock-before-connect and boot lockdown (Claude).** Design a relay set,
  explicit locked-connecting state, and early-boot behavior before coding.
  Define and test failed startup, restart, suspend/resume, VPN loss, release,
  and administrator recovery. Boot-time lockdown remains unimplemented.

### Remaining live validation

- **Managed DHCP lifecycle (Claude and Qwen).** T1/T2/expiry passed in the
  bounded manual lifecycle probe, but that probe did not exercise installed
  Sentry's event loop with the firewall active. Use a fully managed lab
  profile and bounded DHCP reply-loss injection. Do not use `nft flush ruleset`
  on a system with existing policy. Exercise exact Sentry-owned table removal
  and Repair instead, preserving all unrelated firewall state.
- **Firewall-manager coexistence (Claude and Qwen).** Active UFW and active
  firewalld refusal are validated in the client VM. Firewalld 2.1.1 created
  `inet firewalld`, and Sentry refused Enable while leaving its own table
  absent. This confirms safe refusal, not coexistence. Docker behavior remains
  open. Use a disposable VM, preserve manager policy, and capture rules before
  and after any attempted Sentry action.
- **IPv6 direct-egress policy (Claude and Qwen).** The current VM's public
  IPv6 baseline failed, so it cannot prove the firewall blocks usable IPv6.
  Repeat on an underlay with working numeric-IP IPv6, both with firewall off
  and on, and capture the test destination. Sentry still does not route IPv6
  through the VPN.
- **Underlay migration and route restoration (Claude).** Automatic migration
  is not implemented. Investigate the earlier nondeterministic primary-route
  return and relay resets using route metrics, NetworkManager state, relay FIB
  lookup, and route-cache evidence. Do not merely lengthen the test timeout.
- **Target nftables output (Claude).** JSON structural checks and synthetic
  schema fixtures are implemented. Capture actual `nft --json list table`
  output from supported Mint/Debian targets and add sanitized fixtures before
  making broader compatibility claims.
- **SoftEther compatibility (Claude and Qwen).** Select and test a matched
  `vpnclient`/`vpncmd` pair. Record behavior for VPN Gate, the controlled lab
  server, certificate validation/pinning, and `/DISABLEUDP:yes`. Keep the UDP
  exception unless a supported acceleration control is demonstrated.
- **Capture alignment and lab hygiene (Claude).** VirtualBox capture clocks
  were offset. Add distinctive start/end marker traffic for later capture
  scenarios. Continue using snapshots and clean guest shutdowns because the
  guests showed unrelated boot/filesystem instability.

### Packaging, engineering, and documentation

- **Experimental tarball install prototype added.** `linux-client-gui/bundle/`
  builds a source tarball with an interactive installer and uninstaller for
  Debian/Ubuntu/Mint with systemd. It preflights Python/venv, PolicyKit, and the
  exact SoftEther Client paths, gives missing-prerequisite guidance, and waits
  for installation before rechecking. It installs the GUI and managed Sentry,
  obtains PySide6 from PyPI, and smoke-tests the Qt runtime with diagnostics for
  missing host libraries. SoftEther Client is still separate. It is for
  disposable-VM install testing only. The VM Lab Debug UI remains included, and
  clean install/upgrade/uninstall/recovery validation is pending.
- **First package prototype (Qwen).** Build a small install/uninstall `.deb`
  prototype to exercise file layout, systemd unit setup, group creation,
  selected-user authorization, launch, upgrade, and cleanup. Keep package
  scripts noninteractive and never store the administrator password. Initially
  depend on a specified SoftEther client instead of bundling its binaries
  before the matched client pair is chosen. The release package goal remains
  an `amd64` GUI/Sentry bundle with a bundled Python/PySide runtime and a
  separately decided SoftEther client component.
- **Install authorization flow (Qwen).** Provide an explicit setup helper for
  selecting authorized desktop users rather than relying on interactive
  package scripts. Verify group changes, re-login behavior, upgrade, and
  uninstall in a clean VM. Routine GUI actions must not ask for the Linux
  administrator password.
- **CI and shell checks (Qwen).** Add ShellCheck for launcher and test scripts.
  Review the GUI workflow's path filters so changes that affect Sentry or its
  packaging cannot bypass the relevant test suite.
- **Code structure (Claude and Qwen).** Split firewall and development-lab
  responsibilities out of `monitor.py`. Resume incremental `main.py`
  decomposition into tested components. Keep development-only lab controls
  out of release builds.
- **GUI product gaps (Claude).** Still planned are a connection detail view
  showing relay, connected time, byte counts, tunnel address/gateway, DNS,
  cipher, and UDP state; last-server/favorite/best-server quick connect;
  state-aware tray icons and Connect/Disconnect/Release actions; desktop
  notifications for connection, tunnel loss, and firewall changes; and
  egress/leak checks. Also planned are endpoint reachability, custom server
  profiles with Secret-Service credential storage, certificate-pin management,
  recent-connection history and failed-relay marking, persistent relay trust
  warnings, and a Settings dialog for catalog refresh, route/DNS preferences,
  notifications, tray behavior, and startup behavior. Add redacted diagnostics
  export, first-run prerequisites checks, About/help/version links, and
  translated quick-reference guides after the interface stabilizes. Explain
  firewall options such as local-network exceptions in plain language and
  review the three safety states so unprotected,
  connected/routing-verified, and firewall-blocked are distinct.
- **Accessibility and localization (Claude).** Add accessible names and
  descriptions, shortcuts, keyboard walkthrough coverage, and screen-reader/
  large-text/high-contrast checks. Japanese UI coverage is complete for the
  extracted source strings; French remains partial. Decide how raw SoftEther
  and Sentry diagnostics should be presented to non-English users.
- **Documentation and repository hygiene (Claude and Qwen).** Fix the missing
  item 3 in HANDOFF's numbering. Decide whether to move VM scripts under
  `vm-lab/` with a per-script README, and keep canonical current facts in one
  document to reduce drift. Inspect local and remote branch references before
  deleting any branch or moving the cumulative review files.
- **Release gate (Claude and Qwen).** Validate clean install, upgrade,
  uninstall, recovery, and dependency handling on the candidate Debian,
  Ubuntu, and Mint versions. Complete a security review before making stronger
  protection claims.

## Lifecycle and protection notes

- **Done (verified in client VM):** a lab-only environment switch can turn
  off Sentry-managed IPv4 routes and VPN-link DNS while retaining DHCP/address
  ownership. Its
  default preserves the working routed connection. With
  `SOFTETHER_SENTRY_DISABLE_ROUTE_DNS=1`, the adapter received
  `10.239.220.187/16`, `ip route get 1.1.1.1` used VM NAT,
  no routes marked with protocol 200 were present, and the VPN link had no
  resolver scope. This proves the route/DNS test switch behavior; it is not a
  firewall test. The normal routed mode must be restored before ordinary VPN
  use.
- **Done (source, tests, and client-VM check):** per-user single-instance
  startup uses a local activation socket. A second launch focuses the existing
  window in the client VM. The restricted development environment cannot bind
  the activation socket, so its integration tests are skipped there.
- **Done as a connected-state increment:** managed Sentry can apply and release
  an owned default-drop nftables table after verifying the active VPN path.
  The table allows traffic on the tunnel interface and selected relay UDP
  without a port limit. It drops forwarded traffic. This can interrupt
  network sharing, containers, and routed virtual-machine traffic. The
  forwarding behavior needs client-VM validation. It is not boot lockdown.
- Keep CSV catalog freshness distinct from endpoint reachability and successful session establishment.
- Preserve useful Sentry and SoftEther failure details in the UI without flooding normal mode with debug output.
- Extend parser fixtures across more SoftEther versions and VPN Gate page variants; handle absent or changed markup without silently implying that a port was found.
- Make server selection and saved favorite behavior clear when a server is no longer listed.

## Offline robustness follow-up

- **Done (WP2 stale-monitor cleanup and GUI identity):** on GUI startup, inspect only versioned Sentry sockets in the current user's private runtime directory. Each GUI launch sends a unique marker; Sentry pairs it with the PID received from Unix-socket peer credentials and the process start time. Reuse the current monitor, keep another version with a live or not-yet-used GUI heartbeat, remove an owned socket only when it has no responder and no matching monitor process, and send `SIGTERM` only to a same-UID process whose exact monitor script and socket arguments match an obsolete monitor reporting a lost heartbeat and exited GUI. Leave uncertain, differently owned, or unverified processes and paths untouched. Other users' runtime directories and applications are never scanned. The GUI does not stop Sentry on normal shutdown.
- **Done (WP9 settings extraction):** moved the typed QSettings/INI adapter into `linux-client-gui/settings_store.py`. The per-user file path, keys, defaults, and saved values remain the same; persistence behavior is covered by focused tests.
- **Done (WP9 favorites extraction):** moved favorite loading, toggling, server snapshot updates, and resolution into `linux-client-gui/favorites.py`. A refreshed catalog updates details for listed favorites but never deletes a saved favorite just because it is absent from that refresh. The detail panel identifies it as **Not in latest list**.
- **Done (favorite status and label fields):** Favorites shows catalog presence with a green check or gray circle, and the currently connected server with a separate blue connected marker. Each row includes the server IP and an editable per-favorite location label before the server metrics. Labels and notes persist through refreshes and missing catalog entries.
- **Done (favorite notes):** saved favorites have an editable multiline personal note in the details panel. Notes persist through catalog refreshes and remain attached to favorites missing from the latest list.
- **Done (WP9 controller result flow):** SentryController classifies VPN Gate action outcomes and completes or clears the connection state before emitting a typed result. The main window remains responsible for showing logs, prompts, and status text. Splitting the Sentry monitor module remains later work.
- **Deferred structure guard:** `main.py` is about 990 lines. Pause unrelated GUI features until address handling is integrated into installed Sentry; for any later main-window refactor, use a review target below 700 lines and extract behavior in tested slices.

## Managed Sentry service wiring

- **Done (component):** `sentry/network_session.py` composes one DHCP client, address journal, and lease lifecycle behind start, poll, stop, and startup-recovery methods. `sentry/network_state.py` provides read-only adapter MAC and IPv4 subnet/route inspection.
- **Done (Sentry path):** `MonitorState` and `SentryServer` accept an injected owner. Sentry starts DHCP after SoftEther confirms a session, stops and cleans up DHCP before disconnect, exposes lease status separately, and polls renewal/expiry on a worker thread. Protocol/socket v17 carries DHCP status and forces the corrected Linux adapter resolver into a fresh monitor process.
- **Done (source and tests):** reject noncontiguous IPv4 subnet masks, retry journaled local-address cleanup after DHCP lifecycle errors, reconcile active DHCP state when SoftEther reports the managed profile disconnected or the client stopped, and bound unrelated Ethernet-frame processing in the DHCP receive path. Invalid offers are ignored without DHCPDECLINE, the parser does not substitute `ciaddr` for an empty `yiaddr`, replies are checked against their DHCP server identifier and source port, DISCOVER is retried within a bounded wait, and lease timers begin from ACK receipt. Unknown status does not remove the address. Live tunnel-drop behavior still needs validation.
- **Initial source wiring done:** `sentry/system_service.py` instantiates the DHCP session owner with a root-owned journal, creates a dedicated-group system socket, and authorizes peers from kernel-provided Unix-socket credentials. The GUI selects that socket if the unit is installed and does not fall back to launching a per-user monitor.
- **Unit template added:** `systemd/softether-sentry.service` describes the root-owned service, SoftEther tool search path, required `AF_NETLINK`/`AF_PACKET` socket families, and restricted capability/filesystem profile. Its install path and group creation are package assumptions.
- **Still needed:** package the unit and `softether-sentry` group setup; validate timed renewal, abrupt-exit recovery, and tunnel-loss cleanup. One manually installed systemd run applied managed IPv4 routes and DNS. The user confirmed route lookups selected `vpn_vpngate` for public IPv4 and `eno1` for the VPN relay, DNS used the VPN link, and public IPv4 egress changed to `219.100.37.239` while Radiko playback worked. Explicit Disconnect restored route lookups to `eno1`, removed routes marked with protocol 200, cleared active DNS scopes, and removed the VPN adapter's IPv4 address while leaving the SoftEther Client service running. Established Brave sockets used the LAN address, but their exact relation to the stream is unconfirmed. Direct networking is expected after disconnect when the connected-state firewall is inactive or has been released. The per-user preview still supplies no DHCP owner and leaves adapter, routes, and DNS untouched.
- Live immediate renewal is confirmed on two relays. Timed T1/T2 behavior, rebind, unclean Sentry exit/address-expiry behavior, and installed-service sandbox/capability checks still need hands-on validation.
- Before packaging the managed route/DNS stage, test its install, rollback, reconnect, and cleanup behavior in a VM or network namespace. The stage affects whole-computer IPv4 routing and DNS while connected. IPv6 remains outside it, and ordinary direct networking resumes after explicit disconnect.

## Address-stage acceptance details

- **Address and IPv4 route/DNS work is manually exercised on the user's host.** Address-only work was tested on two relays, then managed Sentry was tested with relay `219.100.37.104`. Remaining checks are:
  1. **Done on the tested Linux host:** confirm `VPNGate` maps to the up `vpn_vpngate` TAP link using Cedar's Linux naming rule. Linux `NicGetSetting` is unsupported. Other adapter names still require deriving and checking the corresponding TAP name.
  2. Use the Windows Client Manager in `src/Cedar/CM.c` and its `src/vpncmgr/` launcher as a comparison for account, server, and virtual-adapter selection. On a connected Windows client, compare those settings with the adapter's `ipconfig /all` output, DHCP state, and routes (or a packet trace) to learn whether Windows networking performs address acquisition automatically. Do not assume the Windows GUI itself sends a DHCP command.
  3. Follow SoftEther's [Linux client guidance](https://www.softether.org/%40api/deki/pages/252/pdf#page=2): the Linux client does not automatically rewrite routes, and its TAP device needs a properly configured DHCP client daemon. Confirm the remote hub actually offers DHCP; a client-side daemon cannot obtain a lease from a hub with no DHCP server.
  4. DHCP was confirmed on the tested relay: `10.211.254.254` ACKed `10.211.1.152/16` and supplied gateway/DNS options. Treat the remembered `10.10.10.10` address as a hypothesis; do not configure a fixed address manually.
- **Backend selected:** use the built-in DHCPv4 client in managed Sentry, not NetworkManager or an external hook. The manually installed service acquired/applied a lease and configured IPv4 routing and DNS on one host. Broader sandbox compatibility and lease lifecycle checks remain.
- **Still requires hands-on validation:** timed T1/T2 lifecycle behavior, rebind, and unclean Sentry exit/address-expiry behavior. Immediate renewal ACKs were confirmed on two relays. No extra dhclient processes should be launched for these tests.
- **Integration acceptance:** correlate the SoftEther adapter without assuming its Linux interface name; expose address/lease, route, and DNS status separately from SoftEther session state; distinguish DHCP/network setup failure from VPN session failure; remove only journaled state on explicit disconnect. Live IPv4 route, DNS, public egress, and explicit address/route/DNS cleanup checks succeeded. Reconnect, tunnel-loss recovery, and behavior across supported Linux distributions remain to be validated.
- Linux may add a connected subnet route while the address is applied. Managed Sentry now pins the VPN relay through the physical interface, adds two IPv4 `/1` routes via the VPN gateway, and sets the validated lease DNS through systemd-resolved.
- Keep IPv6 behavior visible and explicit. A successful IPv4 route and egress check does not cover IPv6 or provide kill-switch protection.
- Document and test route/DNS behavior on supported Linux distributions before any protection claim or package release.

## Then: implement managed Sentry and lockdown

- Replace the prototype per-user process with a systemd-managed Sentry service and a narrow authenticated local API.
- Use a dedicated authorization policy (D-Bus/Polkit or an equivalent reviewed design) so setup grants scoped service control without storing passwords or running the GUI as root.
- Design Sentry-owned firewall rules that coexist with UFW, firewalld, and existing nftables policies; never flush or disable user rules.
- Add the opt-in, whole-computer **Lock internet until VPN** mode, off by default. When enabled, load the firewall policy before interface setup, block ordinary traffic for every user and system service, and retain the block until VPN route/egress verification succeeds or the user explicitly releases it.
- While startup-locked, allow only essential physical-link setup, the deliberate VPN Gate catalog DNS/HTTPS fetch, and the selected relay's connection traffic. Document that the catalog site sees the user's public IP during direct refresh and the selected relay sees the source IP. Websites should see the relay egress address after verified tunnel routing. Multi-hop is separate future work.
- Provide a documented administrator recovery path and test boot, Sentry/GUI/client crashes, suspend/resume, failed VPN connection, and policy reload before describing the mode as a kill switch.
- Apply lockdown before establishing a protected connection and fail closed on tunnel loss or uncertain health.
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

- **Two UI modes, one application:** keep the current development focus on a
  streamlined **Standard** mode for the common anonymous VPN Gate flow. Plan a
  top menu bar entry for switching to **Advanced** mode, with Language and
  application/settings controls easy to find from the menu bar. Advanced mode
  can expose additional connection profiles and supported parameters for
  users with different needs. Both modes must share the same connection state,
  Sentry authorization, certificate checks, and firewall safety behavior.
  Avoid maintaining separate application builds or bypassing backend
  validation in Advanced mode.
- **Done for current controls: Contextual tooltips.** Buttons, safety-card
  headings, and important controls have concise translated hover descriptions.
  Continue adding equivalent accessible descriptions for any new controls so
  keyboard and screen-reader users receive the same guidance.
- Add a guided connection prompt when the user selects **Connect** while Sentry is stopped or unavailable. Explain that Sentry is needed, offer **Continue** to start it and resume the queued connection after a healthy status check, and allow **Cancel**. If startup fails or authorization is declined, keep the connection idle and explain the failure. Distinguish a stopped service from an unavailable or unhealthy Sentry so the prompt does not promise that starting it will solve every problem.
- When the user closes the GUI while the Sentry firewall is known to be active, explain that the firewall will remain active after the GUI closes. Offer **Close and leave firewall active**, **Release Sentry firewall and close**, and **Cancel**. For Release, wait for Sentry's successful response and verify the table is inactive before closing. If Sentry is unavailable or status is unknown, do not imply Release succeeded; explain that the firewall may remain active and offer to close while leaving it in place or cancel.
- When Sentry confirms that the VPN session was lost while its connected-state firewall remains active, show one clear warning that ordinary traffic is still blocked and this may explain lost network access. Offer **Reconnect** to the selected VPN profile or **Release Sentry firewall** to return to the system's ordinary routes and existing firewall policy. Keep the firewall active if the user dismisses the warning. Avoid repeated pop-ups for the same loss event. If Sentry status is unknown or unavailable, state that protection cannot be confirmed and do not claim that reconnect or release completed until Sentry verifies the result.
- Create concise GUI user guides or quick-reference sheets in supported languages. Keep those documents separate from the Qt interface catalogs, and add each language as a reviewed guide rather than treating UI translation as documentation translation.
- Add custom server profiles, custom ports/hubs/usernames, and password authentication.
- Store passwords through the Linux desktop Secret Service (such as GNOME Keyring or KWallet), never the ordinary INI file.
- Add a connection detail view for fields supported by the selected SoftEther client pair, such as connected relay, session duration, traffic counters, tunnel address/gateway, DNS, and negotiated transport details. Keep route selection, DNS state, and actual public egress as separate claims.
- Improve tray and recovery feedback with state-aware text/icons and desktop notifications. Add practical Connect/Disconnect or Release actions only with the same Sentry state checks as the main window.
- Add onboarding and prerequisite checks, a settings dialog for supported preferences, and a redacted diagnostics export. Review accessible names, keyboard navigation, scalable text, and high-contrast behavior. Gate VM Lab Debug and other developer controls out of release builds.
- Consider Windows and macOS only after the Linux design and service boundary are stable; each platform needs its own Sentry, firewall integration, and installer.

## Future exploration: SoftEther VPN Server management UI

This is a separate future workstream from the Linux VPN Client GUI. The
exploratory architecture, user flow, security boundaries, and open questions
are recorded in the [server web UI design README](../linux-server-gui/README.md).
A two-VM lab is now running and has validated basic SoftEther server setup, a
client connection, SecureNAT, and VM service persistence. The lab has not yet
established routine administration workflows or a product UI scope. Review any
existing server-management UI and observe normal operation before choosing
features.

The initial lab uses two Linux Mint 22.3 VMs: one running SoftEther VPN Server
as the remote host, and one running the client GUI, managed Sentry, and
SoftEther VPN Client. Their test link uses an isolated VirtualBox internal
network, with NAT adapters for updates and catalog access. Both VMs have
persistent internal addresses, and the server unit and client account survived
a reboot. Keep snapshots before further experiments. Later, more server VMs
can help explore switching between hosts. This lab does not establish
compatibility with every public server or deployment.

The proposed first model is a browser UI bound to localhost on the
administrator's workstation, backed by a small local companion that uses
OpenSSH and `ssh-agent` to connect to a selected server through an SSH tunnel.
This supports several saved server profiles with one active server at a time,
without sending private keys through the browser or exposing a management
page publicly. The UI must clear stale data and prominently identify the
verified active endpoint.

Show the host address or connection-profile endpoint beside an editable
administrator label, such as a city, site, or server role. The label is a
convenience and must not stand in for verifying which remote host answered.
Potential first workflows to investigate include server health/logs, listing
connected users, and deliberately terminating a selected session. Choose the
actual first scope after the lab walkthrough.

Security requirements for any later implementation include SSH host-key
verification, separate SSH and SoftEther management authorization, a
least-privileged management identity, narrow authorized operations, clear
per-host action confirmation, and an audit trail. Keep the client and server
management interfaces and credentials as separate concerns.

## Release gates

Do not call the application protected until Sentry can independently verify the tunnel, routes, DNS, and actual egress and can enforce the firewall policy across GUI/service failures. Keep the current prototype wording explicit that it does not provide a kill switch.
