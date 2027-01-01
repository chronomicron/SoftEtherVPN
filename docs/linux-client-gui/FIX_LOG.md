# Linux Client GUI Fix Log

## 2026-12-30 — Fix translated messages and add restart choice

- Corrected app-authored messages that were formatted before Qt translation,
  localized inserted status and action labels, and kept state comparisons on
  stable untranslated values.
- Added an AST regression check and a Japanese runtime-catalog test for a
  GUI-generated status message.
- Language changes now offer **Restart now** and **Cancel**. Restart now
  closes and relaunches the GUI after releasing its single-instance lock. It
  does not stop SoftEther Client or Sentry. The selection remains saved if the
  user chooses Cancel.
- Updated translation and user documentation. Validation passed with 391
  pytest tests, 2 skips, 4 subtests, Ruff, mypy, and rebuilt French and
  Japanese catalogs. Japanese has no unfinished catalog entries. French
  remains a partial translation with English fallback.

## 2026-12-30 — Make the single-instance activation test deterministic

- Replaced the one-shot Qt event processing assertion with a bounded
  `QSignalSpy` wait for the activation message. This allows the local socket
  delivery to complete before checking the signal count.
- Validation is included in the GUI test suite; restricted environments may
  still skip local-socket tests when socket binding is unavailable.

## 2026-12-30 — Explain missing firewall preflight tools

- If a required inspection command such as `nft`, `ufw`, `systemctl`, or an
  iptables save tool is missing, preflight now names the unavailable tool and
  clearly says firewall activation was refused. It still fails closed.
- Added coverage for each required inspection command when absent.

## 2026-12-29 — Add Qt Linguist catalogs and persistent language selection

- Added editable French and Japanese `.ts` catalogs and a build script that
  extracts marked Qt strings and produces runtime `.qm` files. The Japanese
  catalog has translations for every extracted source string; French has a
  partial translation pass and unfinished entries fall back to English.
- Added a visible Language menu for system language, English, French, and
  Japanese. The selection persists in the user's existing `settings.ini` under
  `[ui] language` and is applied on the next GUI launch.
- Marked app-owned widget/dialog text and GUI-authored activity messages for
  translation. Server names, operator-provided values, raw SoftEther output,
  and inserted diagnostic details are intentionally left in their original
  language.
- `run_gui.sh` compiles catalogs before launch. Translator and contributor
  instructions are in `linux-client-gui/translations/README.md`. A future
  roadmap item covers translated quick-reference guides.
- Validation passed: 389 pytest tests, 2 skips, 4 subtests, Ruff, mypy, Qt
  catalog validation, and an offscreen Japanese widget/formatter smoke test.

## 2026-12-27 — Add isolated nftables lifecycle prototype

- Added a source-only table manager that runs the conservative preflight,
  checks generated rules with `nft --check`, records an `applying` journal
  before loading, verifies a per-application unique table ownership marker,
  and requires an explicit release call. Recovery only inspects and reconciles
  the journal state. It never flushes rules or removes a table with a
  different marker.
- Added fake-runner coverage for successful application, preflight and syntax
  refusal, apply failure cleanup, journal recovery, foreign-table refusal,
  and explicit release. The manager is not wired into Sentry or the GUI and
  has not been run against live nftables. No watchdog, boot-time enforcement,
  automatic rollback, tunnel-loss handling, or firewall-manager coexistence
  behavior is established.
- The manager's fake-runner tests pass. Full-suite verification is recorded
  with the following read-only-check entry.

## 2026-12-27 — Combine read-only firewall preflight and syntax check

- Added `sentry.manual_firewall_check` so the next client-VM check can run the
  known firewall coexistence preflight and validate the generated connected
  policy with `nft --check` in one command. It never loads or removes rules.
- Fake-runner tests cover success, preflight refusal, policy validation, and
  nft syntax failure. This is a VM-ready read-only check, not a live firewall
  test.
- Full verification: 340 tests pass, 2 socket integration tests are skipped
  by sandbox restrictions, and 4 subtests pass. Ruff and configured mypy pass
  across 28 source files. `git diff --check` passes.
- Added an interactive shell wrapper for three progressive client-VM stages.
  It runs the connected-state read-only check, pauses for GUI disconnect and
  captures adapter/route/DNS/service-journal state, then asks for reconnection
  before an explicit connected-policy test. Stage three checks a tunnel egress
  baseline and a direct underlay-bound baseline, arms a three-minute systemd
  rollback, applies the test table, checks both paths, and removes the table.
  The direct baseline contacts `api.ipify.org`. `bash -n` passed before the
  VM run; ShellCheck is not installed in this environment.
- The user ran all three stages in the Linux Mint client VM. While connected,
  the initial tunnel address was `10.240.203.103/16`; public routing used
  `vpn_vpngate`, the relay used underlay `enp0s8`, and VPN-link DNS was active.
  Both known-firewall preflight and `nft --check` passed. After GUI disconnect,
  the tunnel IPv4 address and protocol-200 routes were absent, the public route
  used `enp0s8`, and VPN-link DNS had no active scope. Sentry's systemd journal
  had no entries for this run, so GUI cleanup wording was not captured there.
  After reconnecting, tunnel egress returned `219.100.37.240`. The explicitly
  underlay-bound baseline reached `api.ipify.org` and returned `66.220.205.5`.
  With the temporary table loaded, tunnel egress still returned
  `219.100.37.240` and the underlay-bound request timed out. The script then
  confirmed the test table was absent and attempted to stop/reset the rollback
  timer. This validates the connected-state policy on this VM's previously
  empty nftables/UFW/firewalld/iptables baseline. It does not validate boot
  lockdown, persistence, disconnect automation, IPv6 blocking, or coexistence
  with another firewall. No firewall table remains active from this test.
- The user then supplied the GUI activity log. At 22:07:42 Sentry reported
  DHCP lease release, removal of the journaled adapter address, and restoration
  of VPN DNS and Sentry-owned routes. This confirms the source update that
  preserves address-cleanup detail in the disconnect status. The log also
  shows that changing servers while a connection or route guard is active is
  refused until the user explicitly disconnects.
- The user then ran the updated fourth stage while the temporary firewall
  remained loaded. GUI disconnect reported lease release, adapter-address
  removal, and VPN DNS/route restoration. The follow-up snapshot confirmed no
  tunnel IPv4 address, no protocol-200 routes, DNS scope `none`, and the
  default route via `enp0s8`. A public HTTPS request failed during name
  resolution while the table remained active. After the table was removed,
  egress resumed through the underlay and returned `66.220.205.5`. The script
  confirmed the test table was absent and attempted to stop/reset its rollback
  timer. This validates disconnect cleanup and blocked fallback during one
  temporary VM test. The direct numeric-IP case after disconnect, automatic
  timer expiry, IPv6 behavior, service crash/reboot, and coexistence with
  another firewall remain untested. No firewall table remains active.
- Added `test_firewall_rollback.sh` for the next recovery check. It validates
  connected route/interface inputs, reruns firewall preflight and nft syntax
  checks, arms a five-minute systemd rollback, applies the temporary policy,
  and waits up to 6.5 minutes without manually deleting the table. It reports
  whether the table disappeared and tunnel egress recovered. The user ran it
  in the client VM. The timer service journal recorded a successful start and
  deactivation at five minutes, the table disappeared without manual deletion,
  the route still used `vpn_vpngate`, and public egress remained
  `219.100.37.240`. This verifies the temporary test rollback timer on this VM.

## 2026-12-27 — Add a lab switch for managed IPv4 route and DNS setup

- Added `SOFTETHER_SENTRY_DISABLE_ROUTE_DNS=1` for controlled service tests.
  It disables only managed IPv4 routes and VPN-link DNS while keeping the DHCP
  lease and address lifecycle active. The default continues to configure
  routes and DNS, so existing host and VM behavior is unchanged unless the
  root-owned systemd unit is explicitly given the variable.
- Added coverage for default behavior, accepted true values, and rejection of
  ambiguous values. The focused system-service tests pass (11 tests plus 4
  subtests), Ruff passes, and mypy passes for the changed service module.
- Added a host-side helper for a read-only `SoftEtherGUI` source share to the
  client VM. The user confirmed the mount works after adding the guest login
  to `vboxsf`. The user then installed the updated service module and verified
  the switch through a systemd drop-in. It is groundwork for isolated firewall
  testing, not a firewall or lockdown implementation.

## 2026-12-27 — Add a project virtual-environment launcher

- Added executable `linux-client-gui/run_gui.sh` to start the GUI using the
  project's `.venv` interpreter without activating the environment by hand.
  It reports a clear setup message when the environment is missing and passes
  through command-line arguments. Shell syntax and diff checks pass.

## 2026-12-27 — Verify route/DNS test switch and add single-instance activation

- The user confirmed the managed Sentry route/DNS disable override in the
  client VM. VPN DHCP applied `10.239.220.187/16`, `ip route get 1.1.1.1` used
  the VM NAT adapter, no protocol-200 routes were present, and
  `resolvectl status vpn_vpngate` showed no active DNS scope. This is the
  expected test mode and leaves ordinary traffic unprotected.
- Added a per-user GUI lock and local activation socket. A second launch asks
  the existing window to restore and come forward rather than creating another
  tray icon. In this restricted environment, the OS denies local socket
  binding, so the two integration tests are skipped here and still need a VM
  launch check.
- Full verification: 307 tests passed, 2 socket integration tests skipped,
  plus 4 subtests. Ruff and configured mypy passed across 22 source files.
  Shell syntax and `git diff --check` passed.

## 2026-12-27 — Start connected-state nftables policy development

- Added a pure policy builder and a render-only development command for a
  connected-state VM test. The generated table has default-drop input/output
  chains and allows loopback, the selected VPN interface, the pinned relay IP,
  and underlay DHCP. It never runs `nft` and never changes firewall state.
- The builder deliberately does not allow VPN Gate catalog fetching and is
  not a boot-lockdown policy. Existing firewall-manager coexistence, table
  ownership/application/rollback, a dead-man recovery path, egress capture,
  and stop/crash handling remain future work before any apply path.
- The first client-VM `nft --check` found that a bare `udp` protocol match was
  invalid in the generated relay rule. Changed it to `meta l4proto udp` and
  added a regression assertion. The corrected generated file passed
  `nft --check` in the client VM.
- Before applying the policy, the user verified there were no existing
  nftables tables and UFW was inactive. The route/DNS-off test override was
  removed, Sentry restarted, and a fresh VPN connection put ordinary IPv4
  traffic and DNS back on the tunnel while the relay stayed on the underlay.
- In the client VM only, the user armed a five-minute systemd rollback timer
  and manually loaded the rendered table. A normal public-IP request succeeded
  through the VPN with egress `219.100.37.240`; a request bound to underlay
  `enp0s8` timed out, as expected. The user deleted the table and stopped the
  timer. This validates the connected-state rules on this VM with no existing
  nftables tables and UFW inactive. It does not test coexistence with another
  active firewall, disconnect/crash/restart handling, boot lockdown, or the
  direct catalog-fetch exception. The application still only renders rules.
- A second timed test loaded the same policy while connected, then the user
  disconnected. The default route returned to the VM NAT adapter, VPN DNS
  cleared, and a public-IP request timed out while the table remained active.
  The first post-disconnect snapshot still showed the tunnel IPv4 address even
  though Sentry had reported DHCP idle. After the five-minute firewall timer
  expired, the table was gone and a later snapshot showed no tunnel IPv4
  address. `/var/lib/softether-sentry` was empty, confirming no DHCP, route, or
  DNS journal remained. The exact address-cleanup timing is unresolved and
  needs a focused follow-up; do not count this as confirmed immediate address
  cleanup.
- Eight focused policy/CLI tests pass. Full verification: 315 tests passed,
  2 GUI single-instance socket tests skipped by sandbox restrictions, and 4
  subtests; Ruff and configured mypy pass across 24 files. The host sandbox
  denied nftables netlink access, so live rule tests remain VM-only.

## 2026-12-27 — Add read-only firewall coexistence preflight

- Added a development preflight that reads nftables tables, UFW status,
  firewalld unit state, and IPv4/IPv6 iptables-save output. It refuses existing
  tables/rules, active or unrecognized manager state, restrictive policies,
  and command or parse failures. It never changes firewall state.
- Added fake-runner tests for the empty baseline and each refusal case. This is
  a conservative check of known integrations, not a proof that every host
  firewall or packet-filtering mechanism has been detected. A read-only CLI
  runs the preflight in the client VM. It is not wired into Sentry or any
  apply path. In the client VM, the CLI passed with nftables empty, UFW
  inactive, firewalld inactive, and no IPv4/IPv6 iptables rules.

## 2026-12-27 — Preserve DHCP address cleanup detail on disconnect

- The VM's disconnect log reported route/DNS restoration but omitted the
  successful local address removal. The network-session result now preserves
  its DHCP/address cleanup detail when it appends route and DNS restoration.
  This makes the GUI and process log state which cleanup was reported by
  Sentry. It does not replace the pending focused VM check of immediate address
  removal timing.
- The network-session, monitor-connect, and system-service tests pass (62
  tests and 4 subtests), as do Ruff and mypy for the changed module.

## 2026-12-27 — Validate the two-VM SoftEther lab and managed Sentry lifecycle

- Built a controlled VirtualBox lab with Linux Mint 22.3 client and server VMs
  on an isolated internal network, plus NAT adapters for updates and catalog
  access. The server runs SoftEther VPN Server 4.44 build 9807 with a `LAB`
  hub, `labuser`, and SecureNAT. The client runs SoftEther VPN Client with a
  `lab-test` account and `lab0` adapter. These are lab-only configurations.
- Verified client-to-server TCP/443 and ICMP reachability over the internal
  link. The client received a SecureNAT DHCP offer/ACK for `192.168.30.10`
  from `192.168.30.1`. With the lease address and default route applied
  manually, the client pinged the gateway and `1.1.1.1`, resolved
  `example.com` on `vpn_lab0`, and received HTTP/2 200 from `example.com`.
  The test then released DHCP, removed the address and route, reverted
  systemd-resolved link settings, and confirmed the NAT default route returned.
  No GUI or installed Sentry network settings were used for this manual
  SecureNAT route/DNS check.
