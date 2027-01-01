# SoftEther VPN Sentry — Linux design

This document describes the planned installed Sentry service and its security
boundary. The source includes a system-service entry point and systemd unit
template. A manual development install has passed one live DHCP address
acquisition on the user's host, but the service is not packaged and its full
lifecycle and target-distribution behavior remain unvalidated. Source now
contains journaled IPv4 route and systemd-resolved DNS stages. A manual host
install confirmed route selection, VPN-link DNS configuration, changed public
IPv4 egress, and Radiko playback. The latest route-path verification was
installed and passed during a normal connection. Missing-link DNS recovery has
fake-runner tests but has not been triggered live. Failure injection, resolver
DNS leak/failure verification and target-system behavior remain unverified.
The opt-in connected-state firewall passed an initial client-VM test, while
boot lockdown and IPv6 routing/blocking remain unimplemented or unverified. A user-run
`resolvectl query example.com` returned via `vpn_vpngate`. When no system unit is installed, the GUI uses a
per-user process and private Unix socket. Current behavior is recorded in the
[Sentry README](../../linux-client-gui/sentry/README.md).

## Goals and boundaries

Sentry is the small, privileged Linux companion for the GUI. It supervises and
controls the existing SoftEther VPN Client (`vpnclient`) and owns the DHCP
adapter address plus IPv4 route and DNS operations. The source also contains
an opt-in connected-state firewall. It does not
implement the VPN protocol or replace SoftEther.

The GUI remains an unprivileged user application. It can request fixed actions
and display Sentry's structured status; Sentry independently validates requests
and is the authority for service, VPN, and protection state. A GUI crash or a
lost GUI connection must not stop Sentry, clear network state, or release a
firewall lock.

## Threat model

### Assets to protect

- The user's existing firewall policy and network configuration.
- The VPN endpoint route, VPN adapter address, future tunnel routes, and DNS
  settings that Sentry may change.
- The integrity of any Sentry-owned firewall rules and rollback journal.
- SoftEther account configuration and certificate pins.
- VPN credentials and logs, if custom password or certificate authentication is
  added later.

### Callers and risks

- **Authorized desktop user:** can ask Sentry to start/stop the VPN Client,
  connect/disconnect the app-managed profile, and later enable or release
  protection. This is an intentional capability granted by installation.
- **Other local users:** must not be able to call Sentry or alter its state,
  socket, journal, pin store, or firewall table unless explicitly authorized.
- **Compromised GUI or same-user process:** can send malformed or repeated
  requests and can use every action granted to that desktop account. Sentry
  must validate all fields, serialize state-changing operations, enforce
  timeouts, use fixed executable paths and fixed verbs, and never accept shell
  text or arbitrary command arguments.
- **Untrusted VPN Gate relay:** controls DHCP and other remote network data and
  may observe or log traffic. Treat all relay-provided addresses and options as
  untrusted. Keep encryption and SoftEther certificate verification enabled;
  first-use pinning is trust-on-first-use and does not authenticate the first
  certificate independently.
- **Sentry or host failure:** systemd restart, Sentry crash, `vpnclient` exit,
  suspend/resume, link loss, and reboot can interrupt an operation. The service
  must reconcile persisted state before claiming protection or removing any
  restriction.

### Existing SoftEther management exposure

The current prototype calls the local SoftEther management interface through
`vpncmd`. The SoftEther Client service is a separate local daemon, and its
management access must be reviewed before this GUI is installed for multiple
users. In particular, determine whether the installed client requires a
management password and whether local users can currently change accounts
without Sentry. A privileged Sentry does not by itself prevent a user from
bypassing it if `vpncmd` remains directly usable without authentication.

Before release, choose and verify a supported way to protect the SoftEther
Client management interface. Preferred direction: configure a strong
management password owned by root and available only to Sentry, if the existing
SoftEther client supports this safely. Do not put it in the GUI, user INI,
command-line arguments, debug output, or an ordinary readable file. If the
client cannot provide this boundary, document that Sentry coordinates the
client but cannot enforce exclusive control over local account changes.