- Configured the client and server internal NICs persistently with
  NetworkManager at `192.168.77.2/24` and `192.168.77.1/24`. Added a
  VM-only systemd unit for the server. After reboot, the server unit remained
  enabled and active, port 443 was listening, its address persisted, and the
  LAB hub's SecureNAT session was present. After client reboot, its internal
  address persisted and the `lab-test` SoftEther account connected again.
- Installed the managed Sentry service manually in the client VM. Following
  client reboot and a fresh GUI start, the `softether-sentry` group membership,
  service, and GUI heartbeat were working. The GUI connected to VPN Gate relay
  `219.100.37.118`, obtained `10.240.17.254/16`, and configured IPv4 routes
  and VPN-link DNS. A catalog refresh initially timed out, then succeeded on
  retry with 97 servers and 79 TCP-port enrichments. Follow-up route checks
  sent public IPv4 traffic through the VPN gateway and kept the relay endpoint
  on the NAT underlay. In a later connected session on relay `219.100.37.92`,
  the user confirmed public egress `219.100.37.238`.
- Clicking **Stop** in the GUI stopped the SoftEther Client and removed the
  VPN adapter and Sentry-owned route state. Subsequent route lookups used the
  NAT adapter. This confirms cleanup on service stop in the VM. Ordinary
  connectivity can resume outside the VPN because firewall lockdown and a
  kill switch are not implemented. IPv6 routing and firewall behavior were
  not tested by this lab.

## 2026-12-25 — Restart DHCP discovery once after NAK

- A live connection received a DHCP NAK after selecting an offered address.
  Sentry safely removed the local address, did not install routes or VPN DNS,
  and the GUI returned to Idle. Inspection showed that the DHCP client stopped
  after the first NAK instead of restarting configuration.
- The DHCP acquisition path now retries one fresh DISCOVER/REQUEST exchange
  after a NAK using a new transaction ID. A second NAK still fails closed.
- Added fake-socket regression coverage for successful retry and bounded
  repeated NAK. Full verification: 304 tests passed, Ruff passed, configured
  mypy passed on 21 source files. The updated module was installed and the
  managed service restarted. A subsequent live session had address
  `10.239.124.91/16`, routed `1.1.1.1` through `vpn_vpngate`, routed relay
  `219.100.37.104` through `eno1`, and applied VPN-link DNS. The latest
  connection succeeded, although its logs do not establish whether that
  attempt exercised the NAK retry branch. A user-run
  `resolvectl query example.com` returned results on `vpn_vpngate`; the
  resolver identified the response as unauthenticated and not encrypted at
  the DNS transport layer. On the connected host, `ip -6 route` showed only
  link-local routes, and a lookup for a public IPv6 address returned
  `Network is unreachable`. This confirms no usable IPv6 route on that host
  at the time of the test. It does not verify IPv6 tunneling or blocking on
  networks that provide global IPv6 connectivity.

## 2026-12-25 — Add a guided Linux GUI preview setup

- Added `linux-client-gui/install_preview.sh` for transferring and running the
  GUI source preview on another Mint/Debian desktop. It asks before installing
  `python3-venv`, creates a local `.venv`, installs the GUI requirements, and
  launches the preview. It does not install SoftEther Client or managed Sentry,
  and it does not alter system networking.
- Updated the GUI README and Agent Guide. `bash -n` and `git diff --check`
  pass. The refreshed source archive checksum verifies successfully.

## 2026-12-24 — Add route-path checks and recovery/tray status details

- Sentry now checks the kernel's relay route lookup against the physical
  interface and the lookup for a public IPv4 target against the VPN interface
  after installing the three journaled routes. A mismatch rolls back only
  Sentry-owned routes. Existing route conflicts now explain that Sentry left
  the route unchanged and will not remove it automatically.
- DNS journal recovery first checks whether the recorded VPN interface still
  exists. If the link is confirmed absent, the per-link resolver state is
  already gone and the stale DNS journal is cleared. If link inspection itself
  fails, the journal stays in place and recovery reports the uncertainty.
- The tray menu now summarizes the latest VPN, IPv4 route, and DNS states
  separately and explicitly reports that firewall status is not managed. It
  does not call the connection protected.
- Docs now distinguish the user's successful one-host route, VPN-link DNS,
  public IPv4 egress, and Radiko checks from the still-outstanding failure
  injection, Sentry-side DNS query-path, independent egress, IPv6, and firewall
  tests.
- Verification: 303 GUI tests pass, Ruff passes, configured project-wide mypy
  passes across 21 source files, changed modules compile, and `git diff --check`
  passes. The route verification changes have fake-runner coverage only and
  have not been installed or live-tested.

## 2026-12-25 — Live-check managed Sentry route verification

- The user updated the installed service with the latest `dns_manager.py` and
  `route_manager.py`, restarted `softether-sentry.service`, and confirmed it
  was active. A connection to `219.100.37.104` established with anonymous
  authentication and a pinned certificate. Sentry reported DHCP active with
  `10.239.43.46/16`, IPv4 routes active, and VPN-link DNS active.
- The user's `ip -4 route get 1.1.1.1` output selected gateway
  `10.239.254.254`, device `vpn_vpngate`, source `10.239.43.46`. This confirms
  public IPv4 route selection for that session. Sentry's newly installed
  route manager also completed its relay-underlay and public-route lookups
  before reporting the network setup active. The user's follow-up
  `ip -4 route get 219.100.37.104` selected `192.168.1.1` on `eno1`, confirming
  the relay stays reachable through the physical underlay. `resolvectl status
  vpn_vpngate` showed VPN-link DNS servers `10.239.254.254` and `8.8.8.8`, with
  routing domain `~.`. On explicit Disconnect, Sentry reported DHCP idle and
  restored VPN DNS and its owned routes. Follow-up lookups for both `1.1.1.1`
  and the relay used `eno1`, `ip route show proto 200` was empty, and
  `resolvectl status vpn_vpngate` showed no active scopes or default-route
  setting. A final `ip -4 -brief address show dev vpn_vpngate` returned no
  IPv4 address. The SoftEther Client service remained running as expected.
- This is not IPv6 routing or firewall protection. No failure-injection test
  was run on the daily-use host.

## 2026-12-24 — Add a custom RJ45-plug app icon

- Added `linux-client-gui/assets/softether-gui-icon.png`, a generated square
  photorealistic RJ45 plug illustration based on the user's reference image.
  Replaced the first neon-outline concept after review with a lighter treatment,
  then removed the background entirely at the user's request. The current PNG
  uses transparent alpha and has no glowing border.
- Set the icon on the Qt application and main window. Desktop launcher and tray
  icon integration was added in the system-tray entry below.
- Added an image-load test. The user approved the transparent RJ45 icon for the
  application.

## 2026-12-24 — Minimize the GUI to the system tray

- Added a tray icon using the RJ45 application icon. Minimizing hides the window
  when a system tray is available. Double-clicking the tray icon or choosing
  **Show SoftEther VPN** restores the window. The tray menu's **Quit** action
  closes the GUI through its regular save and cleanup path. Sentry remains an
  independently managed service.
- If the desktop has no system tray, minimizing keeps the normal window behavior.
- Verification at that revision: all 294 GUI tests passed, Ruff passed,
  `main.py` syntax compilation and `git diff --check` passed. Configured
  project-wide mypy passes across 21 source files. A direct `.venv/bin/mypy
  main.py` invocation reports additional diagnostics outside that configured
  source set.

## 2026-12-24 — Mark the active favorite and add location labels

- Favorites rows now combine a separate blue **CONNECTED** marker with their
  green catalog-present or gray not-listed marker. Sentry status reports the
  connected VPN server IPv4 address, so the row can be identified after GUI
  startup as well as immediately after a successful connect.
- Added the server IP and an editable **Your label** column beside the server
  name in the Favorites tree. The per-favorite label is editable in the details
  panel, auto-saves, and survives catalog refreshes and omitted entries. The
  existing freeform note remains separate. When the short label is blank, the
  row displays the first nonempty note line, matching the location notes users
  already entered before the label field existed.
- A live host check confirmed the IPv4 route uses `vpn_vpngate`, DNS is routed
  through that link, and public egress was `219.100.37.239`; the user confirmed
  Radiko playback. After disconnect and client stop, a later snapshot showed
  `vpn_vpngate` absent and the normal route through `eno1`. Brave had established
  sockets using LAN address `192.168.1.116`, including peers `203.211.199.183`
  and `203.211.199.122`. Their relation to the radio stream is not confirmed.
  Direct networking is available after disconnect because there is no firewall
  or kill switch.
- Verification: focused widget, state, parser, monitor, and favorites tests
  pass; all 292 tests pass, Ruff passes, mypy passes across 21 source files,
  and `git diff --check` passes. No live GUI visual test of the new favorite
  columns has been done yet.

## 2026-12-24 — Add managed IPv4 route and DNS stage

- Added `route_manager.py`, which captures the physical route to the selected
  VPN relay, journals a physical relay `/32` plus two VPN `/1` routes, adds
  them without replacing the existing default route, and removes only entries
  that still match Sentry's protocol marker and journal.
- Added `dns_manager.py` for per-link DNS servers, `~.` routing, and default
  route preference through systemd-resolved. It journals the previous link
  settings and restores them on explicit Disconnect. `network_configurator.py`
  orders route and DNS application and rolls routes back if DNS setup fails.
- Wired the configurator into the managed Sentry service and DHCP session.
  Missing DHCP gateway/DNS values fail setup. Successful status distinguishes
  DHCP address, IPv4 routes, and VPN DNS. The GUI explicitly says IPv6 remains
  unmanaged and this is not firewall or kill-switch protection.
- On tunnel loss or Sentry restart, Sentry retains the route/DNS journal and
  IPv4 guard instead of restoring direct routing. Explicit Disconnect is
  required to restore the previous DNS settings and remove the owned routes.
  Switching to another server while the guard is active is refused until that
  explicit cleanup. If route/DNS cleanup fails, service Stop is refused so the
  guard is not silently discarded.
- Orderly systemd Sentry shutdown releases DHCP/address state while retaining
  route/DNS journals. It does not interpret a service restart as a user's
  request to restore ordinary networking. DNS restoration failure also keeps
  the IPv4 route guard in place.
- DHCP renewal overlap checks ignore only the two Sentry-marked split routes on
  the correlated VPN adapter. Other interfaces and unmarked routes remain in
  the overlap check. A changed address, gateway, or DNS set on renewal moves
  the session to guarded status until explicit Disconnect.
- Updated the roadmap, Sentry design, prototype README, Sentry README, handoff,
  and Agent Guide to distinguish source implementation from host validation.
- Verification: 289 GUI tests pass, Ruff passes, mypy passes across 21 source
  files, and `git diff --check` passes. Route inspection commands could not
  open netlink in this sandbox, so no host route was changed or inspected.
  No DNS, route, firewall, or service settings were applied to the host.
  Installed-service behavior and IPv4 egress/DNS checks still need a controlled
  live test. IPv6 policy and firewall lockdown remain unimplemented.

## 2026-12-24 — Record future SoftEther Server UI and VM lab

- Added a separate future workstream for exploring SoftEther VPN Server
  administration after observing the actual server setup and management
  workflows.
- Recorded the initial two-Linux-VM lab, isolated VirtualBox internal network,
  and possible localhost-only server web UI reached through SSH. The first
  concept is one selected server at a time, with a verified host identity and
  editable location label. Candidate status, logs, connected-user, and session
  termination workflows remain subject to discovery.
- No server UI, VM, SSH connection, or server configuration was created or
  changed.

## 2026-12-24 — Record optional startup-lockdown direction

- Documented the user's future **Lock internet until VPN** option as an
  opt-in, whole-computer firewall policy, off by default. When enabled, it
  should load before interface setup and block every user's ordinary traffic
  until Sentry verifies the VPN path or the user explicitly releases lockdown.
- Recorded the deliberate startup exceptions for physical link setup, VPN Gate
  catalog DNS/HTTPS, and the selected relay. The catalog service and relay can
  see the user's original source IP; external sites should see the relay's exit
  address only after verified VPN routing. Multi-hop remains separate future
  work.
- This records product direction only. No firewall, routing, boot-service, or
  live network behavior was implemented or tested.

## 2026-12-24 — Harden managed DHCP validation and tunnel-loss cleanup

- DHCP subnet-mask parsing now checks that the mask has contiguous leading
  one-bits. Added a regression case for `0.0.255.255`, which Python's
  `IPv4Network` accepted as `/16` even though it is an inverted mask.
- If DHCP lifecycle polling or stop fails, Sentry now attempts local cleanup
  from the exact address journal. When that fails, it retains the cleanup
  state and retries on later service polls instead of dropping the recovery
  handle.
- Managed Sentry now reconciles its DHCP address with SoftEther status. When
  the app-managed profile is reported disconnected or the SoftEther Client is
  stopped, it skips remote DHCPRELEASE, removes the journaled local address,
  and logs the `vpn_lost` state. Unknown SoftEther status does not trigger
  cleanup. This is source/test verified only, not yet tested live by dropping
  a VPN session.
- Preview-controller tests now explicitly select preview mode so an installed
  managed Sentry service on the test host does not change their expected
  startup path.
- The DHCP packet receiver now returns each non-DHCP Ethernet frame to the
  bounded exchange loop, which stops after a fixed number of unrelated frames
  instead of spinning inside the raw-socket transport. Invalid DHCP OFFERs are
  ignored without DHCPDECLINE because the offered address has not been
  acknowledged. The parser also preserves an empty `yiaddr` rather than
  substituting `ciaddr` and accidentally treating it as a granted address.
- DHCPDISCOVER is retried within a bounded total wait, and T1/T2/expiry timing
  starts when the validated ACK arrives instead of after address application.
- Received DHCP replies must come from UDP port 67 at the IP address named by
  the DHCP server-identifier option. A reply from another source is ignored.
- The IPv4 route planner now parses `ip -j -4 route get` output, represents
  on-link relays without inventing a gateway, rejects an underlay gateway that
  overlaps the VPN subnet, and exposes relay-first application order with
  reverse rollback order. It still does not invoke `ip` or change routes.
- Verification: all 262 GUI tests pass; Ruff and mypy pass. No live VPN,
  address, route, DNS, firewall, or system-service state was changed.

## 2026-12-24 — Validate managed DHCP address cleanup on disconnect

- After the user disconnected the remote VPN session, `vpn_vpngate` showed
  only its IPv6 link-local address; its DHCP IPv4 address was gone.
- The IPv4 route table still showed the default via `eno1` and the same local
  LAN/container routes. This confirms local address cleanup without a default
  route change. The GUI's release log was not included, so remote DHCPRELEASE
  is not separately confirmed by this output.

## 2026-12-24 — Validate managed Sentry DHCP address acquisition

- The user manually installed and started the development systemd unit, then
  launched the GUI with access to the dedicated control group. Sentry accepted
  service and VPN actions over the root-owned system socket.
- On relay `219.100.37.104`, the managed Sentry received a one-hour lease and
  applied `10.239.96.44/16` to `vpn_vpngate`. The safety panel reported the
  physical default route via `eno1`, the adapter's IPv6 link-local address, and
  no IPv6 default route. The log confirms Sentry left routes and DNS unchanged.
- This validates one live managed DHCP acquisition under the current unit. It
  does not validate routing or egress. Disconnect address cleanup is recorded
  above; the route and DNS stages remain ahead.

## 2026-12-24 — Report managed Sentry startup recovery failures cleanly

- The system-service entry point now catches a failed DHCP-address recovery,
  prints its specific reason to standard error for the system journal, and
  removes only the socket it created before returning failure. This keeps the
  control API closed when recovery is incomplete.
- Added regression tests for the failed-recovery startup path, orderly stop
  cleanup, cleanup failure logging, and owned-socket removal. Verification: all
  242 GUI tests pass; Ruff and mypy pass; `systemd-analyze verify
  systemd/softether-sentry.service` passes. No service was installed or
  started, and no live network settings changed.
- The unit's socket-family allowlist now also includes `AF_NETLINK`, required
  by the `ip` subprocess used for adapter inspection and address ownership.
  The unit test checks for both `AF_NETLINK` and DHCP's `AF_PACKET`.
- On orderly systemd shutdown, Sentry now stops its owned network session,
  attempts DHCP release, and removes the exact journaled adapter address before
  closing the control socket. A cleanup failure is sent to the system journal;
  abrupt-crash recovery remains a separate host-test item.

## 2026-12-24 — Make managed Sentry find SoftEther tools

- Added a fixed service `PATH` containing `/usr/local/vpnclient` and standard
  system binary directories. The managed Sentry uses `shutil.which` for
  `vpnclient` and `vpncmd`, and systemd does not inherit a user's interactive
  shell environment.
- Added regression checks for the SoftEther search path, `AF_PACKET`, and the
  bounded network capabilities declared by the service unit.
- Verification at this step: all 239 GUI tests pass; Ruff and mypy pass;
  `systemd-analyze verify systemd/softether-sentry.service` passes. This is a
  source and unit-template change only. The service has not been installed or
  started, and no host network settings were changed.

## 2026-12-24 — Add a no-side-effect IPv4 tunnel route planner

- Added a pure planner for a pinned `/32` route to the VPN relay through the
  captured physical gateway, plus two `/1` routes through the validated VPN
  gateway. The existing default route remains in place as rollback state.
- Validates IPv4 addresses, subnet containment, and interface names. It does
  not run commands, change routes, touch DNS, or assert egress protection.
- Added route-plan tests. All 232 tests pass; Ruff, mypy, and `git diff --check`
  pass. Applying or verifying routes remains for a supervised host stage.

## 2026-12-24 — Capture validated DHCP gateway metadata for route planning

- The DHCP packet decoder now requests and bounds-checks the standard router
  option. It retains the first offered IPv4 router as lease metadata and
  validates that it is a usable host address inside the leased subnet, distinct
  from the client address.
- Renewal and rebind preserve the previously validated gateway when an ACK
  omits the router option, and validate it against the renewed subnet. Invalid
  router data rejects and declines the offer.
- This stage does not install a route or change DNS. Added malformed-option,
  subnet-validation, renewal-retention, and decline tests. All 224 tests pass;
  Ruff, mypy, and `git diff --check` pass.

## 2026-12-24 — Fail closed on managed Sentry recovery and serialize DHCP lifecycle

- The managed Sentry entry point now checks that startup recovery leaves its
  DHCP session owner idle before it exposes the system control socket. If a
  previous journaled adapter address cannot be removed, service startup fails
  and the socket is cleaned up.
- `DhcpNetworkSession` already holds one reentrant lock across start, poll,
  stop, and recovery. Added a concurrency regression test proving that stop
  waits for an in-progress lease poll instead of racing address cleanup.
- Added managed-service tests for successful recovery, recovery failure, and a
  missing session owner. Host systemd/capability validation remains outstanding.

## 2026-12-24 — Keep SoftEther safety output within its card

- Changed the SoftEther VPN Client card's detail output to a compact,
  read-only text area that wraps to the card width and scrolls vertically as
  needed. Long service and connection messages no longer expand the safety
  panel width; the text remains selectable for copying.
- Added widget checks for read-only behavior and both scrollbar policies.
  Targeted safety-dashboard tests, Ruff, and mypy pass.

## 2026-12-24 — Report Sentry startup failures at the source

- The GUI now waits briefly for the per-user Sentry monitor to answer before
  starting heartbeat polling. If the child process exits or never creates its
  control socket, the safety panel receives a startup-specific message with
  the exit code or last socket error and the Sentry process-log path. Child
  startup output is captured in that log, including output produced before
  the monitor's rotating logger initializes.
- The GUI no longer starts a heartbeat thread against a socket that failed to
  appear, avoiding repeated `ENOENT` messages and making the service buttons'
  missing dependency clearer.
- Startup output exposed the cause on the affected host: standalone
  `monitor.py` imported `network_session.py`, whose package-relative imports
  failed without a package context. The preview monitor now imports that
  service-only type dependency only during static type checking. This keeps
  direct-script preview startup working while the managed service continues to
  import the package normally.
- Added a regression test that runs `monitor.py --help` in the same standalone
  script mode used by the GUI, alongside the controller early-exit test.
  Targeted tests, Ruff, and mypy pass. A live desktop retry is still needed to
  confirm the socket appears and service controls reach Sentry.

## 2026-12-24 — Record Debian package direction

- Set the first installer goal to one `amd64` `softether-gui` Debian package
  bundling the GUI with its Python/PySide runtime, Sentry, and the existing
  SoftEther Client, `vpncmd`, and required common SoftEther files.
- CMake, compiler, and headers are build-machine requirements. End users should
  not need them or a development virtual environment. Host runtime-library
  dependencies will be declared for APT.
- Proposed test targets are Debian 12/13, Ubuntu 22.04/24.04, and matching
  Linux Mint releases. They are not support claims until package builds and
  install tests pass. Other architectures and distributions need separate
  validation.
- No package was built or installed in this documentation update.

## 2026-12-24 — Correlate SoftEther VPN adapter with Linux TAP link

- Sentry now reads the selected `VPNGate` adapter MAC through `vpncmd
  NicGetSetting` and matches it against Linux's JSON link data. It accepts only
  one matching up interface, so DHCP no longer assumes the interface name
  `vpn_vpngate`.
- Adapter correlation failure is retained in DHCP status and returned with the
  SoftEther connection result. The session remains honestly distinct from a
  successful VPN transport connection.
- Read-only VPN network diagnostics use the same MAC-based resolution. Added
  parser, interface matching, ambiguity, down-link, connection-flow, and GUI
  detail-formatting tests. The safety panel distinguishes a connected SoftEther
  session from DHCP address setup and keeps routing/egress marked unverified.
- Verification: all 208 tests pass; Ruff, mypy, and `git diff --check` pass.
  The local SoftEther Client was stopped and sandbox netlink access is blocked,
  so live MAC-to-interface confirmation remains for a connected host run.
- Routes, DNS, firewall, and package behavior are unchanged. The package work
  is deferred until the VPN connection path is completed.

### Linux adapter lookup correction

- A connected-host run showed `NicGetSetting VPNGate` returning SoftEther error
  33 (`Unsupported`). Source inspection confirmed that command is unavailable
  on Linux. The earlier MAC-based lookup therefore could not work on the
  user's Linux client.
- Sentry now verifies `VPNGate` in `NicList`, derives the TAP name using
  SoftEther's `GenerateTunName` rule (`vpn_` plus the lowercased adapter name,
  truncated to 15 characters), and checks that exact Linux link is up. For
  `VPNGate`, the expected interface is `vpn_vpngate`.
- Tests cover the naming rule, truncation, invalid names, and monitor lookup.
  The full suite passes with 237 tests, Ruff passes, and configured mypy passes.
  The socket was bumped to v17 so a GUI launch cannot reuse the old per-user
  monitor.
- Live confirmation succeeded on the user's connected host: the safety panel
  reported `vpn_vpngate`, its IPv6 link-local address, no IPv4 address, and the
  default route via `eno1`. It also correctly reported DHCP as unmanaged by
  that preview Sentry process. No route, DNS, or firewall changes occurred.

## 2026-12-24 — Add initial managed Sentry service wiring

- Added a root-owned service entry point that creates the dedicated-group
  system socket, authorizes peers from kernel Unix-socket credentials, and
  instantiates the DHCP session owner with a root-owned address journal.
- Added a systemd unit template with restricted capabilities and filesystem
  access. It assumes the future package installs under `/usr/lib/softether-gui`
  and creates the `softether-sentry` group.
- The GUI selects the system socket when the service unit is installed and
  reports an unavailable service rather than silently starting the unprivileged
  preview monitor. Preview behavior remains unchanged when no unit exists.
- Added tests for group authorization and GUI system-service selection. This
  does not install or start the unit. Package setup, host systemd sandbox and
  capability checks, SoftEther adapter correlation, and live managed-service
  validation remain outstanding.
- Verification: all 198 GUI tests pass; Ruff and mypy pass across 21 source
  files; `systemd-analyze verify systemd/softether-sentry.service` and
  `git diff --check` pass. The service itself was not installed or started.

This is a user-facing record of notable fixes and behavior changes. It is not a substitute for Git history. The current implementation details are in the [GUI README](../../linux-client-gui/README.md); future work is tracked in the [roadmap](ROADMAP.md).

## 2026-12-20 — Sentry connection and diagnostics update

- Extracted pure display formatters from the main GUI module into `linux-client-gui/formatters.py`; added focused unit tests without changing formatting behavior.
- Extracted the `Server` model, VPN Gate CSV and webpage-port parsers, and catalog fetch helpers from the GUI module into Qt-free `linux-client-gui/catalog.py`; added parser tests while preserving the existing fetch and display flow.
- Moved catalog cache and favorite JSON file I/O into `linux-client-gui/storage.py`; the window still owns the in-memory UI state and refreshes favorite snapshots as before.
- Moved server sorting and field matching into Qt-free `linux-client-gui/catalog_view.py`; the country tree still applies the same sort options and search fields.
- Split the safety dashboard construction out of the main window's UI builder into `_build_safety_panel`, keeping the same card and button wiring while shortening the main layout method.
- Split the server actions and labeled details form into `_build_details_panel`, retaining the existing button callbacks and field labels.
- Split the activity log UI into `_build_activity_log_panel`, preserving the clear/debug controls and persisted log loading.
- Split the country/favorites tree, search, sort, and refresh controls into `_build_server_browser_panel` with their current callbacks and saved-selection behavior intact.
- Preserved the selected server's listed SoftEther TCP port when the GUI starts a stopped client service and resumes the queued connection; the resumed attempt no longer silently falls back to common ports.
- Changed VPN account/profile setup, connect, and disconnect operations to use the unprivileged local SoftEther management interface. Polkit remains for starting and stopping the VPN Client service in this prototype.
- Serialized state-changing Sentry requests so concurrent service/connect/disconnect requests cannot interleave changes to the shared VPN profile.
- Forced a stable `C` locale for SoftEther command output and replaced the batch parser's broad `failed` substring check with explicit error markers and per-command success-marker counts.
- Redirected Sentry process output to a per-user data log so startup tracebacks and monitor diagnostics are retained instead of discarded.
- Bumped the Sentry protocol/socket version so the GUI starts the revised monitor instead of silently reusing an older per-user process; the current socket is `monitor-v12.sock`.
- Added read-only connected-state diagnostics for the VPN interface IPv4 address and system default-route interface; no address, route, or DNS changes are made.
- Added persistent, per-user debug logging controls and activity log storage. Debug output includes GUI actions, Sentry protocol activity, SoftEther command results, and VPN Gate connection probe timing; credential-shaped command arguments are redacted.
- Added current SoftEther Client and app-managed VPN Gate connection state checks to the safety dashboard and heartbeat. A connected SoftEther session is shown as unverified because system routing and DNS are not verified.
- Batched VPN Gate account setup and connection through one `vpncmd` input file. The batch now runs through the unprivileged client management interface.
- Added VPN Gate server-page lookup for each server's SoftEther TCP port, retaining the CSV as the main catalog. Connection details show the port when available; otherwise Sentry checks the common ports.
- Hardened page parsing against changing VPN Gate table markup and improved error messages to identify whether the listed port or common ports failed.
- Kept VPN Gate certificate verification enabled. First use requires explicit fingerprint review and pinning; a changed certificate is surfaced for user review.
- Confirmed from the user-provided connection log that a session can reach `Connection Completed (Session Established)` and that the selected TCP port, encryption, and Sentry state are reported.
- Confirmed that VPN account/profile setup and connection succeed through the unprivileged management path after the service-start authorization.
- Confirmed from the user-provided stop log that `AccountDisconnect` and `vpnclient stop` complete and Sentry reports the client service stopped.
- Recorded the route diagnosis from a connected user session: `vpn_vpngate` existed without an IPv4 address and the system default route remained on `eno1`.
- Confirmed with `nmcli device status` that NetworkManager leaves both SoftEther TAP interfaces unmanaged; Sentry will need an explicit DHCP/network backend rather than assuming NetworkManager configures them.