The checked SoftEther source defines `PasswordSet [password]` with an
interactive prompt when the argument is omitted. Passing a password as that
optional argument would expose it in the `vpncmd` process command line. The
authorized experiment must therefore test a prompt-based or otherwise protected
handoff, confirm unauthorized management is rejected, and verify rollback from
a protected copy of the current client configuration before the root service
uses this mechanism.

## Privilege and one-time setup

### User requirement

The normal user flow must not ask for an administrator password every time
Sentry starts or every time the user presses the SoftEther service Start/Stop
buttons. Systemd starts and supervises Sentry as a system service. An
administrator authenticates during installation or initial setup to install
the service and grant the selected desktop user permission to call its fixed
API. That permission is persistent across logins and reboots.

The administrator password is entered only into the operating system's normal
package or authorization prompt. Sentry and the GUI never collect, save, replay,
or log it. Package managers may handle the one elevated installation session;
package scripts must not store credentials or launch an interactive prompt that
cannot be serviced by the package manager. Adding the user to a group may
require logging out and back in before the permission takes effect.

### Recommended installed model

- Run `softether-sentry.service` as a root-owned system service under systemd.
- Expose a versioned, group-restricted Unix socket below a root-owned `/run`
  directory with mode `0660` and a dedicated `softether-sentry` group. Grant
  access during install/setup; support multiple authorized local users through
  group membership, without inspecting or changing another user's session.
- Verify Unix-socket peer credentials and authorize each caller UID in
  Sentry. Filesystem permissions and peer credentials are both required;
  neither replaces request validation. Consider system D-Bus only if
  per-action Polkit authorization or desktop-session discovery becomes a
  concrete requirement.
- Do not use broad passwordless sudo rules, run the GUI as root, or ask the
  user to type a password each time a service action is requested.
- Keep systemd restart/supervision independent of the GUI process. The service
  should be enabled for boot so the API is available without a GUI-triggered
  authentication prompt. This alone must not enable VPN routing or lockdown.

The development preview's per-user `pkexec` calls are temporary. They are
expected to prompt and do not meet the installed-product experience above. The
draft unit assumes a package installs the application under
`/usr/lib/softether-gui` and creates the `softether-sentry` group. The agreed
first package is one `amd64` Debian package containing the GUI with bundled
Python/PySide runtime, Sentry, and the SoftEther Client components. Exact build
staging paths and the one-time user authorization flow remain to be implemented.

## GUI-to-Sentry API

The installed API should initially use a versioned newline-framed JSON Unix
socket with structured arguments and results. This matches the already-tested
protocol and avoids adding a D-Bus stack to the service. The current per-user
socket is still a development protocol, not the installed security boundary.

Initial fixed methods:

| Method | Purpose and validation |
| --- | --- |
| `GetStatus` | Return Sentry, SoftEther service, profile, adapter, and protection states with timestamps and explicit unknown/error states. |
| `StartClient` / `StopClient` | Start or stop only the existing SoftEther VPN Client service. Report an already-running/stopped result as success; do not kill unrelated SoftEther services. |
| `ConnectVpnGate` | Accept a validated IPv4 endpoint, port, approved fingerprint, and fixed VPN Gate defaults. Never accept a command, executable, profile path, or arbitrary SoftEther command. |
| `DisconnectVpnGate` | Disconnect only the app-managed profile and clean only state owned by this app. |
| Development-only VM lab debug actions | The current prototype can connect/disconnect only the pre-created `lab-ipv6` account after checking its fixed `192.168.77.1:443`, `IPV6LAB`, and `lab6` settings. These actions do not configure network state and are not a production management API. |
| `TrustVpnGateCertificate` | Record an explicit user's first-use approval for the exact endpoint and fingerprint after validation. |
| `EnableConnectedFirewall` / `ReleaseConnectedFirewall` | Enable only after Sentry verifies the live VPN path. Release must be explicit and remove only Sentry-owned rules. |

Every method must have request bounds, type/range validation, a timeout, a
structured result code, and tests for success, failure, malformed input,
authorization failure, and concurrent actions. Passwords must never appear in
method arguments that are logged, process arguments, or debug output. If
password-based profiles are implemented, use the desktop secret store and a
reviewed secret handoff to Sentry.