## 2026-12-20 — VPN Gate DHCP diagnostic

- Captured the DHCP exchange on the app-managed `vpn_vpngate` interface for one VPN Gate relay. The relay at `10.211.254.254` acknowledged client address `10.211.1.152`, subnet mask `255.255.0.0`, gateway `10.211.254.254`, DNS servers `10.211.254.254` and `8.8.8.8`, and a 3600-second lease.
- Used `dhclient -sf /bin/true` to observe the lease without applying its address, route, or DNS options. The normal system default route remains a separate concern; DHCP setup still needs to be implemented with a scoped backend and verified before route changes.
- This confirms DHCP on the tested relay only; VPN Gate relay behavior can vary.

## 2026-12-21 — Sentry review fixes and tests

- Added 21 tests for Sentry request validation, malformed/oversized messages, connection profile commands, certificate approval, service start/stop dispatch, disconnect, action locking, and long command output.
- Made the local peer-credential check fail closed if `SO_PEERCRED` is unavailable or returns malformed data.
- Counted `vpncmd` success and error markers from complete stdout before truncating the text shown in logs.
- Changed the pre-connect TLS probe to read the relay's leaf certificate with a permissive context for fingerprint display only. SoftEther continues to verify the pinned certificate during the VPN connection.
- Added a dedicated user message when Sentry reports another action is already running.
- Verification: 60 GUI tests pass, Ruff and the configured mypy check pass, and the changed Python modules compile. The DHCP/address, route, DNS, and firewall behavior is unchanged.

## 2026-12-21 — Address-only DHCP experiment helper

- Added `linux-client-gui/sentry/dhclient_address_hook.py` as a manual ISC dhclient hook prototype, separate from the GUI and Sentry monitor.
- The hook accepts only the app's current `vpn_vpngate` adapter, validates the lease IPv4 address and contiguous `/8`–`/30` mask, and rejects overlaps with local IPv4 networks/routes or the configured VPN relay.
- BOUND/RENEW/REBIND/REBOOT events apply or replace only the adapter's IPv4 address. EXPIRE/FAIL/RELEASE/STOP remove only the prior lease address. DHCP routes, DNS, and all other lease options are ignored.
- Added fake-runner tests for address apply, overlap rejection, invalid masks, release, and interface/event scoping.
- At initial implementation, this helper had not been run against a live adapter. It remains separate from the GUI and Sentry. See the live-validation entry below for results and remaining checks.

## 2026-12-21 — Manual address-only validation on one relay

- On VPN Gate relay `115.179.206.241:443`, DHCP ACKed `10.211.2.4/16` from gateway `10.211.254.254`, with DNS options `10.211.254.254` and `8.8.8.8` and a 3600-second lease. A packet capture tied the ACK to `vpn_vpngate`'s MAC and transaction ID.
- AppArmor's `/{,usr/}sbin/dhclient` profile denied execution of the hook from the source checkout and denied lease/PID files explicitly placed in `/tmp`. AppArmor was left enabled. The existing no-op dhclient was stopped; the address helper was called directly through Python for this manual validation.
- The hook applied `10.211.2.4/16`; `10.211.254.254` replied to 3/3 pings sent through `vpn_vpngate`. Linux automatically added the connected `10.211.0.0/16` route while the address was present. The default route remained via `eno1`; DNS was unchanged.
- `dhclient -r -sf /bin/true` stopped the no-op client, then the helper's `RELEASE` event removed `10.211.2.4/16`. The adapter returned to link-local IPv6 only and the connected IPv4 route disappeared; the default route remained via `eno1`.
- Still outstanding: supported AppArmor-compatible hook/state-file placement, a real DHCP renewal through the hook, and repeat validation on another relay. The hook is not integrated into Sentry.

## 2026-12-21 — Extract reusable DHCP lease validation

- Extracted IPv4 lease parsing and local-network overlap validation into `linux-client-gui/sentry/lease.py`, so a future DHCP backend can reuse the rules without depending on dhclient hook variables.
- Relay identity is mandatory and checked against the lease subnet. Lease addresses and prefixes are validated; leases shorter than five minutes are rejected and accepted address lifetimes are capped at 24 hours.
- The manual hook no longer applies addresses from dhclient `REBOOT` or `TIMEOUT` events, which may refer to a stale cached lease. Address application now sets kernel `valid_lft` and `preferred_lft`; DHCP routes and DNS remain ignored.
- Added pure validator tests and hook regressions for missing relay, short and capped lease times, and stale events. Verification: 21 focused tests pass and Ruff passes for the changed Python modules.
- No live interface, route, DNS, firewall, or AppArmor configuration was changed by this code update. The extracted rules prepare the selected built-in DHCP implementation.

## 2026-12-21 — Add the built-in DHCPv4 protocol core

- Added `sentry/dhcp_packet.py` with a bounded BOOTP/DHCPv4 encoder/parser. It validates message type, fixed header, transaction/client identity, required fields, option lengths, duplicate options, and packet size; unknown options are ignored.
- Added `sentry/dhcp_client.py` with discover/select/request, renewal, rebind, decline, and release exchanges. Its UDP socket enables broadcast and binds with `SO_BINDTODEVICE` before binding to client port 68. Network overlap checks fail closed if local state cannot be inspected.
- The client is injectable and tests use fake sockets; no live DHCP packets were sent and no live adapter was configured. Address journaling, `ip` application, timers, transport capability testing, and installed-Sentry integration remain outstanding.
- Verification: 39 focused DHCP/lease tests pass; Ruff and mypy pass for the changed DHCP/lease source modules.
- The DHCP-backend decision is recorded in `docs/linux-client-gui/SENTRY_DESIGN.md`: the built-in client is for the installed privileged Sentry, not the current unprivileged preview monitor.

## 2026-12-21 — Add DHCP address journal and recovery

- Added `sentry/dhcp_address.py` to apply a validated lease address to one selected adapter, set the kernel address lifetime, inspect the adapter to verify the result, and remove only the exact address recorded by Sentry. It does not install routes or DNS.
- Address ownership is written atomically to a mode-0600 journal before `ip address replace`; interrupted `applying`, `active`, or `releasing` states can be recovered by removing that exact address. A journal conflict or malformed journal fails closed.
- Added fake-runner tests for write-ahead order, successful verification, failed verification, release, recovery, journal permissions, and corrupt/path-traversal state.
- Verification: all 144 GUI tests pass; Ruff and configured mypy pass. No live DHCP packets, adapter changes, or route/DNS changes were made.
- Still outstanding: test socket binding and DHCP behavior under the planned installed-service sandbox/capabilities on target distributions; add a supervised renewal/rebind timer and service lifecycle integration. The module is not wired into the GUI or current per-user monitor.

## 2026-12-21 — Add DHCP lease renewal lifecycle

- Added `sentry/dhcp_lifecycle.py`, a single-lease supervisor intended to be polled by the installed Sentry event loop. It schedules renewal at T1 (one half of the lease), rebind at T2 (seven eighths), and expiry cleanup using an injected monotonic clock; it creates no worker thread and does not sleep.
- Failed renewal/rebind attempts retry before the applicable T2/expiry deadline. NAK, rejected lease, or server identity change removes the owned address; expiry removes it locally. Successful ACKs reapply the address with the renewed kernel lifetime. Failed initial address application attempts both journal recovery and DHCP release.
- Added fake-clock tests for due-time behavior, T1/T2 scheduling, retries, rebind, NAK, expiry, and cleanup. Verification: all 155 GUI tests pass; Ruff and configured mypy pass.
- This supervisor is not yet called by the development monitor or an installed system service. Socket/capability transport validation and privileged integration remain outstanding; no live network state changed.

## 2026-12-21 — Add malformed DHCP packet fuzz-style tests

- Added deterministic malformed-input coverage for the DHCP decoder using seeded arbitrary byte strings (including lengths outside protocol bounds) and mutations/truncations of valid replies. Each input must either raise the documented `DhcpPacketError` or return a packet with bounded, typed fields; unexpected exceptions fail the test.
- The test uses only Python's standard library and fixed seeds, so it is repeatable and adds no runtime or development dependency. It is a regression-oriented fuzz-style smoke test, not a replacement for a coverage-guided fuzzer.
- Verification: all 157 GUI tests pass; Ruff and configured mypy pass. A direct mypy run also passes for all five DHCP source modules.

## 2026-12-21 — Expand Sentry mypy coverage

- Added the GUI-side Sentry controller, local client/protocol, monitor, lifecycle/logging, and DHCP modules to the configured mypy source set.
- Fixed type-only issues surfaced by the wider check: JSON status version narrowing, stream redirection typing, package/script import aliases, and the Unix server state cast. Runtime behavior is unchanged.
- Added the manual DHCP transport probe to check UDP/68 binding on one named SoftEther interface. It sends DISCOVER and validates OFFER only; it does not request/apply a lease or alter routes/DNS. Its network snapshot parser has fake-command tests.
- Verification: all 160 GUI tests pass; Ruff and configured mypy pass across 18 source files. The manual probe was not run live.

## 2026-12-21 — Fix DHCP reply minimum and constrain UDP output

- The manual transport capture showed the relay's valid DHCPOFFER was 290 bytes, shorter than the decoder's incorrect 300-byte receive minimum. The decoder now accepts the smallest reply containing the required DHCP message type and server identifier; tests cover the observed 290-byte offer and a minimal unpadded NAK.
- The same capture showed DHCPDISCOVER on `vpn_vpngate` with source IPv4 `192.168.1.116`. The UDP client now supplies Linux `IP_PKTINFO` with the VPN adapter's interface index on every send, alongside `SO_BINDTODEVICE`, to constrain output-interface/source selection. This needs a new live capture to verify the resulting packet source and physical-interface isolation.
- The first probe timed out because its parser ignored the short offer. No DHCPREQUEST was sent and no IP address, route, or DNS was changed. The updated transport has not yet been live-tested.
- Verification after these fixes: all 162 GUI tests pass; Ruff and configured mypy pass across 18 source files. The new packet-source behavior still requires the live capture.

## 2026-12-21 — Make the manual DHCP probe offer-only

- Changed the manual transport probe to stop after a valid DHCPOFFER. It sends no DHCPREQUEST and does not allocate or release a server-side lease, apply an address, or change routes/DNS.
- Added a fake-socket test proving the probe path sends DISCOVER only. The next live capture should verify the packet's IPv4 source is `0.0.0.0` and that no DHCP packet leaves through `eno1`.
- Verification: all 163 GUI tests pass; Ruff and configured mypy pass across 18 source files. The updated probe has not yet been run live.

## 2026-12-21 — Sentry installed-service design

- Added `docs/linux-client-gui/SENTRY_DESIGN.md` to define the planned threat model, fixed GUI-to-Sentry API, SoftEther management boundary, root-owned state, systemd hardening, staged network ownership, and install/upgrade/uninstall behavior.
- Recorded the user experience requirement that administrator authorization happens during installation or initial setup, then a persistent narrow policy lets the selected user start Sentry and use approved service controls without repeated password prompts. The administrator password is never stored.
- Marked system D-Bus with a dedicated group or equivalent policy as the proposed installed transport. The current per-user Unix socket and `pkexec` prototype remains unchanged.
- Documented the open question of securing SoftEther's local management interface so ordinary users cannot bypass Sentry, and the release gates before any protected status.
- This documentation does not install a system service, change authorization policy, configure routes/DNS, or modify firewall rules.

## 2026-12-21 — Phase-based safety status and transition logging

- Added `SafetyDashboard.show_phase(...)` as the single renderer for the protection card's phase label, explanation, and indicator color. It preserves the explicit “connected, routing unverified” wording and can display an adapter address when a later phase provides one. Removed the duplicate string-to-display mapping from the main window.
- The GUI now logs each observed connection-phase transition once, including user-triggered and Sentry-reported changes. Debug mode adds the transition source and client/VPN/pending-action state; unchanged heartbeats do not repeat transition entries.
- Removed the duplicate `_connected` state flag; the state machine derives connection state from its observed VPN status. Added a typed `ConnectionAction` enum and an allowed-operation-phase table that rejects overlapping and invalid disconnect operations. A successful service-start result now updates the service state immediately instead of waiting for the next heartbeat.
- Added state and offscreen dashboard tests for service-start reconciliation, observed connection state, phase text, detail, and indicator color.
- This is still UI state reporting only. It does not verify routes, DNS, traffic egress, or firewall protection.

## 2026-12-21 — Bounded Sentry process log

- Moved process-output ownership into the GUI-launched Sentry monitor so the open log can rotate while the process is running.
- `sentry-process.log` now caps each file at 1 MiB and keeps one rotated backup. Stdout and stderr, including Python tracebacks, go through the rotating logger; the existing per-user data location is unchanged.
- Added rotation tests for recent-output retention, bounded active/backup sizes, stdout/stderr capture, invalid configuration, and controller launch arguments. The full GUI test suite passes: 74 tests.
- Added stale/duplicate per-user monitor cleanup to the roadmap as a separate follow-up. It will reuse a healthy current monitor and only retire obsolete same-user monitors after dedicated safety tests.

## 2026-12-21 — Per-user stale Sentry monitor cleanup

- Added startup cleanup for obsolete versioned Sentry sockets inside the current login's private runtime directory. The current monitor and another monitor with a live or not-yet-used GUI heartbeat are preserved.
- Removes only an owned socket that has no responding monitor. A responding obsolete monitor is eligible for `SIGTERM` only when its GUI heartbeat is lost and `/proc` confirms the exact same-user `monitor.py` process plus matching socket argument. Unverified processes and paths are left alone.
- Cleanup decisions are forwarded to the GUI activity log. It does not scan another user's runtime directory, touch SoftEther's VPN service, or stop the reusable Sentry monitor when the GUI closes.
- Added tests for dead/unresponsive sockets, active monitors, stale-but-unverified processes, same-user process/script/socket matching, socket replacement races, other-user runtime ownership, and startup event forwarding.
- Bumped the Sentry socket protocol to v13 so this GUI starts the cleanup-capable monitor rather than silently reusing the older v12 monitor.
- Verification: 86 GUI tests pass, including cleanup race and process-association cases. No monitor process was signaled during tests; termination is covered through injected test doubles.

## 2026-12-21 — Sentry GUI owner identification

- Each GUI launch creates a random instance marker and sends it with its Sentry hello and heartbeat. Sentry records the connecting PID from Linux Unix-socket peer credentials, not from a client-supplied PID, and records that process's `/proc` start time to guard against PID reuse.
- Sentry status now reports the GUI marker, PID, and whether that same process still exists. Startup cleanup preserves an obsolete monitor when its recorded GUI process is still alive and can retire it after the heartbeat is lost and the process is gone, subject to the existing same-user monitor/script/socket checks.
- The GUI detects Sentry loss through failed status heartbeats; Sentry detects GUI heartbeat loss and checks whether its recorded GUI process still exists. Cleanup leaves the monitor alone when GUI liveness is unknown.
- The identifier is per GUI launch. Status identifies the latest GUI heartbeat seen by a monitor; it does not claim a one-to-one process relationship if multiple GUI windows share the same per-user monitor.
- The safety panel shows the short marker and PID; Debug mode logs the full marker and process-liveness status for diagnosis.
- Verification: all 90 GUI tests pass, including marker validation, kernel-peer PID association, process-liveness detection, and lifecycle cleanup. Tests use a mocked process probe and do not signal a live monitor.

## 2026-12-21 — Extract INI settings store

- Moved QSettings ownership and typed INI reads/writes into `linux-client-gui/settings_store.py`; the main window now uses that wrapper for its existing preferences and view state.
- Kept the per-user `settings.ini` path, keys, defaults, and stored values unchanged. Added focused tests for default insertion, typed reads, and persistence after reopening the file.
- Ruff also found a stale-monitor path-resolution error case that could return an undefined local; it now returns an empty match list and has a regression test. Removed one unused test import.
- Verification: 3 settings-store tests and all 94 GUI tests pass. Ruff and mypy pass in the project `.venv`. No VPN, service, route, DNS, or firewall behavior changed.

## 2026-12-21 — Extract favorites model

- Moved favorite snapshot loading, add/remove behavior, catalog refresh reconciliation, and current-or-saved server resolution into `linux-client-gui/favorites.py`.
- Refreshing the catalog updates a favorite's saved details when it is listed, while an omitted server stays in Favorites with its last saved details. The details panel continues to label it **Not in latest list**.
- Added tests for persistent add/remove, retention after an empty refresh, and updating listed details while keeping unlisted favorites.
- Verification: all 97 GUI tests pass; Ruff and mypy pass in the project `.venv`. No VPN, service, route, DNS, or firewall behavior changed.

## 2026-12-21 — Show favorite catalog presence

- Added an explicit marker to each row in the Favorites tree: a green check when the favorite is in the latest catalog, and a gray circle when its saved snapshot is absent from that catalog.
- Added tooltip wording to explain the two states. The gray marker means “not listed”; it does not claim that a server is down. Saved missing favorites remain available in the tree.
- Verification: all 98 GUI tests pass; Ruff and mypy pass in the project `.venv`.

## 2026-12-21 — Add personal notes to favorites

- Added a multiline note field to the server details panel. It is enabled for saved favorites and debounced auto-save writes the note into that favorite's per-user snapshot.
- Favorite notes survive catalog refreshes, including when the server is absent; refreshing a listed server's details preserves its note. Existing favorites without a note load with an empty field.
- Added model persistence and widget tests for note retention and editing behavior.
- Verification: all 99 GUI tests pass; Ruff and mypy pass in the project `.venv`.

## 2026-12-21 — Move VPN action-result decisions into controller

- Added typed VPN Gate outcomes for success, busy, certificate review, stopped service, unreachable server, untrusted certificate, and general failure.
- SentryController now captures the pending server, classifies the raw response, and reconciles connection state before notifying the window. The window keeps the existing UI responsibilities: log output, certificate/service/refresh prompts, and status rendering.
- Added tests for typed connect-result classification and disconnect state completion.
- Verification: all 101 GUI tests pass; Ruff and mypy pass in the project `.venv`.

## Claude recommendation #7 — Complete

**Status: Complete.** The GUI now has the explicit connection state machine in `state.py`, Sentry startup/request/response coordination in `sentry_controller.py`, and separate widgets for the safety dashboard, server browser, details, and activity log. Connection confirmation and error dialogs are grouped in `widgets/connection_prompts.py`. Catalog parsing, persistence, sorting, and formatting are also outside the main window.

The state machine replaces the scattered pending-operation, queued-server, connection, and last SoftEther status fields. The Sentry controller validates and routes service/VPN action results and resumes a queued connection after successful service startup, preserving the selected server's listed TCP port. Widgets emit signals for actions and selection changes; the window connects those signals to the existing behavior.

Verification: 33 unit tests pass, including offscreen widget and connection-prompt tests. The full window was constructed, shown, exercised with a search edit, and closed using temporary config/data paths with Sentry startup and catalog auto-refresh suppressed. No VPN, routing, DNS, or firewall behavior was changed by this refactor.

## Claude recommendation #8 — Done

- Added fixture-based SoftEther `vpncmd` parser tests using minimal excerpts from the user's real connected, disconnected, adapter-list, and account-list output.
- Added a captured, trimmed VPN Gate server-table HTML excerpt and a parser test for its listed SoftEther TCP port.
- Extracted status/table parsing into `sentry/vpncmd_parsers.py`; Sentry now uses exact table-field matching for adapter and profile names.
- Added pytest, Ruff, and mypy configuration, development dependencies, and a GitHub Actions workflow scoped to Linux GUI changes.
- The 38-test suite passes under pytest; Ruff and mypy also pass locally. The full raw page is not stored; the fixture keeps only a minimal captured table-row excerpt.

## Current known limitations

- Status interpretation still reads SoftEther text output. Locale is fixed and batch results are counted; broader coverage across SoftEther versions and localized output remains useful follow-up work.
- The GUI does not configure or verify system-wide routes, DNS, or traffic egress.
- A user connection log confirmed `vpn_vpngate` had no IPv4 address and the system default route remained on `eno1`; SoftEther reported the VPN session established, but ordinary traffic is not routed through the VPN by default.
- No firewall rules or kill switch are implemented; a running Sentry monitor is not a protection guarantee.
- Sentry is still a per-user development process, not the planned systemd-managed installed service with persistent scoped authorization.
- VPN Gate entries can be stale or unavailable. A CSV listing is not an endpoint check; a completed VPN session does not prove that regular system traffic uses the tunnel.
- Certificate pinning is trust-on-first-use. It records the certificate the user approved but does not independently verify the first certificate's identity.

## 2026-12-23 — Use interface-bound packet sockets for DHCP transport

- A live offer-only probe received a valid 290-byte DHCPOFFER on `vpn_vpngate` (matching xid and adapter MAC), while the Python UDP socket timed out. The captured DISCOVER used source `192.168.1.116`, the physical LAN address. A simultaneous outbound capture on `eno1` saw no DHCP packets.
- Replaced the UDP/IP_PKTINFO transport with an interface-bound Linux `AF_PACKET` datagram socket. The first live capture during that revision showed no packets on either interface, so the sender now uses `AF_PACKET` raw and constructs the complete Ethernet/IPv4/UDP frame with source `0.0.0.0` before lease configuration. A separate cooked `AF_PACKET` socket is bound to the adapter for receiving.
- The manual probe remains offer-only: it never requests a lease or applies an address. No live adapter, route, or DNS changes were made during this implementation.
- The reason the split receiver saw no frames was a protocol number passed through `htons()` twice in Python's AF_PACKET address tuple. Corrected the bind and send address tuples to use the host-order Ethernet protocol value; Python performs the conversion for those tuples. The socket constructor still receives the network-order protocol value.
- Verification: the user's live capture confirms raw-frame Discover egress on `vpn_vpngate` with source `0.0.0.0`, a matching Offer from `10.240.254.254`, and zero DHCP packets on `eno1`. After correcting the double byte-order conversion, the probe successfully reported Offer `10.240.244.238/16` from `10.240.254.254` (3600-second offered lifetime) via relay `219.100.37.118`. This was DISCOVER/OFFER only; no lease was requested or applied. All 164 GUI tests pass; Ruff and mypy pass.

## 2026-12-23 — Add opt-in full DHCP exchange probe

- Added `--acquire-release` to the manual probe. It runs built-in DISCOVER/OFFER/REQUEST/ACK, validates the lease, and sends DHCPRELEASE without applying the address or changing routes/DNS. The existing default remains offer-only.
- Added CLI coverage for successful acquire/release ordering and explicit no-configuration output.
- Verification: all 165 GUI tests pass; Ruff, mypy, and `git diff --check` pass. Live acquire/ACK/release has not yet been run.

## 2026-12-23 — Verify full DHCP exchange on VPN Gate

- User ran the built-in `--acquire-release` mode against relay `219.100.37.118`. It received and validated ACK `10.240.73.204/16` from DHCP server `10.240.254.254` with lifetime 3600 seconds, then sent DHCPRELEASE successfully.
- No address was applied, and no route or DNS settings were changed during this run.
- Added the next opt-in `--apply-address` mode to apply the acknowledged address with the journal and lease lifetime, then release the DHCP lease and remove only that journaled address. Its live check is still outstanding.
- Verification: all 166 GUI tests pass; Ruff and mypy pass. No live address apply was performed.

## 2026-12-23 — Verify address-only DHCP apply and cleanup

- User ran `--acquire-release --apply-address` on relay `219.100.37.118`. The helper validated ACK `10.240.89.118/16` from `10.240.254.254`, applied and verified that address on `vpn_vpngate`, sent DHCPRELEASE, then removed the exact journaled address.
- The helper did not change the default route or DNS. A connected subnet route may be added automatically by Linux while the adapter address is present.
- Corrected the apply-mode startup message so it accurately describes the temporary address application and cleanup.
- Verification: all 166 GUI tests pass; Ruff and mypy pass. Live renewal, another relay, unclean expiry, and installed-Sentry integration remain outstanding.

## 2026-12-23 — Add IPv6 route diagnostics and align the Sentry plan

- Added read-only IPv6 adapter-address and default-route reporting alongside the existing IPv4 diagnostics. The output keeps the families separate and does not claim traffic is protected; the prototype still neither routes nor blocks IPv6.
- Added an `action_in_progress` status bit and made startup cleanup preserve an obsolete monitor while it is still finishing a state-changing request. A lifecycle regression test verifies that cleanup does not signal it.
- Bumped the local Sentry protocol/socket to v15 for the added status field, keeping GUI and monitor schema versions aligned.
- Before connecting, Sentry now disables automatic retries and startup connection for the app-managed VPN Gate profile. SoftEther creates new profiles with infinite retries by default; the explicit settings prevent a failed UI attempt from retrying in the background and prevent that profile from auto-connecting at boot.
- Added opt-in `--renew-once` to the built-in manual DHCP probe. It performs one immediate renewal REQUEST/ACK before release, with optional repeated address verification via `--apply-address`. It does not wait for T1 and has not yet been run against a live relay.
- Updated the installed Sentry design to use a group-restricted Unix socket with `SO_PEERCRED` authorization as the first installed API, and documented per-user pins, an idempotent write-ahead undo journal, and a package-owned SoftEther Client service unit as design decisions.
- Updated the roadmap and handoff to record that the built-in probe's live offer, full ACK/Release, and address apply/release stages have succeeded on one relay. Live renewal/rebind, another relay, unclean expiry, installed sandbox/capability checks, and installed-Sentry integration remain open.
- Updated the Agent Guide and Sentry/GUI READMEs to match the current probe modes and IPv6 diagnostic scope.
- Verification: all 170 GUI tests pass; Ruff passes with the added Bugbear, pyupgrade, and simplification rules; mypy passes across 18 source files. Local Markdown link and diff checks pass.

## 2026-12-23 — Exclude the VPN adapter's own connected route during renewal

- The user's first live `--renew-once --apply-address` attempt applied `10.240.118.142/16`, then rejected its renewal because the kernel's connected `10.240.0.0/16` route on `vpn_vpngate` was mistaken for an overlapping external network. DHCPRELEASE succeeded and the journaled address was removed.
- Updated the DHCP probe's network snapshot to exclude only the target adapter's connected route when it exactly matches an address on that adapter. Other routes on the VPN adapter and routes on every other interface remain part of overlap checks.
- Verification: all 170 GUI tests pass, including the snapshot regression; Ruff and mypy pass. The live renewal command should be rerun to confirm the fix against the relay.

## 2026-12-23 — Verify immediate DHCP renewal and cleanup

- User reran `--acquire-release --renew-once --apply-address` on relay `219.100.37.118`. It applied and verified `10.240.136.178/16`, received a renewal ACK for the same address with a 3600-second lease, sent DHCPRELEASE successfully, then removed the exact journaled address.
- No default route or DNS was configured. Linux may add the connected subnet route while the lease address is present.
- This confirms one immediate renewal exchange, not wall-clock T1/T2 timing, rebind, another relay, or crash expiry; those checks remain outstanding.

## 2026-12-23 — Verify immediate DHCP renewal on a second relay

- User ran `--acquire-release --renew-once --apply-address` on VPN Gate relay `219.100.37.104`. The helper applied and verified `10.239.223.224/16`, received a renewal ACK for that address with a 3600-second lease, sent DHCPRELEASE successfully, and removed the exact journaled address.
- No default route or DNS was configured. Linux may add the connected subnet route while the lease address is present.
- The same immediate renewal/apply/release flow now has successful live results on two relays (`219.100.37.118` and `219.100.37.104`). Timed T1/T2 behavior, rebind, and unclean expiry remain unverified; the second-relay check does not exercise those lifecycle paths.

## 2026-12-24 — Add a Sentry-owned DHCP session boundary