The GUI treats Sentry as the source of truth, reconciles its view after service
restart or reconnection, and labels stale status as unknown. Loss of the GUI
heartbeat is an event for Sentry to report; it must not by itself release a
lock. Sentry must continue its own health checks and protection policy.

The GUI's terminal-style activity log records meaningful state transitions and
Sentry/service changes once, with timestamps. Debug mode adds transition source,
request/result context, and other non-secret details; unchanged heartbeat polls
must not flood the log. Both routine and debug output must redact credentials,
authentication payloads, and secret material. Avoid logging raw DHCP-provided
options beyond the fields explicitly needed for diagnosis.

## SoftEther operations

Use the existing Linux `vpnclient` service. Keep the prototype on a fixed,
validated `vpncmd` command set while behavior is being learned. Prefer the
existing SoftEther client-management API in `src/Cedar/Client.h` for the
installed service if it provides the needed operations and lifecycle. This
avoids parsing localized terminal output and gives Sentry structured results;
it does not require rewriting the VPN engine.

Service start/stop and VPN account connect/disconnect are distinct operations.
Starting the client service must not silently stop unrelated SoftEther services
or connect an account. A VPN session being established is not proof that the
adapter has an address, routes use the tunnel, DNS is private, or traffic is
protected. Report those states separately.

The app-managed VPN Gate profile is explicitly configured with zero automatic
retries and startup connection disabled before each connection attempt. This
keeps a failed connection from silently retrying after the GUI has reported
failure, and prevents that profile from connecting automatically at boot.

## State, files, and ownership

| Data | Planned location and owner | Policy |
| --- | --- | --- |
| Sentry executable and socket group policy | System package paths, root-owned | Read-only to ordinary users. Fixed absolute paths in service configuration. |
| Runtime socket | systemd runtime under `/run` | Created by the service below a root-owned directory; mode `0660`, dedicated group, removed automatically when the service stops. |
| Network-change journal | `/var/lib/softether-sentry/`, root-owned, mode `0700` | Records only changes Sentry made, such as interface/address, relay route, tunnel routes, DNS state, and firewall table identifier. Write atomically before/after operations as designed. |
| Certificate pin store | Root-owned Sentry state, mode `0600` or stricter | GUI can request an explicit trust decision but cannot edit the store directly. Pin is keyed by authorized user UID, endpoint, and port, and stores the fingerprint and approval time. |
| Logs | systemd journal | Structured, bounded, and redacted. Never log passwords, secret material, full authentication payloads, or user traffic contents. |
| User preferences and favorites | Per-user XDG config/data paths | GUI-owned; never used as authority for privileged Sentry state. |

The journal is a recovery record, not a source of permission to make broad
changes. For every network change, write a versioned intent record atomically,
flush it to disk, perform the exact operation, verify the result, and atomically
mark the entry complete. Recovery must be idempotent: repeating undo after a
crash or partial cleanup has the same result as undoing once. On startup,
Sentry validates journal version, ownership, paths, interface, and rule
identifiers before acting. It removes or restores only entries it can prove it
created. If the record is corrupt or ownership is wrong, it reports an
uncertain state and does not flush global routes or firewall rules.

## systemd service hardening

The installed service should use a dedicated unit with restart-on-failure,
controlled shutdown, and only the privileges needed for enabled features.
Review hardening settings such as `NoNewPrivileges`, `ProtectSystem`,
`ProtectHome`, `PrivateTmp`, `ProtectKernelTunables`, `ProtectControlGroups`,
`RestrictSUIDSGID`, `LockPersonality`, syscall filtering, and capability bounds.
The final settings depend on the selected DHCP and firewall backends. Grant
`CAP_NET_ADMIN` only when Sentry owns interface/routes/firewall work; grant
`CAP_NET_RAW` only if a chosen DHCP or probe implementation needs it. Use fixed
absolute paths and timeouts for all child processes. Do not assume sandboxing
options are compatible without exercising them on target distributions.
The current unit template supplies a restricted explicit `PATH` containing
`/usr/local/vpnclient`, `/usr/local/sbin`, `/usr/local/bin`, `/usr/sbin`, and
`/usr/bin`, so Sentry's SoftEther tool lookup can find the existing Linux
client installation without inheriting an interactive shell environment.