- Added `sentry/network_session.py` to compose the DHCP client, address journal, and lease lifecycle behind one service-owned start, poll, stop, and startup-recovery API. It serializes operations, refuses to start before journal recovery succeeds, and reports lease address/lifetime state without exposing DHCP packet details.
- Added read-only interface MAC and IPv4 network snapshot helpers in `sentry/network_state.py`. They validate the exact up interface and preserve the existing fail-closed overlap checks.
- Added focused tests for session startup, address cleanup after service restart, one active lease, renewal/expiry event reporting, validation, and state-inspection failures. These modules do not change the current preview monitor, live network, routes, or DNS. They are not yet wired to the GUI or a packaged systemd service.
- Verification: all 187 GUI tests pass; Ruff passes; mypy passes across 20 source files; `git diff --check` passes.

## 2026-12-24 — Wire DHCP ownership into the Sentry connection path

- `MonitorState` now accepts an injected `DhcpNetworkSession`. After SoftEther confirms the VPN session, Sentry starts DHCP on the app adapter and returns separate DHCP status, address, and lifetime fields. Disconnect stops DHCP and removes its journaled address before disconnecting the SoftEther account.
- Before changing an existing app-managed server connection, Sentry releases the active adapter lease. If local cleanup fails, it leaves the current SoftEther connection in place and reports the failure.
- `SentryServer` runs lease polling in a dedicated worker when a network session is supplied. Sentry logs DHCP state changes and refuses VPN setup when startup address recovery failed. The default per-user preview still supplies no network session, so it does not acquire a lease or change the adapter.
- Bumped the protocol and runtime socket to v16 for the DHCP status fields. Added tests for post-session acquisition, cleanup ordering, recovery failure, and independent DHCP status.
- Verification: all 192 GUI tests pass; Ruff passes; mypy passes across 20 source files; `git diff --check` passes. No system service or live network configuration was changed. A packaged system service still needs to instantiate the owner with its root-owned journal and restricted socket.

## 2026-12-26 — Confirm IPv6 has no egress on the tested connection

- While connected to VPN Gate relay `219.100.37.104`, the user checked IPv6 addresses and routes. The host had only loopback and link-local IPv6 addresses, with no global IPv6 address or default route.
- `ip -6 route get 2606:4700:4700::1111` returned `Network is unreachable`, and `curl -6 https://api64.ipify.org` failed to connect. This confirms no IPv6 egress on this host and connection at test time.
- This result does not establish behavior on other networks or relays. IPv6 routing remains unsupported, and firewall lockdown must still account for IPv6 so another network cannot bypass the intended policy.
- No code or live network settings were changed during this check.

## 2026-12-27 — Add firewall controls to the safety card

- Added `Enable` and `Release` controls to the firewall card so the intended management location is visible alongside VPN and Sentry status.
- Both controls remain disabled. The current Sentry API does not own firewall rules, so this UI does not apply, remove, or claim protection from nftables rules. The card continues to report `Not managed` and explains why the controls are unavailable.
- Verification: the safety-dashboard widget tests pass. No firewall or live network settings were changed.

## 2026-12-27 — Report Sentry firewall-table status

- Added a read-only status check that reports `active` only when the root-owned journal and live nftables ownership marker agree. Missing or mismatched state and inspection failures report `unknown`. An absent Sentry table reports `inactive` with wording that direct traffic may leave outside the VPN; the message also says other firewall rules are not assessed.
- The managed Sentry status response now includes the check, and the safety card renders Active, Inactive, Unknown, or Not managed. When Sentry is unavailable, the card reports Unknown. Enable and Release remain disabled because mutation actions are not wired into the Sentry API.
- Bumped the local monitor socket to v18 for the added status fields. No firewall rules were applied or removed. Fake-runner and widget tests cover the status rendering and ownership cases; the installed-service VM check is recorded below.
- The first VM install omitted the new `firewall_policy.py` and `firewall_preflight.py` runtime dependencies, so the service exited with `ModuleNotFoundError` and the GUI could not reach its socket. Installing both dependencies fixed startup. The follow-up client-VM check passed: the managed service returned and the GUI connected to VPN Gate relay `219.100.37.118`, acquired `10.240.205.127/16`, and reported IPv4 routes and VPN-link DNS active. The firewall card reported inactive with no Sentry table active. The GUI's network summary showed the system default route on `enp0s8`, while the split-default VPN route remained active. IPv6 still used `enp0s8` and is unmanaged. This confirms read-only firewall status in the updated VM installation; it does not validate firewall application or release actions.

## 2026-12-27 — Wire the connected-state firewall controls

- Added fixed `enable_firewall` and `release_firewall` actions to the versioned Sentry protocol. The protocol and per-user preview socket moved to v19; the system-managed socket keeps its fixed path and validates the new version.
- Enable is refused unless managed DHCP, IPv4 routes, VPN-link DNS, SoftEther's app-managed profile, the account relay/hub/adapter, and the Sentry route journal all agree. Sentry verifies the relay and public IPv4 route lookups again before applying the existing nftables policy. The manager then reruns preflight and syntax validation, journals ownership, applies, and verifies its marker.
- Release removes only a firewall table whose marker matches Sentry's root-owned journal. Unknown ownership or an inspection failure disables GUI controls. These actions are serialized with existing Sentry actions.
- The safety card now exposes Enable and Release with confirmation prompts and reports pending, active, inactive, unknown, and unavailable states. The confirmation makes the whole-computer local input/output effect explicit. The status text says this is not boot-time lockdown and does not filter forwarded traffic.
- Added fixed-action protocol tests, dashboard action tests, and formatter coverage. Verification: 352 GUI tests pass, 2 are skipped, 4 subtests pass, and `git diff --check` passes. The new action path has not yet been installed and tested through the GUI in the client VM. No firewall rules or live network settings were changed during this implementation.

## 2026-12-27 — Verify GUI firewall enable and release in the client VM

- Before the test, `nft list table inet softether_sentry` reported no table. The updated installed service restarted successfully and the GUI connected to relay `219.100.37.118` with address `10.240.9.191/16`, active IPv4 routes, and VPN-link DNS.
- The user enabled the connected-state firewall from the safety card. `nft -a list table inet softether_sentry` showed the Sentry ownership marker and default-drop input/output chains. Public egress through the VPN succeeded as `219.100.37.240`. A request explicitly bound to underlay `enp0s8` timed out, as expected while the policy was active.
- The user released the policy from the safety card. Sentry logged successful release, and `nft list tables` showed no remaining table. The safety card then reported the firewall inactive, which is the expected post-release state.
- This first GUI-to-service VM test verifies connected egress, one underlay-bound block, explicit release, and status refresh. Disconnect while the table remains active, service-failure recovery, and behavior with a non-empty firewall baseline remain untested. No host firewall rules were changed.

## 2026-12-27 — Fix GUI abort after a completed Sentry action

- The user reported `QThread: Destroyed while thread '' is still running` after firewall release. Sentry had completed the release: a follow-up status response said inactive and `nft list tables` was empty.
- The GUI controller now retains an action worker until Qt emits `finished`, while allowing a new serialized action as soon as the previous response arrives. Window close waits briefly for action workers and stays open if one has not stopped.
- Verification: 353 tests pass, 2 are skipped, 4 subtests pass; Ruff and configured mypy pass; `git diff --check` passes. On the client VM, the user then reconnected, enabled the firewall, released it, and saw the GUI remain responsive with no repeated QThread abort. The activity log reported successful release, and `sudo nft list tables` returned no tables. This confirms the GUI action-thread fix and clean table removal on this VM. No host firewall rules were changed.

## 2026-12-27 — Make the browser workspace resizable and sortable both ways

- Increased the initial activity-log share of the workspace and made the splitter handle thicker and visible. The user can drag the horizontal divider to enlarge or shrink the log; the new splitter-size setting is saved separately so an older small-log preference does not override the updated default.
- Wrapped the VPN Gate browser and server details panels in independent scroll areas. The server sort selector now has a direction button, and selecting the active sort again toggles ascending/descending. Sort field and direction persist per user. Unknown ping values remain last in either direction.
- Verification: 355 tests pass, 2 are skipped, 4 subtests pass; Ruff, configured mypy, and `git diff --check` pass. The updated layout has not yet been visually checked in the client VM.

## 2026-12-27 — Improve VPN Gate table contrast

- The user reported that favorite entries appeared light green on white and were difficult to read. Both server trees now use an explicit dark slate background, high-contrast light text, and a matching header palette. Existing green listed and blue connected markers remain distinct on the dark rows.
- Verification: 355 tests pass, 2 are skipped, 4 subtests pass; Ruff and configured mypy pass. The palette has not yet been visually checked in the client VM.

## 2026-12-28 — Add fixed VM lab connection debug mode

- Added a **VM Lab Debug** menu with live profile status and explicit connect and
  disconnect actions. Sentry accepts only fixed actions for the existing
  `lab-ipv6` profile. Before connecting, it verifies the account endpoint is
  `192.168.77.1:443`, hub `IPV6LAB`, adapter `lab6`, confirms the SoftEther
  Client is running, and refuses to connect while any other SoftEther profile
  is active.
- The feature does not create or modify the profile, handle/store passwords,
  configure DHCP, or change routes, DNS, or firewall state. Disconnect leaves
  manually added test routes alone. Bumped the per-user monitor protocol/socket
  to v20 so an older preview monitor cannot handle the new actions.
- Added tests for fixed account targeting, endpoint mismatch, active-profile
  conflict, disconnect scope, status reporting, and rejection of GUI-supplied
  endpoint fields. Sentry also bounds oversized diagnostic responses while
  preserving the action result and newline framing, with a unit test.
- The first client-VM lab action returned an incomplete response. The service
  journal identified the actual cause as `monitor.py` calling
  `vpncmd_active_account_names` when the installed `vpncmd_parsers.py` was
  missing that new helper. The monitor request handler raised `AttributeError`
  and closed the request. The initial VM update copied only `monitor.py`,
  omitting its paired parser module. Install both files together before
  retesting. Verification: 364 tests pass, 2 are skipped, and 4 subtests pass.
  Ruff and configured mypy pass. The paired VM update remains to be tested.

## 2026-12-28 — Validate GUI lab connection and routed IPv6 path

- The client VM installed the updated `monitor.py` and `vpncmd_parsers.py`
  together. The GUI then connected to the fixed `lab-ipv6` account and
  `vpncmd AccountStatusGet` reported an established session to
  `192.168.77.1:443` on the expected adapter `vpn_lab6`.
- With the GUI lab connection active, the user manually assigned
  `fd77:77::2/64` to `vpn_lab6` and routed `fd88:88::/64` via `fd77:77::1`.
  The client reached `fd88:88::2` in a second isolated server-side namespace
  with 3/3 successful IPv6 pings and TTL 63. This confirms static IPv6 tunnel
  transport through one lab router. Sentry did not configure the address or
  route. The user removed both temporary client settings after the test.
- Public IPv6 egress remains unverified because the server VM's `curl -6`
  request failed. Automatic address configuration and production Sentry IPv6
  route management are not implemented. The lab actions remain isolated and
  do not alter routes, DNS, or firewall state.

## 2026-12-28 — Narrow connected-firewall tunnel ingress

- Replaced the blanket input accept on the VPN interface with established and
  related traffic plus IPv6 neighbor solicitation/advertisement. Added an
  invalid-conntrack-state drop at the top of the input and output chains.
  Relay UDP acceleration remains unchanged pending a port/peer observation.
- The client VM loaded the updated policy through the GUI safety card. While
  active, public IPv4 route lookup used `vpn_vpngate`, DNS queries used that
  VPN link, and public egress remained `219.100.37.240`. The user disconnected
  and reconnected to relay `219.100.37.118` with the table active. Sentry
  acquired `10.240.222.78/16`, restored VPN routes and DNS, and reported the
  lease active. GUI Release removed the table, and `nft list tables` was empty
  afterward. A five-minute rollback timer was armed and stopped after Release.
- Local verification: 364 tests pass, 2 are skipped, and 4 subtests pass;
  Ruff and configured mypy pass. The actual VM load also passed the manager's
  `nft --check` before apply. This test covers connected traffic and DHCP
  reacquisition, not DHCP renewal while locked, unsolicited inbound traffic,
  relay UDP narrowing, forwarded traffic, or boot lockdown.

## 2026-12-28 — Inspect active connected-firewall rules and UDP acceleration

- With the client VM VPN and firewall active, `nft -a list ruleset` showed
  only the `inet softether_sentry` table. Its default-drop input/output chains
  and allow rules matched the current generated policy. This verifies the
  effective nftables rules in this snapshot, not coexistence with another
  host firewall.
- A relay-filtered capture showed bidirectional UDP acceleration traffic
  between local port `39055` and relay port `40003`. These are observed
  values for this session. `ss -uapn` associated the local UDP socket with
  `vpnclient`, but did not show a peer because the socket is unconnected.
- `AccountDetailSet SoftEtherGUI /DISABLEUDP:yes` was rejected. The installed
  CLI help confirms that option is unavailable. `AccountStatusGet` still
  reported UDP acceleration active, and the subsequent capture continued to
  show port `40003`. This did not validate a TCP-only connection. Keep the
  relay-IP-scoped UDP rule until a supported way to constrain the negotiated
  endpoint or disable acceleration is found.
- Firewall status currently validates the Sentry journal and ownership
  marker, not the live chain/rule contents. Altered-rule detection and safe
  unfinished-operation recovery remain the next implementation target.

## 2026-12-28 — Verify the effective connected-firewall rules

- Firewall journals now include a canonical fingerprint of the live table
  rules observed after apply. Status reports Active only when that fingerprint,
  the journal, and the table ownership marker agree. nft's harmless handle
  annotations and named `filter - 10` priority rendering are normalized.
- Modified rules, unreadable rule listings, and legacy journals without a
  fingerprint report Unknown. Release remains available only when the
  journaled ownership marker matches the live table. Recovery refuses to
  promote a changed or legacy-unfingerprinted table to Active.
- Added fake-runner coverage for matching nft rendering, altered rules,
  legacy journals, release after alteration, and recovery refusal. Local
  verification: 368 tests pass, 2 are skipped, and 4 subtests pass. Ruff and
  configured mypy pass.
- The first client-VM enable attempt correctly refused to report Active but
  exposed a canonicalization gap: nft removes the redundant
  `meta l4proto ipv6-icmp` before rendering an `icmpv6 type` rule. The
  normalizer now accounts for that rendering, with a regression test. The
  updated client VM then reported Active for a matching table. A harmless
  loopback accept rule changed status to Unknown while keeping Release
  available. Release removed the table, `nft list tables` was empty, and the
  five-minute rollback timer was stopped. This validates apply, live-rule
  mismatch detection, and explicit cleanup in this VM.

## 2026-12-28 — Define forwarding and retained-lock behavior

- The connected policy now includes an `inet` forward hook with a drop policy.
  It blocks all forwarded traffic while active. This can interrupt network
  sharing, containers, and routed virtual machines. The client-VM namespace
  test confirmed that the routed flow passed before Enable, was blocked while
  the policy was active, and passed again after Release.
- Added source tests that Disconnect and Stop leave the owned firewall table
  in place. After VPN route/DNS cleanup, status reports that ordinary traffic
  remains blocked until explicit Release.
- Made repeated network-session Stop cleanup idempotent. A second cleanup no
  longer repeats the route/DNS restoration text in the activity log.
- Added `test_firewall_forwarding.sh`, which uses two temporary network
  namespaces to verify a routed path before Enable, during the active
  forwarding drop policy, and after Release. Its rollback timer protects the
  temporary firewall test. In the client VM, the isolated flow worked before
  Enable, was blocked while the policy was active, and worked again after
  Release. The script removed the test namespaces and restored the prior
  forwarding sysctl value.
- `test_firewall_stop.sh` passed in the client VM. After GUI Stop, the table
  remained present, route lookup fell back to `enp0s8`, and a direct numeric-IP
  request timed out. After GUI Release, the request returned HTTP 301. The
  script's rollback timer was stopped at successful completion.
- Updated the safety card, firewall action response, README, Sentry design,
  roadmap, and handoff notes to describe the forwarding behavior and its
  potential impact. Local verification passes with 370 tests, 2 skips, and
  4 subtests, plus Ruff and configured mypy.

## 2026-12-28 — Add firewall crash recovery

- Managed Sentry now inspects a journaled firewall table during service
  startup. An exact matching Sentry-owned table is verified, and an interrupted
  `applying` journal is promoted to `active`. Missing, changed, malformed, or
  unowned state is left untouched and reported for explicit recovery.
- Added simulated process-crash tests before and after nft apply. A crash
  before apply leaves a stale journal that Release can clear without touching
  any table. A crash after apply is promoted only after the live marker and
  full rule fingerprint match.
- Added `test_firewall_restart.sh` for a client-VM SIGKILL/restart check with a
  five-minute rollback. The VM crash/restart run is pending.

## 2026-12-28 — Recover DHCP journal after adapter disappearance

- The first firewall Sentry-restart test exposed a startup loop. After a
  `vpnclient` crash removed `vpn_vpngate`, address recovery treated the
  expected `ip` missing-device response as a fatal failure, preventing the
  managed Sentry socket from coming back.
- DHCP address recovery now clears its exact journaled address when `ip`
  confirms that the recorded adapter no longer exists. Other address
  inspection failures remain errors.
- Added a regression test for an active DHCP journal with a missing SoftEther
  adapter. The client-VM restart test must be rerun with the updated
  `dhcp_address.py` and `system_service.py`.
- A later cleanup action restored the retained route and DNS state, confirmed
  by `1.1.1.1` selecting the underlay and the normal NetworkManager DNS
  returning. SoftEther reported error 37 because the VPN account was already
  disconnected. That condition is now treated as an idempotent successful
  disconnect when Sentry cleanup also succeeds. Cleanup status no longer
  carries the stale restart-guard warning after restoration.

## 2026-12-28 — Verify normal disconnect with the firewall active

- In the client VM, GUI Disconnect removed the tunnel address, Sentry-owned
  routes, and VPN-link DNS. The firewall table remained active and a direct
  underlay-bound request timed out.
- GUI Release removed the table. `nft list table` then reported it absent, and
  a direct numeric-IP request returned HTTP 301. The rollback timer was
  stopped after release.
- This completed the firewall Disconnect/Release check. Next test unexpected
  tunnel loss and DHCP renewal/rebind behavior.

## 2026-12-28 — Report missing routes after unexpected tunnel loss

- The client VM test externally disconnected `SoftEtherGUI` while the
  connected-state firewall was active. The direct underlay-bound HTTPS probe
  timed out, confirming that the firewall blocked egress. The VPN adapter
  address disappeared and `ip -4 route show proto 200` returned no entries,
  while `ip route get 1.1.1.1` selected `enp0s8`. The Sentry route journal and
  VPN DNS settings remained until explicit Sentry cleanup.
- This exposed a status mismatch. A journaled route plan was treated as an
  active route guard even after the kernel routes were gone. Source status now
  verifies journaled routes on tunnel loss and marks route status unknown when
  the routes are absent or cannot be verified. DNS remains separately guarded
  until cleanup. The status change requires client-VM validation.
- Sentry cleanup reported the VPN account was already disconnected, restored
  DNS/routes, and retained the firewall until Release. Release removed the
  table and direct numeric-IP egress resumed. Stop the five-minute rollback
  timer after checking whether it is still pending.
- After installing the route-verification change, the client-VM retest logged
  that the journal remained but the VPN routes were absent, and warned that
  direct traffic could use the underlay unless the firewall was active. The
  firewall remained active after external disconnect. GUI Stop performed
  cleanup, and GUI Release removed the firewall table. The rollback timer was
  stopped. This validates the tunnel-loss status correction and firewall
  retention through the observed Stop/Release path.

## 2026-12-29 — Verify DHCP renewal with the firewall active

- The client VM completed the DHCP renewal test with a one-hour VPN Gate
  lease. The test observed renewal at approximately T1, after about 30
  minutes, and confirmed that DHCP, IPv4 routes, per-link DNS, and the Sentry
  firewall all remained active.
- The test harness now polls every 30 seconds, inhibits guest sleep while it
  runs, and stores its report under the user's state directory rather than
  `/tmp`. The VM run completed without a Sentry timeout in the accompanying
  GUI log.
- Short-lease NAK/rebind coverage and host-side packet-capture inspection are
  still pending.

## 2026-12-29 — Clear retained VPN network guard in the GUI

- After the VPN Gate session ended unexpectedly, Sentry reported the DHCP
  state as guarded, the VPN routes as missing, DNS as guarded, and the firewall
  as active. The GUI disabled new connections until cleanup.
- The updated Actions panel exposed `Clear Guard`. Selecting it sent the
  idempotent disconnect/cleanup request. SoftEther reported that the profile
  was already disconnected, and Sentry restored the journaled routes and DNS.
- Final status was VPN disconnected, DHCP idle, routes restored, DNS restored,
  and firewall still active. This validates the guarded-state UI cleanup path.

## 2026-12-29 — Verify relay stability and connected firewall traffic

- After clearing the guard and reconnecting to `219.100.37.118:443`, the
  client remained connected and VPN-link DNS resolved successfully during a
  roughly four-minute check with the Sentry firewall released.
- With the firewall enabled, 20 VPN-session and DNS checks over five minutes
  all passed. The public-IP request succeeded through `vpn_vpngate` and
  returned `219.100.37.240`. A request explicitly bound to `enp0s8` timed out,
  confirming direct underlay egress was blocked while the Sentry table was
  active.
- A follow-up snapshot showed the exact Sentry table active, the public route
  via `10.240.254.254` on `vpn_vpngate`, and VPN-link DNS. The public-IP request
  again returned `219.100.37.240`, while an `enp0s8`-bound request timed out.
- An earlier packet capture showed a TCP reset arriving from the relay during
  a failed probe. The successful firewall-off and firewall-on checks suggest
  that event was intermittent. They do not establish its cause.
- A later VirtualBox NAT-interface capture ran during sustained client traffic
  with the firewall active. It contained 19,118 UDP packets matching the relay,
  including traffic in both directions between `10.0.3.15:34915` and
  `219.100.37.118:40001`. The internal-network NIC capture was empty. The
  relay UDP destination differed from the earlier observed `40003`, so the
  single observed UDP port must not be hard-coded into policy.
- A five-minute rollback-protected test added a separate nftables table to
  drop only UDP to/from the selected relay while leaving Sentry's table intact.
  The temporary rules counted 19 inbound and 1 outbound UDP packet. During the
  test, the VPN session disconnected and VPN egress failed; direct underlay
  egress remained blocked. The script removed only its temporary table. Treat
  UDP as required for this tested session and retain the current relay-scoped
  UDP allowance.
- The installed Stable 4.44 `AccountDetailSet /HELP` does not advertise
  `DISABLEUDP`. A separately built Developer Edition 5.02 `vpncmd` could not
  connect to the running Stable client, so it was not used to change account
  settings. The temporary UDP fallback test is saved as
  `linux-client-gui/test_firewall_udp_fallback.sh`.

## 2026-12-29 — Validate direct IPv4 underlay failover in the client VM

- Added a separate VirtualBox NAT network `SoftEtherFailover` on
  `10.0.4.0/24` as client adapter 3. The initial E1000 adapter boot attempt
  showed guest RCU stalls. With the adapter disabled, Linux booted normally.
  Re-enabling it with the VirtIO model booted normally and exposed `enp0s9`.
  This sequence does not establish that E1000 caused the earlier stall.
- VirtualBox initially offered `10.0.4.3`, which its DNS proxy also claimed.
  NetworkManager rejected the lease after an address-conflict check. The DHCP
  pool was moved to start at `10.0.4.10`, the stale lease records were
  preserved, and the guest received `10.0.4.10/24`.
- The client VM had default routes through `enp0s8` and `enp0s9`. The
  rollback-protected `test_underlay_failover.sh` passed all ten checks with
  the VPN disconnected and the Sentry firewall table absent. It confirmed
  backup-gateway reachability, numeric-IP HTTPS via `enp0s9` before and during
  primary-link loss, and restoration of the preferred primary route afterward.
- This test validates NetworkManager and VirtualBox direct IPv4 underlay
  failover. It does not test an active SoftEther VPN session, VPN reconnect,
  or Sentry firewall behavior on the backup interface. The VM diagnostic and
  failover scripts are `linux-client-gui/test_underlay_adapter.sh` and
  `linux-client-gui/test_underlay_failover.sh`.

## 2026-12-29 — Validate VPN connection over the backup underlay

- `test_vpn_backup_underlay.sh` passed all ten checks in the disposable client
  VM. With Sentry running, the SoftEther Client service available, the VPN
  profile disconnected, and the Sentry firewall table absent, the test took
  primary `enp0s8` down and paused for a GUI-managed VPN Gate connection.
- The relay route used backup `enp0s9`, the public route and HTTPS probe used
  `vpn_vpngate`, and restoring primary `enp0s8` left the VPN session and tunnel
  route active. The test's five-minute rollback timer was no longer needed
  after the successful primary restoration.
- This validates a VPN session over the backup IPv4 underlay with Sentry's
  firewall inactive. Firewall behavior on the backup link and recovery after
  losing both underlays remain untested.

## 2026-12-29 — Test VPN failover with the Sentry firewall active

- Added `test_firewall_backup_underlay.sh` with independent five-minute
  rollback timers for restoring the primary NetworkManager connection and
  removing only the Sentry firewall table. The test was run against a
  connected VPN Gate session over `enp0s8` with Sentry's firewall active.
- After `enp0s8` went down, the relay route moved to backup `enp0s9`. The
  Sentry firewall table remained present, direct HTTPS bound to `enp0s9` was
  blocked, and the VPN session was lost. Public traffic no longer used
  `vpn_vpngate`. This confirms that the current interface-specific relay rule
  does not allow a failover connection over the backup interface.
- The primary connection returned, but an immediate route lookup still used
  the backup path. After the user ran `ip -4 route flush cache`, the main
  routing table showed the primary default route preferred again. The test
  script now flushes this lookup cache before checking primary restoration.
- The user explicitly released the firewall. `nft list tables` showed no
  remaining Sentry table, and direct HTTPS bound to the primary adapter
  succeeded. VPN reconnection after failover remains unimplemented.

## 2026-12-29 — Capture traffic after external VPN disconnect under lockdown

- Captured all configured VirtualBox client NICs while the client VM was
  running with the VPN Gate connection and Sentry firewall active, then
  disconnected the profile through `vpncmd` and tested direct HTTPS bound to
  `enp0s8`.
- The guest retained the Sentry table. `ip -4 route get 1.1.1.1` selected the
  underlay after the VPN routes disappeared, while the underlay-bound HTTPS
  request timed out.
- The NAT NIC PCAP contained 71 IPv4 packets, all to or from relay
  `219.100.37.118`: 42 TCP and 29 UDP. There were no other IPv4 or DHCP
  packets. The internal NIC capture showed ARP only, and the backup
  NAT-network NIC had no traffic. This is one short capture around one
  external disconnect, not a proof for every firewall state.
- VirtualBox PCAP timestamps rendered near 1969 rather than the host's current
  date, so they cannot be aligned directly with GUI log timestamps. Capture
  files are in the host's ignored `~/softether-vm-captures/` directory.

## 2026-12-30 — Confirm firewall preflight refuses an existing nftables table

- Added `test_firewall_coexistence_preflight.sh`. It requires an active VPN,
  DHCP, IPv4 routes, and VPN DNS with the Sentry firewall inactive. A
  five-minute rollback removes only its own empty `inet
  softether_preflight_probe` table.
- In the client VM, GUI Enable was refused with “Existing nftables tables
  were found; coexistence is not validated.” Sentry stayed inactive and the
  unrelated empty table remained present until the test removed it. The
  rollback timer was stopped after successful cleanup.
- This validates fail-closed refusal for an unrelated nftables table. It does
  not validate coexistence with active UFW or firewalld, or IPv6 behavior on
  an underlay that has working public IPv6.

## 2026-12-30 — Validate lab relay policy and capture firewall tunnel loss