## Firewall and network stages

Network ownership is being added in separately journaled stages. The live
validation gate remains closed until failure, tunnel-loss, service restart,
and full recovery have been exercised in a disposable environment. A temporary
connected-state apply and explicit cleanup have been checked in the client VM.

1. The built-in DHCP packet codec, exchange, address journal, lease lifecycle,
   and fuzz-style decoder checks are implemented. Live probes on two relays
   confirmed interface-bound Discover/Offer, full ACK/Release, address
   apply/release, and immediate renewal. Timed T1/T2 behavior, rebind, unclean
   expiry, and installed-service capability checks remain open. DHCP option 3
   and option 6 are parsed and validated as untrusted gateway and DNS data.
2. `DhcpNetworkSession` now supports a `SystemNetworkConfigurator`. In managed
   Sentry source, it adds a physical relay `/32` route first, then two IPv4
   `/1` routes through the validated VPN gateway, and configures the VPN link's
   DNS servers plus `~.` routing through systemd-resolved. Each stage has an
   atomic root-owned journal. The exact original default route is not replaced.
   Existing exact route collisions are refused, and rollback removes only
   routes still matching the Sentry marker and journal.
3. Disconnect restores DNS and removes the exact Sentry-owned routes. On
   tunnel loss, route/DNS journals are retained so the system does not silently
   fall back to direct IPv4. An orderly Sentry service shutdown now runs the
   managed reset path, disconnects and stops the app-managed VPN client,
   restores journaled network settings, and removes project-labeled firewall
   tables. If restoration cannot be verified, the firewall remains in place
   and the service logs the incomplete cleanup. Switching servers while a
   managed route guard is active is refused until cleanup succeeds.
   The source has isolated fake-runner coverage, and the installed route-path
   check passed during a normal host connection. Explicit disconnect restored
   the route and DNS state and removed the adapter IPv4 address on the host.
   Failure injection and missing-link recovery still need isolated and host
   validation.
   For controlled lab runs, the managed service accepts the root-owned unit
   environment variable `SOFTETHER_SENTRY_DISABLE_ROUTE_DNS=1`. It disables
   only Sentry's IPv4 route and VPN-link DNS configurator while leaving the
   DHCP lease/address lifecycle enabled. The default is enabled, preserving
   current behavior. This switch is a development test aid, not a protection
   setting or user-facing preference.
4. The managed Sentry source now provides an opt-in connected-state local
   input/output firewall. It verifies the active lease, account, relay,
   route/DNS journals, and route lookups before applying a root-owned nftables
   table. The existing preflight refuses known conflicting firewall state.
   The GUI can request Enable or Release, and the initial action path passed a
   client-VM tests, including fail-closed refusal when an unrelated empty
   nftables table exists and a tunnel-loss capture for one IPv4 destination.
   Coexistence with active firewall managers and broader failure behavior
   remain to be validated. IPv6 is not tunnel-routed, although direct local
   egress is dropped while this policy is active. Egress is not independently
   verified by Sentry, forwarded traffic is dropped, and no boot-time policy
   is installed. Do not describe this increment as boot lockdown.
5. Future boot lockdown remains a separate opt-in whole-computer mode
   named **Lock internet until VPN**, off by default. It affects every local
   user and service. Its firewall policy must load before normal interface
   setup, using `network-pre.target` or an equivalent early-boot mechanism. If
   Sentry cannot establish the configured locked state, it must not claim
   protection or allow ordinary egress. Detect supported firewall managers and
   refuse lockdown when safe coexistence is uncertain. Use a clearly named
   Sentry-owned nftables table, never flush existing rules, and test in a VM or
   network namespace.