- Added `test_firewall_lab_server.sh` for the isolated two-VM network. It
  requires the pre-created `lab-ipv6` profile, the client address
  `192.168.77.2/24`, a server at `192.168.77.1:443`, and a clean firewall
  baseline. Its five-minute timer removes only
  `inet softether_lab_firewall_probe`. The passing run allowed a new relay TCP
  connection, kept the lab session established, and blocked direct
  numeric-IP HTTPS on the NAT underlay. The test removed its temporary table.
- The first attempt stopped because `lab-ipv6` was not connected. Another
  invocation from the home directory could not import `sentry` and stopped in
  preflight before applying rules. The successful run was started from the
  client project directory. Both lab scripts now change to their own project
  directory before importing `sentry`, so invocation location will not affect
  module lookup.
- A host capture of all three client NICs during the successful lab test
  contained no packets matching `1.1.1.1:443`. This is packet visibility for
  the temporary lab policy and does not validate the GUI-managed firewall.
- In a separate test, the GUI-managed Sentry firewall was enabled with
  VPN Gate connected to `219.100.37.118`. After external `AccountDisconnect`,
  the table remained present and direct HTTPS bound to `enp0s8` timed out.
  The captured NAT NIC had no packets matching `1.1.1.1:443`. GUI Release
  succeeded, and the client-side five-minute rollback timer was stopped.
  A host-shell attempt to stop that guest timer failed because its shell did
  not have the guest's `rollback_unit` variable; it did not affect the guest
  timer. The capture verifies only this IPv4 request and test window.
- During the same lab period, both guests emitted RCU stall warnings while
  booting kernel `7.0.0-56-generic`. The server's `/dev/sda3` root filesystem
  needed one manual fsck repair. It subsequently booted read/write, with
  adequate free space and no current I/O errors. Its previous journal records
  a power-off request but not completion. The cause remains unknown.

## 2026-12-30 — Add bounded live DHCP T1 probe for the isolated lab

- Added `--wait-for-t1` to the existing manual DHCP transport probe. It first
  checks the offered lease duration and refuses a lease longer than 600 seconds
  by default. It then uses `DhcpLeaseLifecycle` to apply the validated address,
  wait for T1, verify renewal, and release the lease and exact address journal.
  It does not configure routes or DNS and does not run through the Sentry
  service event loop or firewall.
- In the two-VM lab, SecureNAT had to be enabled on `IPV6LAB`; its DHCP pool
  offered `192.168.30.10/24` with server ID `192.168.30.1`. The first renewal
  probe without applying the address timed out. Repeating with
  `--apply-address` confirmed acquire, address application, immediate renewal,
  DHCPRELEASE, and address removal.
- The isolated hub lease was temporarily changed from 7200 to 300 seconds.
  The new timed probe observed T1 at about 150 seconds and received a renewal
  ACK for `192.168.30.10/24`. The lease setting was restored to 7200 seconds.
  This verifies the lifecycle code's timed T1 behavior against the lab DHCP
  server. T2/rebind, expiry, managed Sentry service-loop behavior, and firewall
  interaction remain unverified.
- Verification after the probe change: 398 tests passed, 2 skipped, and 4
  subtests passed. Ruff, mypy, and `git diff --check` passed.
- Added and live-ran a bounded `--wait-for-t2` mode in that same probe. It
  intentionally returns timeouts for T1 renewal attempts, then performs a real
  broadcast DHCP rebind at T2 and verifies the ACK. With the 300-second lab
  lease, the first rebind attempt occurred around 270 seconds. It released the
  lease and removed the journaled address; the lab DHCP lease was restored to
  7200 seconds. This exercises the lifecycle code directly rather than the
  Sentry service event loop; injected T1 timeouts are not wire packet loss.
- Added a bounded `--wait-for-expiry` mode to test local address cleanup after
  injected T1 and T2 timeouts. The probe lets the 300-second server lease age
  out and checks that `DhcpLeaseLifecycle` removes its journaled address. This
  mode passed live in the isolated VM lab. At the lease deadline, the probe
  reported expiry and removed the journaled address. No DHCPRELEASE is sent
  after expiry; the server lease expired naturally. The DHCP setting was
  restored to 7200 seconds. The injected timeouts do not represent observed
  wire packet loss or the managed Sentry service loop.

## 2026-12-30 — Validate active UFW refusal in the client VM

- With VPN Gate connected, DHCP/routes/DNS active, and the Sentry firewall
  released, the user armed a five-minute rollback that would disable UFW,
  enabled UFW, then clicked Sentry Enable in the GUI.
- Sentry refused with `Existing nftables tables were found; coexistence is
  not validated.` The Sentry table remained absent. The user disabled UFW and
  stopped the rollback timer. This validates fail-closed handling of the
  active UFW ruleset without replacing or flushing it.
- Firewalld, Docker-created rules, and public IPv6 behavior remain untested.

## 2026-12-30 — Check IPv6 underlay availability in the client VM

- With VPN and firewalls off, the client had an IPv6 default route via
  `fe80::2` on `enp0s8`, but `curl -6 --interface enp0s8` to
  `api64.ipify.org:443` failed immediately with a connection error.
- This does not show that Sentry blocks IPv6. Public IPv6 egress was not
  established before enabling Sentry, so the client VM cannot currently run a
  meaningful IPv6 leak/block comparison. Firewalld and Docker services were
  also inactive. Their coexistence checks need a VM where those managers are
  installed and can be safely enabled for a bounded test.
# 2026-12-31 — Add additive firewall coexistence and owner-labeled repair

- Changed the Sentry ownership comment to key/value fields identifying the
  `SoftEtherVPN-GUI` project, the Sentry component, and a random instance ID.
  Existing journal-backed labels and the earlier Sentry comment remain
  recognized for compatibility.
- The firewall preflight no longer rejects unrelated nftables tables or
  iptables rules. It inspects those layers and leaves them untouched. Active
  UFW and firewalld remain refused. An existing unjournaled table at the
  reserved `inet softether_sentry` name is still refused.
- Repair now supports fresh apply after a preflight failure, restoration of a
  journaled missing table, and removal of all orphaned `inet` tables carrying
  the exact project owner label before one verified apply. It does not remove
  unmarked tables.
- The confirmation explains that forwarded traffic may be blocked for VMs and
  containers. Automated firewall, manager, and dashboard checks pass. A live
  VM coexistence retest remains necessary before claiming compatibility.

## 2026-12-31 — Repair managed Sentry socket group ownership

- The launcher now checks the effective systemd service group and runtime
  directory group before starting the GUI.
- If either is wrong, it offers to install a narrowly scoped systemd drop-in
  setting `Group=softether-sentry`, reload systemd, and restart Sentry. The
  service then creates the runtime directory and control socket for the group
  the GUI is authorized to use.
- Added a unit test for the required group override. This addresses the
  observed `root:root` runtime directory after the source update. Live
  confirmation is still pending.

## 2026-12-31 — Remove unsupported Sentry ownership changes

- The service journal identified the real startup failure. The hardened unit
  does not grant `CAP_CHOWN`, but Sentry startup called `os.chown` on its
  systemd-managed state directory, causing repeated service failures before
  socket creation.
- Removed those calls. Sentry now verifies the runtime directory's group and
  the socket's owner/group, while systemd creates them with the configured
  group. The state directory remains systemd-owned.
- Added a three-start-per-minute systemd limit and made the launcher clear a
  stale failed-start limit before one authorized restart. The protocol marker
  advances to 22 so the launcher installs the corrected service code.
- The next run confirmed the socket directory and socket permissions were
  correct, but the launcher's first API check raced Sentry's socket creation.
  The launcher now retries readiness for up to ten seconds before presenting
  service diagnostics.

## 2026-12-31 — Scope relay access and inspect nft JSON structure

- Added `meta skuid 0` to the connected firewall's relay TCP and UDP output
  exceptions. Ordinary-user sockets can no longer use the direct relay
  allowance. This matches the root UID, which includes all root-owned
  processes and is not a per-process identity check.
- Added structural checks over `nft --json list table` output for the owned
  table, three hooked drop-policy chains, expected rule counts, and root UID
  matches on both relay rules. Existing normalized text fingerprint checking
  remains in place to compare the complete rules with the generated policy.
- Added representative synthetic JSON fixtures with and without handle fields
  and with different version metadata. They are not captures from Mint or
  Debian. Tests verify equivalent structural digests and reject altered chain
  policy or missing root UID matches.
- Updated the relay-interface check script and Sentry/roadmap documentation.
  Verification: 418 tests passed, 2 skipped, and 4 subtests passed; Ruff,
  mypy, shell syntax, and `git diff --check` passed. A local `nft --check`
  attempt could not initialize netlink in this environment, so policy syntax
  and behavior still need the client-VM check.

## 2026-12-31 — Add managed shutdown cleanup and detect stale installed modules

- Added **Shutdown & Clean Up** to the safety card and **Shutdown VPN & Sentry**
  to the Application menu. The window close button uses the same confirmed
  flow. Sentry disconnects the app-managed VPN, restores its journaled
  address/routes/DNS, stops the SoftEther Client service, removes all firewall
  tables carrying the exact Sentry project ownership label, then the GUI stops
  Sentry and exits.
- Shutdown preserves unmarked firewall tables and unrelated services. If
  Sentry cannot verify network restoration, it keeps the firewall active and
  returns the completed and failed steps instead of claiming a clean reset.
- Changed `run_gui.sh` to compare all Sentry Python modules in the checkout
  with the installed service files. A same-protocol source fix now triggers the
  existing update confirmation and full module installation.
- Added request-validation and safety-card tests, translated the new visible
  controls into Japanese, and updated the user and Sentry documentation.
- Verification passed: 414 tests, 2 skipped, and 4 subtests; Ruff, targeted
  mypy, shell syntax, translation compilation, and `git diff --check` passed.
  The live shutdown path is recorded below.

## 2026-12-31 — Add About, license, and GitHub release checks

- Added an **About** menu with project information, an independent GUI
  development credit, and a read-only display of the repository's Apache
  License 2.0. Verified the repository's `LICENSE` file. The project's
  official history attributes the VPN's origins to Daiyuu Nobori's research
  at the University of Tsukuba. The UI does not call him a professor because
  that title was not verified from the official project source reviewed.
- Added a background check for latest release metadata from the official
  SoftEtherVPN repository and the `chronomicron/SoftEtherVPN` development
  fork. It provides clickable GitHub release links and does not install files
  or change the SoftEther Client or Sentry installation.
- Automatic updates remain deferred until verified release artifacts and a
  user-confirmed, rollback-capable installation flow are available.

## 2026-12-31 — Add localized hover guidance

- Added concise hover explanations for the primary menus, VPN and service
  controls, firewall actions, server catalog controls and column headers,
  favorite fields, and activity-log actions.
- Added the tooltip strings to Qt Linguist extraction and completed their
  Japanese translations. French remains a partial catalog with English
  fallback.
- Verification passed: 417 tests, 2 skipped, and 4 subtests; Ruff, configured
  mypy, shell syntax, and `git diff --check` passed.

## 2026-12-31 — Validate root-scoped relay allowances in the client VM

- Confirmed both `vpnclient` processes ran as UID 0, the active Sentry table
  contained the TCP/UDP `meta skuid 0` rules, and the rendered policy passed
  the read-only nft syntax check.
- During the active firewall session to `219.100.37.118:443`, HTTPS egress
  succeeded with public address `219.100.37.240`. A regular-user direct HTTPS
  attempt to the relay timed out. In-guest `enp0s8` capture showed the live
  TCP relay and bidirectional UDP acceleration on negotiated port 40003. The
  direct-user probe was not observed leaving the interface.
- The host capture helper could not see the active VirtualBox guest and
  reported it as powered off. Capturing inside the client VM worked. One live
  run passed; repeating it for repeatability is optional. This does not prove
  that UID 0 uniquely identifies `vpnclient` or validate other root processes.

## 2026-12-31 — Validate coexistence with an unrelated empty nftables table

- With the VPN, DHCP, routes, and DNS active and Sentry firewall initially
  inactive, the client-VM script created its empty probe table under a
  five-minute rollback timer.
- Sentry Enable succeeded alongside the probe table. Release removed only the
  Sentry table, the probe table remained present, and the script removed it
  and stopped its timer. All script checks passed.
- This validates preservation of an unrelated empty table. It does not test
  active foreign chains, firewalld, Docker, or other firewall managers.

## 2026-12-31 — Validate managed shutdown cleanup in the client VM

- After the GUI's confirmed **Shutdown VPN & Sentry** action, the client VM
  reported Sentry inactive, no `vpnclient` process, and no
  `inet softether_sentry` table.
- Both original default routes were present again (`enp0s8` metric 101 and
  `enp0s9` metric 102). No `softether-fw-*` rollback timer remained.
- The clean shutdown path passed. Failure-injection behavior for route/DNS
  restoration remains untested.

## 2026-12-31 — Validate installed-Sentry T1 renewal with firewall active

- The client VM began the live renewal test with a 3600-second lease,
  `vpn_vpngate` active, routes and DNS active, and the Sentry firewall active.
- Sentry reported `Lease renewed; lifetime is 3600 seconds`. DHCP and the
  `10.240.199.36/16` address, routes, DNS, and firewall all remained active.
  The event arrived about 15 minutes after test start because the lease was
  already partway through its lifetime.
- This validates one natural T1 renewal through the installed Sentry loop
  while the firewall is active. Installed-service T2/rebind and expiry
  coverage remain open.

## 2026-12-31 — Add safety-card descriptions and improve checkbox contrast

- Added translated hover descriptions to VPN Protection, Sentry Service,
  SoftEther VPN Client, and Firewall card headings. Existing Start, Stop,
  Enable, Repair, Release, Shutdown & Clean Up, and automatic-firewall
  controls retain their action-specific tooltips.
- Changed the automatic-firewall checkbox text to a light color against the
  dark-blue safety card. Added the four new card descriptions to French and
  Japanese catalogs.
- Verification: 418 tests passed, 2 skipped, and 4 subtests passed. Ruff passed
  for changed Python files and `git diff --check` passed. Mypy reported 69
  typing issues across GUI modules, including existing widget-union and
  unrelated main-window errors. No typing errors were addressed in this UI
  description/color change.