The connected-state firewall slice renders a separately named
`inet softether_sentry` table with default-drop input/output chains and narrow
allowances for loopback, the active VPN interface, the selected relay endpoint,
and physical DHCP. The manager applies it only after the checks described
above and only after known-firewall preflight and `nft --check` pass. The user
manually validated the generated syntax and tested the rendered policy in the
client VM with an independent five-minute rollback.
With no existing nftables tables and UFW inactive, tunneled public egress
succeeded and an underlay-bound request was blocked. The user then deleted the
test table and stopped the rollback timer. In a later temporary run, Sentry
disconnect restored NAT routing and cleared VPN DNS while the table blocked
public egress. The first snapshot still showed the VPN address, but a later
snapshot after the rollback timer expired showed no IPv4 address. In a later
four-stage test, the user disconnected while the temporary table was active.
The GUI reported lease release/address removal and route/DNS restoration, and
the post-disconnect snapshot confirmed no VPN IPv4 address, no Sentry-owned
routes, and no VPN-link DNS scope. Public egress remained blocked until the
table was removed, then resumed through the underlay. The post-disconnect
public request timed out during DNS resolution, so direct numeric-IP blocking
in that state has not been independently checked. This does not establish
coexistence with active firewall managers or boot. Source tests now simulate
Sentry interruption before and after nft apply. On service startup, Sentry
inspects the root-owned firewall journal and promotes an interrupted apply
only when the live table marker and complete rule fingerprint match. A
client-VM SIGKILL/restart check passed: the table survived the Sentry process
kill and systemd restart, with direct underlay traffic still blocked. After
restart the SoftEther Client service was already stopped, so the user used
Stop instead of GUI Disconnect. Route/DNS state was restored, then Release
removed the table and direct egress resumed. A normal GUI Disconnect test
with the VPN Client running also passed: the tunnel address, Sentry routes,
and VPN DNS were removed while the table continued blocking direct egress.
Release removed the table, and a numeric-IP request then returned HTTP 301. A
separate client-VM test left the policy table in place for five minutes; the
systemd rollback service ran successfully, deleted the table, and VPN egress
continued afterward. This validates that temporary test timer on that VM. The
policy does not permit catalog fetching and does not cover
boot-time lockdown. Any future apply path still needs explicit ownership,
coexistence, failure, and recovery behavior.

A separate read-only development preflight now refuses to proceed if it finds
an nftables table, active or unrecognized UFW/firewalld state, iptables rules
or restrictive policies, or an inspection error. Unit tests cover those
refusals, and a development CLI can run the check in the client VM. This
preflight passed there with nftables empty, UFW/firewalld inactive, and no
IPv4/IPv6 iptables rules. It is not integrated with Sentry and does not prove
compatibility with every firewall implementation or host policy.

An isolated `FirewallTableManager` prototype now composes that preflight with
syntax checking, a root-side write-ahead journal, post-apply verification of a
per-application unique table marker and a canonical fingerprint of the
effective live rules, read-only recovery inspection, and explicit deletion of
only the named Sentry table. Its read-only status method reports active only
when the root-owned journal, live table marker, and live rule fingerprint
agree. Missing, foreign, modified, malformed, legacy-unfingerprinted, or
uninspectable state is reported as unknown. Release remains available when
the journal and ownership marker match, so an altered owned table can still
be explicitly removed. The legacy journal format is not promoted to active
without a live-rule fingerprint.
The managed Sentry service reports the table status and exposes fixed
apply/release actions to the GUI. Preview mode reports that firewall status is
not managed, and inactive status does not assess other firewall rules. The
updated installed service reported an inactive Sentry table in the client VM
while a VPN connection was active. The GUI Enable and Release action path then
passed an initial client-VM test. Broader failure and coexistence behavior
remains to be validated. The connected policy now drops forwarded traffic,
which can interrupt network sharing, containers, and routed virtual machines.
The manager does not provide startup ordering or a catalog bootstrap
exception. It must not be treated as boot-time protection.

When startup lockdown is enabled, it must be loaded before network interface
configuration. While locked, permit only essential physical-link setup, the
explicit VPN Gate catalog DNS/HTTPS fetch, and the selected VPN relay's
connection traffic. The catalog fetch is a direct internet exception: VPN Gate
can see the user's public IP during that request. The selected relay also sees
the source IP. After Sentry independently verifies the tunnel, address, routes,
DNS, IPv6 policy, and egress, ordinary application traffic may use the VPN path.

If connection or verification fails, Sentry keeps the whole computer locked
until the user reconnects or explicitly releases protection. Tunnel, GUI,
service, and `vpnclient` loss must never silently restore ordinary internet.
Reboot, crash recovery, suspend/resume, and a restart of `vpnclient` must each
have a specified and tested outcome before the feature is described as a kill
switch. Provide a documented administrator recovery path for a failed startup
or an intentional release. Multi-hop VPN is a separate future idea and is not
part of the initial lockdown implementation.

## Install, upgrade, and uninstall

The planned packages are `softether-gui` and `softether-sentry`, with the GUI
depending on the existing SoftEther VPN Client package or a supported bundled
client component. Debian/Ubuntu packaging is the first target.

At install/setup, the administrator authorizes the package operation once and
chooses the local users who can control Sentry. Installation creates the
dedicated group and socket-directory policy, installs the systemd units, and
enables Sentry. It does not connect to a VPN or enable lockdown. After setup,
normal application
launch, status refresh, SoftEther service Start/Stop, and VPN Connect/Disconnect
use the authorized API without repeated administrator password prompts.

Upgrades preserve validated Sentry-owned state and migrate journals explicitly.
An incompatible journal must not be guessed at. Uninstall stops and disables
Sentry, removes only package-owned unit/policy files, and handles its own
firewall table or routes only when their ownership is positively identified.
Never flush user firewall policy. Ask before deleting retained pins or
diagnostic state when preservation is safer. Removing the Sentry group must
not remove unrelated users or files.

## Decisions and release gates

### Accepted decisions

- **Installed transport:** group-restricted Unix socket under `/run`, with
  `SO_PEERCRED`, per-request UID authorization, strict versioned messages, and
  fixed methods. Move to D-Bus only if a concrete need for per-action Polkit
  authorization appears.
- **Installed privilege model:** root-owned systemd service, auto-started and
  supervised; one administrator authorization during installation/setup grants
  the selected user persistent access to fixed methods. No repeated password
  prompt for routine actions; no stored administrator password.
- **Network privilege:** the managed service source now owns DHCP address,
  IPv4 route, and per-link DNS stages with separate journals. Route/DNS use is
  not host-validated yet. Keep it behind the managed system socket, test it in
  an isolated environment, and retain the route/DNS guard after tunnel loss.
  A retained journal alone does not prove that kernel routes still exist.
  Sentry status verifies journaled routes after unexpected tunnel loss and
  reports routing as unknown if they are absent or cannot be inspected. The
  client-VM test found that SoftEther can remove protocol-200 routes while the
  DNS settings and Sentry journal remain. The client-VM retest confirmed that
  status reports the missing routes and warns that direct traffic may use the
  underlay unless the connected firewall is active. The firewall remained
  active through tunnel loss and was explicitly released after service Stop.
  Connected-state firewall actions use this same managed service boundary.
- **Firewall:** the managed Sentry source now exposes fixed connected-state
  Enable and Release actions. Enable derives interfaces and relay details from
  Sentry-owned live state, verifies the SoftEther account and route paths, then
  uses the existing known-firewall preflight, `nft --check`, root-owned journal,
  and table ownership marker. Release removes only the exact journaled,
  Sentry-owned table. The GUI warns that the local input/output policy affects
  the whole computer. The first GUI-to-service VM test confirmed tunnel egress,
  blocked underlay-bound egress, and explicit Release. Disconnect-while-active
  cleanup has also been observed. Disconnect retains the table after route/DNS
  cleanup, and the dashboard reports that traffic stays blocked until Release.
  The policy now drops forwarded traffic. This can interrupt network sharing,
  containers, and routed virtual machines. The client VM's isolated namespace
  test confirmed forwarding works before Enable, is blocked while active, and
  works again after Release. Source recovery tests cover interruption before
  and after nft apply. Startup verifies the journal and promotes only an exact
  matching owned table. The client-VM Sentry SIGKILL/restart test passed, with
  Stop used after restart because Disconnect was unavailable while the
  SoftEther Client was stopped. This does not install rules at boot or provide a catalog bootstrap
  path. Existing firewall-manager coexistence beyond the known preflight
  remains unverified.
- **Credential storage:** no password-authenticated profiles in the first
  network milestone. Later use the desktop Secret Service and a protected
  Sentry handoff.
- **DHCP:** small built-in DHCPv4 client in installed Sentry, only on the
  correlated SoftEther adapter. Validate address, mask, lifetime, gateway,
  and DNS values. Ignore classless DHCP routes; routes are planned from the
  validated gateway and exact interface by Sentry's route owner.
- **Pins:** store trust-on-first-use pins per authorized Linux user in
  root-owned state keyed by peer UID, so users do not silently share trust
  decisions.
- **VPN Client lifecycle:** the Linux source currently documents direct
  `vpnclient start/stop` commands and does not install a systemd unit. The
  product package will provide a dedicated `softether-vpnclient.service` for
  the existing binary; Sentry will call that fixed unit through systemd rather
  than spawn or stop arbitrary processes. The package-owned unit still needs
  implementation and target-distribution validation.

### Accepted decision

- **DHCP backend:** use a small DHCPv4 client inside the installed Sentry,
  rather than depending on ISC `dhclient`. It must bind to the correlated
  SoftEther adapter, accept only validated address/mask/lifetime/server fields,
  ignore DHCP route options, use validated gateway/DNS fields through separate
  Sentry-owned managers, and own renewal, release, and crash cleanup. The manual UDP/68 experiment received a valid Offer at the
  interface capture but did not deliver it to the probe and selected the
  physical LAN address as its Discover source. A first `AF_PACKET` datagram
  attempt produced no packets in simultaneous captures. The current transport
  uses an interface-bound `AF_PACKET` raw socket to send the full Ethernet,
  IPv4, and UDP frame with source `0.0.0.0`, plus a separate cooked packet
  socket for receive. A live capture confirms Discover egress, matching Offer
  arrival, and no DHCP packets on the physical interface. The offer-only probe
  now parses the reply after correcting a double byte-order conversion in the
  AF_PACKET address tuple. An opt-in manual full-exchange mode was live-tested
  on two relays, including address apply, immediate renewal, DHCP release, and
  exact local address cleanup; the default route and DNS were untouched.
  `DhcpNetworkSession` composes the client, address manager, and lifecycle as a
  service-owned boundary. The current development monitor remains unprivileged,
  so this component is not integrated there; integration belongs in the
  installed privileged Sentry.

### Unresolved decisions

- Confirm the SoftEther Client management-password capability and how to
  prevent local bypass of Sentry without disrupting existing users.
- Define the exact socket-directory ownership/mode, group name, and peer-UID
  authorization behavior for multiple desktop users during package design.
- Define how the GUI receives an explicit trust prompt result in the fixed
  socket API; the service, not the GUI, records the accepted pin.
- Define exact boot-time firewall loading, persistence, and recovery behavior
  for stale or partially applied state, including a documented administrator
  emergency release.
- Define the limited bootstrap policy for physical DHCP/link setup, catalog DNS
  and HTTPS, and the selected relay, including how changing catalog IPs are
  handled safely.
- State clearly in setup and the GUI that startup lockdown affects the whole
  computer, all users, and system services, and remains blocked after a failed
  VPN attempt until explicit release.
- Define supported firewall manager combinations and behavior when detection
  is ambiguous.

### Required before “protected” status

- Independent tests for API validation, authorization, service restart,
  crashes, malformed/stale state, rollback, and concurrent requests.
- Route and DNS verification, IPv4/IPv6 egress checks, and leak tests in a VM
  or network namespace.
- Demonstrated coexistence with supported firewall managers without modifying
  their existing rules.
- Review by someone other than the implementation author before calling the
  kill-switch behavior protective.
