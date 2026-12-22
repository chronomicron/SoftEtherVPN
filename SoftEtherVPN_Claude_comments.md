# SoftEtherVPN Linux GUI — Claude's review comments

Scope reviewed: branch `codex/linux-client-gui` of `chronomicron/SoftEtherVPN` (3 commits on top of upstream `b930bfa`). The diff is 13 files, 3,003 added lines, and **zero changes to upstream `src/`**. That is a good property: the GUI is a pure companion and merging upstream stays trivial.

Files read in full: `sentry/monitor.py`, `sentry/client.py`, `sentry/protocol.py`, `main.py`, and all docs. Nothing was executed (no vpnclient/VPN Gate access here), so the connection diagnosis in section 3 is reasoned from the code, not observed. Everything below is a proposal for discussion; no files were modified.

---

## 1. General impression

**What is good**

- **Honest wording.** "Connected, routing unverified", "Listed · not connection tested", TOFU described as TOFU, "this is not a kill switch". This discipline is rare and is the right foundation for a security-flavored product. Keep it.
- **Sentry's request validation is careful.** Newline-framed JSON, 4 KiB cap, exact field whitelist, `type(port) is not int` (which also rejects JSON booleans), IPv4 normalization via `ipaddress`, fingerprint regex, peer-UID check. No request field ever becomes part of a command line without validation.
- **Fail-closed certificate pinning.** The fingerprint is fetched by Sentry in a separate probe, but the pin is then enforced by SoftEther itself (`AccountServerCertSet` + `AccountServerCertEnable`). If a relay shows a different certificate to the real client, SoftEther rejects it. Good design.
- **Per-user data, versioned socket name, last-good catalog cache, `AccountDisconnect` only when active.** All sensible.
- **Docs are unusually good** and state the open decisions explicitly.

**What worries me most (summary; details below)**

1. **The code does not yet implement the architecture you described.** Today Sentry is an *unprivileged per-user Python process* that shells out to `pkexec` for each privileged action. It does not hold elevated credentials. That is a fine prototype bridge, but several current weaknesses come directly from that gap (section 2).
2. **Nothing configures the network after SoftEther connects.** There is no DHCP, address, route or DNS handling anywhere in the code (I grepped). On Linux, SoftEther's virtual adapter gets *no IP address by itself*. "Session established" therefore does not give you a working internet path. This is very likely the main reason connecting "doesn't work" (section 3).
3. **State is inferred by scraping `vpncmd` text**, polled by spawning 3 to 4 processes every 4 seconds. This works but is the fragile part of the system.
4. **`main.py` is a 1,669-line single class** mixing parsing, state, Qt widgets and dialog flow. It will become hard to change safely as soon as route/firewall states are added.

---

## 2. Architecture and methodology

### 2.1 Your intended model vs. the current one

Your intent: *Sentry = privileged background service that owns the remote connection and service control; GUI = what the user touches; user never touches Sentry directly.*

Current reality:

| | Intended | Current prototype |
|---|---|---|
| Sentry runs as | root (systemd service) | the **user**, spawned by the GUI via `Popen` |
| Privilege | held by Sentry | requested per action through `pkexec` (password prompt) |
| Lifetime | independent of GUI | started by GUI; survives it only by `start_new_session` |
| Socket | root-owned, group-restricted | `$XDG_RUNTIME_DIR/...sock`, mode 0600, same-UID only |
| Who can talk to it | only the GUI/group | any process of that user |

Two thoughts on "the user never directly touches Sentry":

- Technically the user's GUI *is* the user, so the real property you want is **"only the narrow fixed API is reachable, and Sentry never trusts what arrives."** Sentry already validates well; when it becomes root, treat every GUI message as hostile input. That includes `server_ip`, `approved_fingerprint`, and `port`.
- Once Sentry is root, trust decisions (pinned fingerprints) should live in a **Sentry-owned, root-writable store**, not the user's `settings.ini`. Today pins are in the user's INI (`trust/vpngate/<ip>`), so any process running as the user can pre-approve a certificate. Acceptable for TOFU on a prototype, not for the real design.

### 2.2 Privilege handling problems (matter now, not only later)

1. **`pkexec` is probably not needed for most operations.** The code already runs `NicList`, `AccountList`, and `AccountStatusGet` *unprivileged* against `localhost` and they work (your logs show status). `vpnclient` accepts local management connections from any local user by default. Account creation, pinning, connect and disconnect are the same RPC channel. Only *starting/stopping the daemon* needs root, because it creates the TAP device. Using `pkexec` for the whole `vpncmd` batch means:
   - an authentication prompt on every connect and every disconnect (`disconnect_vpngate` and the cert-rejected cleanup also call `_run_vpncmd` with `privileged=True` by default);
   - the **45 s batch timeout includes the time the human takes to type a password**. If the prompt sits for 45 s, the connect fails with "Timed out waiting for authorization";
   - `pkexec` resets the environment (so locale and PATH differ between privileged and unprivileged calls, see 2.4).
   I would test running the batch with no `pkexec` and only keep `pkexec` for `vpnclient start/stop` until the systemd service exists.
2. **Binaries are located through `shutil.which` in the user's PATH, then executed as root.** Fine for a dev checkout, but in the installed product Sentry must use fixed absolute paths (or better `systemctl start/stop softether-vpnclient.service`). Otherwise whoever controls PATH controls what root runs.
3. **The `/IN` script lives in `/tmp`** (`NamedTemporaryFile`, user-owned) and is later read by a root process. Same-user race/replace is possible between write and `pkexec` exec. Moot if (1) removes `pkexec`; if not, use a root-owned runtime dir.
4. **No lock around actions in Sentry.** The GUI refuses concurrent actions, but Sentry itself does not. Two clients (or a GUI bug) could interleave two `connect_vpngate` batches against the same profile. Add one `threading.Lock` around all state-changing actions.
5. **`_same_user()` falls back to `True`** when `SO_PEERCRED` is missing. OK on Linux, but make it fail closed.

### 2.3 Polling and heartbeat design

- Every 2 s the GUI sends a heartbeat; each call can trigger up to four `vpncmd` process spawns (cached 4 s). Process spawn + parse is heavy and slow compared with a single persistent RPC connection.
- The status lock is held during those spawns (up to ~12 s worst case at 3 s timeouts), while the GUI heartbeat times out at 8 s. A slow `vpncmd` can therefore make Sentry look "not responding" when it is merely busy. Also, `receive("get_status")` is called at the start of every action, so actions inherit that delay.
- The heartbeat is *recorded* but nothing *acts* on a lost GUI (`heartbeat_lost` is only reported). That is fine for now but is the core of the planned fail-closed behavior, so it is worth deciding early what "GUI lost" should do.
- Long-term, the better path (already in your docs): speak SoftEther's client RPC directly, either via the C management API in `src/Cedar/Client.h` or by a small helper, and have Sentry **push** state changes instead of being polled.

### 2.4 Parsing `vpncmd` text

- Detection relies on English phrases: "connection established", "trying to connect", "not connected", "connection to the server failed", etc. `vpncmd` output is localized by SoftEther's language selection, and `pkexec` strips the locale, so privileged and unprivileged output may even differ. Force `LC_ALL=C`/`LANG=C` for every call, and prefer **`vpncmd ... /CSV`** output, which is designed for machine parsing.
- `_certificate_rejected()` is `"cert" in text and any(trust|verif|valid)`. That is a broad substring test on free text and will false-positive on innocuous status text. Anchor it to specific known messages once you have captured real samples.
- The batch failure test (`error occurred|failed to|\bfailed\b|command not found`) scans the whole echo of the batch; a harmless line containing "failed" would abort a good connect. Check per-command result markers instead.
- **Capture and commit real `vpncmd` outputs as test fixtures** (connected, connecting, not connected, cert rejected, service down). Right now none of this parsing is tested.

### 2.5 GUI code (`main.py`)

- Split it. Suggested modules: `catalog.py` (Server, CSV/HTML parsing, fetch), `state.py` (one explicit connection state machine), `sentry_controller.py` (threads, request/response, queued actions), `widgets/` (dashboard, browser, details, log), `main.py` (wiring only). Today `_on_sentry_status`, `_on_sentry_action_result`, `_on_vpngate_action_result` all mutate widgets *and* decide logic.
- Replace the pile of flags (`_pending_service_action`, `_pending_connection_action`, `_pending_connection_server`, `_queued_connect_server`, `_connected_vpngate`, `_last_*_state`) with a single enum-based state (`SERVICE_STOPPED`, `IDLE`, `CONNECTING`, `CONNECTED_UNVERIFIED`, `DISCONNECTING`, later `ROUTED_VERIFIED`, `LOCKED`). This is what the safety dashboard actually needs and makes the future protection states addable without a rewrite.
- **Bug (small):** after "Start service and connect", the queued reconnect calls `_request_vpngate_connection(queued_server)` with **no port**. The listed SoftEther port is lost and Sentry falls back to probing 443/5555/992. Pass `port=server.softether_tcp_port or None` there.
- **Pin lifetime is awkward for VPN Gate.** Relays are volunteer machines with churning IPs and certificates. Pinning per IP yields frequent "certificate changed" warnings that are usually benign, which trains users to click through. Consider scoping the pin to the session, or to the (hostname, IP) pair with a clear "new relay" message, and reserving the strong warning for a relay you have used repeatedly.
- Sentry is launched with `stdout/stderr=DEVNULL`; if it crashes at startup you see only "not responding". Write its log to a file under the XDG state dir.
- Add `ruff`/`mypy` config and basic `pytest` for the parsers. The HTML port scraper in particular tolerates multiple markup shapes and deserves fixtures with real saved pages.

### 2.6 Catalog

- The port lookup scrapes `https://www.vpngate.net/en/`. That page shows a limited number of relays, so many CSV servers will have no port and fall back to the common ports. The UI already says "Not listed", which is honest. Make sure the connection details tell the user *which* ports are being tried.
- The page is HTML; keep treating it as untrusted input (you already validate IPv4 and port range, good).

---

## 3. Why connecting probably fails or "doesn't work"

I cannot reproduce it from here, so these are ranked by how well the code explains the symptom. Your debug log will settle it quickly (see the end of this section).

**A. The session connects but there is no IP/route/DNS (most likely, if "connected" appears but nothing works).**
SoftEther's Linux client creates a TAP adapter (`vpn_vpngate`) but does **not** configure it. Nothing in this repo runs DHCP, assigns an address, sets a default route, or points DNS at the tunnel. VPN Gate relays offer DHCP (typically 10.211.x.x), so the usual manual step is `dhclient vpn_vpngate` (or NetworkManager configuring that device), plus keeping a host route to the relay IP via the original gateway so the tunnel does not route into itself. Until this exists, the app reaches "Session Established" and still carries no traffic. Your FIX_LOG confirms sessions reach established, which supports this reading.

**B. The privileged batch can time out or be refused.**
The whole connect batch is behind `pkexec` with a 45 s timeout that also covers the password prompt. No polkit agent running, a dismissed dialog, or a slow prompt all show up as a connect failure, and it prompts again on every connect and disconnect.

**C. The TLS probe rejects relays the real client could reach.**
Sentry probes each relay with Python's `ssl.get_server_certificate` before SoftEther is involved. Modern Python/OpenSSL defaults (TLS 1.2 minimum, security level 2) reject legacy certificates and ciphers that many volunteer VPN Gate relays still use. That surfaces as "Could not inspect ip:port" / "did not provide a readable server certificate" and the connect never starts. Since the probe only needs the leaf certificate bytes to compute a fingerprint, it can use a deliberately permissive context (`CERT_NONE`, lower minimum TLS version and `@SECLEVEL=0` ciphers) without sending any data. If the probe succeeds but the SoftEther client itself rejects the relay later, you will at least get a more precise error.

**D. The relay itself is dead or overloaded.**
VPN Gate relays go offline constantly, and a CSV row proves nothing about reachability. Your 45 s wait is reasonable, but a high failure rate across the list is normal. A quick manual check from a shell: `openssl s_client -connect <ip>:<port> </dev/null` and see whether a certificate comes back.

**E. Wrong port when the page lookup misses.**
If the HTML scrape does not match the relay's IP, only 443/5555/992 are tried (and see the lost-port bug in 2.5). Many relays use other ports.

**F. Smaller items worth ruling out**

- The `AccountStatusGet` markers (`connection established` etc.) must match the real text exactly; a wording difference makes a *successful* session look like a 45 s timeout.
- The profile has no retry/startup policy set; consider `AccountRetrySet` and verify `AccountStartupRemove` so a failed attempt does not keep retrying in the background after the GUI gave up.
- Anonymous auth with username `vpn` and hub `VPNGATE` matches VPN Gate's published SoftEther settings as far as I know, but confirm against the log of one working manual connection.

**To pin it down:** turn on **Debug: On**, try one connection, and paste me the log lines containing `VPN Gate probe`, `VPN Gate TLS probe`, `vpncmd batch result`, and the last `AccountStatusGet` text. Also tell me whether the app says "connected/Unverified" or fails earlier, and whether `ip addr show` has a `vpn_vpngate` interface with an address. That distinguishes A from B/C/D immediately.

---

## 4. Firewall / kill-switch direction (for later, flagged now)

Your roadmap is the right order (routes and egress verification before any firewall). Two additions:

- A kill switch needs the **relay host route and DHCP/bootstrap exceptions** decided before the first lock rule, or a lock will cut off the tunnel it protects. Settle the network model (section 5, step 4) first.
- Sentry-owned rules should live in a dedicated nftables table/chain with a recognizable name, so cleanup and coexistence with UFW/firewalld stay simple. Never touch other tables.

---

## 5. Next 10 actionable steps

1. **Collect evidence for the connection failure.** Debug-on run of one failing attempt, plus `vpnclient`/`vpncmd` output and `ip addr`/`ip route` afterwards. Save the real `vpncmd` outputs (connected, connecting, down, cert rejected) as fixtures in `tests/fixtures/`.
2. **Remove `pkexec` from the connect/disconnect path** (keep it only for `vpnclient start|stop` for now), force `LC_ALL=C`, switch status calls to `vpncmd /CSV`, and move the batch timeout so it does not include any human prompt time. Verify that profile creation and connection work as an ordinary user.
3. **Make the TLS probe tolerant** (permissive context, fingerprint only) and make probe failures report the actual SSL error and port in the UI.
4. **Decide and document the network model**: how the virtual adapter gets an address (DHCP via `dhclient`, `systemd-networkd`, or NetworkManager), how the default route and the relay host route are set and *restored*, and how DNS is applied. Prototype it by hand on one machine first.
5. **Implement post-connect network setup and verification in Sentry**: bring up `vpn_vpngate`, apply routes/DNS, then verify (adapter has address, default route points at the tunnel, DNS resolves through it, egress IP differs from the physical one). Only then change the UI label from "Unverified" to a verified state, and always roll back on failure or disconnect.
6. **Add an action lock and a Sentry log file** in `monitor.py`; fix the lost-port bug in the "start service and connect" path; make `_same_user()` fail closed.
7. **Introduce a single connection state machine** in the GUI and split `main.py` into `catalog`, `state`, `sentry_controller`, and widget modules. No behavior change, just structure.
8. **Add tests and CI basics**: `pytest` for `parse_vpngate_csv`, `parse_vpngate_softether_ports` (with saved real pages), and the `vpncmd` output parsers; `ruff` + `mypy`; run on every push to your fork.
9. **Rework certificate pin storage and wording for ephemeral relays**: per-session or (hostname, IP) scoped pins, a calmer "new relay" prompt versus a strong "relay you trusted changed" prompt, and a place for pins that Sentry (not the user's INI) owns once Sentry is privileged.
10. **Start the managed Sentry service design**: a `softether-sentry.service` running as root with fixed absolute paths, a narrow API over a group-restricted Unix socket (or D-Bus + polkit), pins/state in a root-owned directory, and `systemctl`-based control of the SoftEther client service. Write the threat model (what a hostile GUI-side caller can and cannot make Sentry do) before writing code, then migrate the existing actions onto it one at a time.

Suggested order if you want a fast win: 1 → 2 → 3 first (they should explain or remove most connection failures), then 4 → 5 (which makes a connection actually *useful*), then 6 to 10.

---

# Follow-up review — commits `0221906` "Improve Sentry network diagnostics" and `250b2ed`

Both files (`main.py`, `monitor.py`) still compile. I read the full diff.

## A. What your changes confirmed

- **Hypothesis A was right.** Your log shows the session establishes, `vpn_vpngate` has no IPv4 address, and the default route stays on `eno1`. So "connected" never meant "working".
- **Hypothesis B was right.** Account setup, connect and disconnect succeed with unprivileged `vpncmd`; only `vpnclient start|stop` needs Polkit. That removes the prompt-per-connect and the "timeout includes the password prompt" problem.
- NetworkManager leaves both TAP interfaces unmanaged. That is important evidence: nothing on this machine will configure the adapter unless Sentry (or something Sentry sets up) does.

## B. Things done well

- Queued-connect port bug fixed (step 6 item), action lock added with a clean `action_in_progress` result, `LC_ALL=C` forced, Sentry output goes to `sentry-process.log`.
- The batch check is better: explicit error markers plus "one success line per command" is much stricter than the old `\bfailed\b` substring.
- `_vpn_network_summary()` is read-only, uses `ip -j` (JSON) rather than text scraping, validates types, and is honest: "DNS and actual egress remain unverified". Good discipline.
- Docs and FIX_LOG were updated in the same commits and say "route diagnosis recorded", not "fixed". Keep doing that.

## C. Issues and risks in the new code

1. **`vpnclient`'s management interface is not a security boundary, which changes the Sentry design.** Because unprivileged `vpncmd` works, *any process running as your user* can already create/modify/connect/disconnect accounts on the client service without going through Sentry. Today that means Sentry's strict request validation protects nothing against a local attacker: malware as the user could repoint the profile at a hostile relay and drag your traffic through it. For the installed design, consider setting a **vpnclient management password readable only by root/Sentry**, so only Sentry can manage accounts, with Sentry exposing the narrow fixed API to the GUI. That is the real version of "the user never touches Sentry directly". This is worth a design discussion before the systemd service is written.
2. **Orphaned old monitors.** Each protocol bump (`v10` → `v12`) starts a new Sentry on a new socket, but nothing stops the old process, and old sockets remain. After a few iterations you have several stale monitors per user. Add a shutdown path (a fixed `shutdown` message, or self-exit when no heartbeat arrives for N minutes) and clean up older `monitor-v*.sock` files at startup.
3. **Batch success counting uses truncated output.** `output = stdout.strip()[-6000:]` keeps only the *tail*, and the success markers are counted afterwards. A long banner or a verbose command could drop early markers and make a good batch look failed. Count markers on the full text before truncating.
4. **Default-route check is IPv4 only.** `ip -j route show default` ignores IPv6. A tunnel with an IPv4 default route but an IPv6 default route on the physical NIC leaks. Add `ip -6` to the diagnostics even before you route anything.
5. **Action lock is non-blocking and the GUI only partly knows the new code.** A second request gets `action_in_progress`; for `start_client`/`stop_client` that shows as "Start failed/Stop failed", and for connect it falls into the generic "VPN connection failed" dialog. Add an explicit branch for `action_in_progress`.
6. **`sentry-process.log` is append-only with no rotation.** Small now, but cap it like the activity log.
7. **Docs drift:** `sentry/README.md` says the fixed profile is `VPNGATE`; the code names it `SoftEtherGUI` (hub `VPNGATE`, adapter `VPNGate`).
8. **Still open from the first review:** permissive TLS probe (step 3), `_same_user()` fail-open, `/CSV` instead of text matching, the broad `_certificate_rejected()` test, `AccountRetrySet`/startup policy, no tests or fixtures, and the pin-store/ephemeral-relay wording.

## D. Where this puts the original 10 steps

| # | Step | Status |
|---|------|--------|
| 1 | Collect evidence | Done (route/adapter/NM findings) |
| 2 | Drop `pkexec` from connect path, fixed locale | Done (still text parsing, no `/CSV`, no fixtures) |
| 3 | Tolerant TLS probe | Open |
| 4 | Decide the network model | **Now the blocking item** |
| 5 | Post-connect network setup + verification | Open (diagnostics only) |
| 6 | Action lock, Sentry log, port bug | Done (except `_same_user()` fail-closed) |
| 7 | State machine + split `main.py` | Open |
| 8 | Tests/CI | Open |
| 9 | Pin storage/wording | Open |
| 10 | Managed Sentry design | Open; item C1 above should shape it |

## E. Step 4 in detail: choosing the network model

Evidence: unmanaged TAP `vpn_vpngate`, no IPv4, default route on `eno1`. Options for giving the adapter an address:

1. **NetworkManager owns it.** Mark the device managed and add a connection profile (`ipv4.method auto`, lower route metric than the physical link). NM then handles DHCP, the default route, DNS (via `systemd-resolved` if used) and cleanup. Best fit on NM desktops; I'm not certain NM handles a pre-existing SoftEther TAP cleanly, so test it by hand first.
2. **Sentry runs a DHCP client itself** (`dhclient`, `dhcpcd`, `udhcpc`) and applies routes with `ip route`/DNS with `resolvectl`. Most control and distro-independent in principle, but Sentry must then own rollback, lease renewal and tool availability (ISC `dhclient` is no longer installed by default on many distributions).
3. **`systemd-networkd` match file for `vpn_*`.** Clean on networkd systems, conflicts with NM ones.

Whichever you choose, the order of operations matters: (a) record the physical default gateway and interface, (b) add a **host route to the relay IP via the physical gateway**, (c) bring up the address, (d) switch the default route (low-metric default or `0.0.0.0/1` + `128.0.0.0/1`), (e) apply DNS, (f) verify, (g) on any failure or disconnect, roll back in reverse. Do (b) before (d) or the tunnel's own packets loop into itself.

**Suggested next action:** do the whole sequence by hand once on your machine with option 1 or 2 (a connected session, then the commands, then `curl` an IP-echo service and a DNS lookup), write the exact commands and results into FIX_LOG, and only then encode them in Sentry. I can lay out the exact command sequence for whichever option you pick.

---

# Review of the refactor commits (`a8d79f3` … `90b170a`) and the Windows-client comparison

Method: fetched `90b170a`, read `state.py`, `sentry_controller.py`, `sentry/vpncmd_parsers.py`, `main.py`'s structure and status handler, the `monitor.py` diff, tooling config and docs. I then ran the suite myself: **38 tests pass, `ruff check` is clean, `mypy` is clean (6 files)**. The CI workflow is scoped to `linux-client-gui/**`, which is correct.

## Part 1 — Did the split follow the recommendations?

**Verdict: yes for the high-value parts; the main window is still too thick.**

| My recommendation | Result |
|---|---|
| Move catalog/parsers out (Qt-free) | Done: `catalog.py`, `catalog_view.py`, `formatters.py`, `storage.py`. All pure and tested. This was the safest, most valuable piece. |
| Parser tests with real fixtures | Done: real, trimmed `vpncmd` excerpts and a captured VPN Gate page row, with the fixtures README saying where they came from. |
| Tests + lint + CI | Done: pytest, Ruff, mypy, GitHub Actions. |
| Explicit state machine | **Partly done** (see 1.1). |
| `sentry_controller.py` | Done, and it clearly absorbed the queued-connect logic. The listed-port bug is fixed (`main.py` passes `server.softether_tcp_port` on resume). |
| Widget split | Done in file layout: `widgets/` has dashboard, browser, details, log, prompts. |
| Fix substring matching of adapter/profile names | **Done, and better than I asked**: `vpncmd_has_table_value` matches a whole `Item|Value` cell instead of `name in text`. |
| Sentry split (`vpncmd.py`/`network.py`/`actions.py`/`server.py`) | Not done; only `vpncmd_parsers.py` was extracted. `monitor.py` grew to 889 lines. Reasonable to defer; see 1.3. |

Process was good: about 25 small commits, each one a single extraction, FIX_LOG updated alongside, and the docs claim "no VPN, routing, DNS, or firewall behavior changed". That makes bisecting trivial.

### 1.1 State machine: good start, not yet the single source of truth
- `ConnectionPhase` + `ConnectionStateMachine` replaced the scattered `_pending_*`, `_queued_*`, `_connected_*` and `_last_*` fields, which is the main win.
- But it still carries a separate `_connected` boolean next to `phase`, stores actions as strings, and allows any transition (no validation of "can't connect while DISCONNECTING").
- More importantly, `main.py::_on_sentry_status` (~80 lines) still maps *raw strings* (`client_state`, `vpn_state`) to label text and CSS colors, with the same `"color: #ffd166; font-size: 13pt;"` strings repeated. The phase is computed but the UI is not driven from it.
- **Suggestion:** give `SafetyDashboard` one method such as `show_phase(phase, detail)` that owns all text/colors, unit-test it offscreen, and delete the mapping from `main.py`. This is the right moment, because the next milestones add phases (address acquired, routed, verified, locked) and each would otherwise add another branch to that handler.

### 1.2 `main.py` is still 933 lines
`ServerBrowser` still has ~55 methods: settings, favorites, catalog refresh, Sentry result handling, dialogs and selection logic. It is a clear improvement from 1,669, but not yet "wiring only". **At the time of this review**, the suggested next extractions were a `SettingsStore`, a `FavoritesModel`, and moving `_on_vpngate_action_result` flow decisions into the controller. All three have since been completed: see the current [roadmap](docs/linux-client-gui/ROADMAP.md) and [handoff](docs/linux-client-gui/HANDOFF.md). Further module splitting remains optional follow-up work.

### 1.3 Tooling gaps
- **mypy covers only 6 modules.** The riskiest code (`monitor.py`, `sentry_controller.py`, `widgets/`, `main.py`) is excluded. Widen gradually.
- **Ruff rules are minimal** (`E4,E7,E9,F`). Adding `B` (bugbear), `UP` and `SIM` is cheap and catches real bugs.
- **No tests for `MonitorState`.** This is now the biggest testing gap: request validation, the connect command batch, action lock behavior and status mapping run with privileged consequences and are covered only by manual runs. They are easy to test by faking `_run_vpncmd`. I would do this before adding network code.
- The Sentry split is best done *as part of* adding `network.py` (the new code goes in a new module from day one; extract the rest opportunistically).

### 1.4 Findings open at the time of the original reviews

The following list is a historical snapshot, not a current defect list. Several items have since been fixed; see the dated progress addendum below, the [fix log](docs/linux-client-gui/FIX_LOG.md), and the current [roadmap](docs/linux-client-gui/ROADMAP.md) for present status.
- `_same_user()` still returns `True` when `SO_PEERCRED` is missing (`monitor.py:810`).
- The TLS probe still uses `ssl.get_server_certificate` with default strictness (`monitor.py:527`); relays with legacy certificates will be reported as uninspectable.
- `output = stdout.strip()[-6000:]` still truncates before counting success markers (`monitor.py:422`).
- `certificate_was_rejected` is unchanged (`"cert"` plus trust/verif/valid); it is now at least in a testable module. Add fixtures for a real rejection once you capture one.
- No IPv6 default-route diagnostic, no shutdown/cleanup of stale old-version monitors, no `/CSV` output, pin store still in the user's INI.

### 1.5 One note on the docs
Recent ROADMAP text says not to assume the Windows GUI itself sends a DHCP command. Part 2 answers that from the source.

---

## Part 2 — How the Windows client connects, and what the Linux GUI is missing

Source read: `src/Cedar/VLanWin32.c` (`RouteTrackingStart` / `RouteTrackingMain`), `src/Cedar/VLanUnix.c`, `src/Cedar/CM.c` (account options, defaults), `src/Cedar/Command.c` / `Client.c` (`NoRoutingTracking`). I did not read `RouteTrackingStop` in detail, so the "restores on stop" point below is inferred from the data structures it keeps (the queue of deleted default gateways).

### 2.1 What the Windows client does after the session starts

The Windows client does the network work **inside the SoftEther client code**, in `RouteTrackingStart` and a loop `RouteTrackingMain`:

1. **Finds the interface ID of the virtual adapter**, so it can exclude it from route lookups.
2. **Looks up the best existing route to the VPN server, ignoring the VPN adapter, and installs it as a static host route.** This is the "relay via the physical gateway" route that stops the tunnel from routing into itself.
3. **Does the same for the default DNS server** (unless it is the local machine), and, for UDP acceleration, for the NAT-T server.
4. **Explicitly releases and renews the DHCP lease on the virtual adapter** (`Win32ReleaseAddressByGuidEx` then `Win32RenewAddressByGuidEx`) when the adapter is set to DHCP. So to answer your roadmap question directly: *yes, the Windows client actively triggers DHCP acquisition* right after connecting. The OS DHCP client does the protocol exchange, but SoftEther kicks it.
5. **Flushes the DNS cache.**
6. **Watches the routing table** (change notification plus a ~1 s check). On each change it:
   - checks whether the VPN adapter now holds a default route (IPv4 and IPv6) and compares its metric with the other adapters' default routes;
   - if the VPN adapter wants to be the default and no other default has a lower metric, it **deletes the other default routes** (and keeps them in a queue so they can be restored later), making the tunnel the single default path;
   - repairs the metric if a PPP-style server rewrote it;
   - if the **host route to the VPN server disappears, it forces the session to halt and reconnect**.
7. A per-account option, **`NoRoutingTracking`** (`/NOTRACK` in `vpncmd`), turns all of this off. Admin tooling sets it for some cases, so the behavior is deliberate and opt-out.

`VLanUnix.c`, by contrast, only creates the TAP device (`IFF_TAP | IFF_NO_PI`) and brings it up/down. There is no DHCP, address, route or DNS logic in the Linux client. That matches SoftEther's own Linux guidance (cited in your ROADMAP): the Linux client leaves the adapter unconfigured. **So the Windows behavior above is exactly the logic the Linux GUI (Sentry) must supply.**

### 2.2 Gap analysis: Windows steps vs. current Sentry

| # | Windows client step | Linux GUI today | Needed |
|---|---|---|---|
| 1 | Identify the virtual adapter's OS interface | Name derived as `vpn_` + adapter name; diagnostics read `ip -j` | Correlate by name from `vpncmd` NicList + link data; handle a different naming scheme |
| 2 | Acquire address via DHCP, actively triggered | **Missing** (DHCP verified manually on one relay only) | DHCP backend scoped to the adapter, with timeout and "no lease" reported separately from "no session" |
| 3 | Static host route to the relay via the best non-VPN route | **Missing** | Record physical gateway/interface (excluding the VPN interface), add `/32` route; required *before* any default-route change |
| 4 | Host route to DNS server / NAT-T server | Missing | Only needed if DNS is not local and when UDP acceleration is used; check the VPN Gate profile's UDP setting |
| 5 | Make the tunnel the default path (delete or outrank other defaults) | Missing (milestone explicitly deferred) | Prefer a non-destructive approach on Linux: `0.0.0.0/1` + `128.0.0.0/1` via the tunnel, or a lower-metric default; remember exactly what was added |
| 6 | Apply DNS and flush caches | Missing | `resolvectl` (systemd-resolved) or `/etc/resolv.conf` handling, scoped to the interface; flush; decide whether to use relay DNS (`10.211.254.254`) or `8.8.8.8` |
| 7 | Watch the routing table; re-assert routes on change | Missing | Netlink or `ip monitor route/address/link`; handle Wi-Fi/Ethernet changes and suspend/resume |
| 8 | Halt and reconnect if the route to the server is lost | Missing | Reconnect/fail-closed policy tied to the future lockdown design |
| 9 | Lease renew/release | Missing | The lease seen was 3600 s; renew at T1 and release or drop address on disconnect |
| 10 | Restore changed defaults on stop | N/A until 5 exists | Every change recorded in a rollback journal that survives a Sentry restart |
| 11 | Opt-out (`NoRoutingTracking`) | N/A | Keep an explicit "do not manage networking" switch for users who handle it themselves |
| 12 | Verify it worked | Missing | Interface has address, route lookup for a public IP goes through the tunnel, DNS answers via the tunnel, egress IP differs |

### 2.3 Other client-side parity items worth checking
- Windows defaults seen in `CM.c`: retry interval 15 s and `MaxConnection` 1. Confirm Sentry's profile (`AccountSet`/`AccountRetrySet`) sets equivalents, and decide on UDP acceleration and `DisableQoS` explicitly instead of inheriting defaults.
- The Windows client tracks **both IPv4 and IPv6** default routes. A tunnel that handles only IPv4 can leak over IPv6; include IPv6 in diagnostics now and decide whether to block or route it.
- Windows runs this logic inside the client for the lifetime of the session; on Linux the equivalent logic lives in Sentry, so it must also survive a Sentry restart, a `vpnclient` restart and a GUI crash. That is why the rollback journal (row 10) matters.

### 2.4 Recommended order for the address milestone (agrees with your ROADMAP plan)
1. **Test manually first** (you already did the lease capture): connect, bring the lease up with a script that applies *only* the address, check `ip addr`, and `ping 10.211.254.254` through the interface. Record the commands in FIX_LOG.
2. **Choose the DHCP backend.** Options: (a) `dhclient` or `dhcpcd` with a hook script that applies only the address (simple, but the client may not be installed and hook behavior differs by distro); (b) a small DHCP client implemented in Sentry over `AF_PACKET` on the TAP (about 200 lines, no external dependency, full control of timeouts, renew and cleanup; needs raw-socket privilege, which the future root Sentry has); (c) `systemd-networkd` match rules (not suitable here because NetworkManager is in use). I lean towards (b) for the long term and (a) for the quickest first experiment.
3. **Add `sentry/network.py`** with: adapter correlation, DHCP acquire/release, an address-only apply, and a rollback journal, all unit-testable with a fake command runner. Do not touch routes yet, exactly as your milestone says.
4. **Then routes**, in this order: record the physical route, add the relay `/32`, add the tunnel default (split `/1`s), verify, and roll back on any failure.
5. **Then DNS**, then the route-table watcher, then the connection-loss policy.

---

## Updated next steps

1. Add `MonitorState` unit tests (validation, batch building, action lock, status mapping) before touching network code.
2. Move the status-to-text/color mapping into `SafetyDashboard.show_phase(...)` and drive it from `ConnectionPhase`; tidy the state machine (drop `_connected`, validate transitions).
3. Manual address-only DHCP experiment on `vpn_vpngate`, then record commands and results in FIX_LOG.
4. Create `sentry/network.py` with the DHCP backend decision, a rollback journal, and tests.
5. Add IPv6 route/address diagnostics next to the IPv4 ones.
6. Host route to the relay + split default route + verification + rollback (the Windows steps 3 and 5).
7. DNS handling and cache flush; decide on relay DNS vs public DNS.
8. Route-table watcher and a defined reaction to route/link loss.
9. Close the open security items: `_same_user()` fail-closed, permissive fingerprint-only TLS probe, count success markers before truncating, stale-monitor cleanup.
10. Widen mypy/Ruff coverage and continue slimming `main.py` (settings store, favorites model, controller-owned result flow).

---

# Work plan: what is left, split into work packages

Each package is sized to be one or a few small commits, in the style you already use (one extraction or feature per commit, FIX_LOG updated in the same commit). Sizes: **S** = under a couple of hours, **M** = a day or so, **L** = several days. Nothing here has been executed by me; the shell snippets are starting points to verify on your machine.

Ground rules for every package (taken from your own AGENTS.md):
- Tests first for anything that parses or decides something; keep `pytest`, `ruff`, `mypy` green.
- No firewall changes, no flushing of existing rules, no root GUI, no stored admin passwords, per-user data stays per-user.
- Every behavior change gets a FIX_LOG entry that says what is *verified* and what is *not*. Keep the "routing unverified" wording until a package below actually verifies it.
- Bump `PROTOCOL_VERSION` whenever a message or status field changes, and make the GUI show a clear error if the monitor is an old version.

## Decision needed before the network packages: how does Sentry get privileges?

Address, route and DNS changes need `CAP_NET_ADMIN`. Today Sentry runs as your user, so it cannot do `ip addr add` itself. Two options:

- **D1-a (interim):** one fixed root helper (`sentry/netctl.py`, or a tiny shell script) run through `pkexec` with a dedicated Polkit action. It accepts only fixed verbs (`addr-apply`, `addr-clear`, ...) with strictly validated arguments and does the whole connect-time batch in one prompt. Same pattern as your `vpncmd` batch, but note that every disconnect, failure cleanup and crash recovery also needs a prompt.
- **D1-b (my recommendation):** build the root `softether-sentry` systemd service before the route packages (WP6 onward). Crash recovery and rollback of route changes really need something privileged that is always there. Using D1-a for the address-only milestone (WP4) is fine; do not build routes on top of per-action prompts.

Write the decision into the design doc (WP10) so it is not left implicit.

---

## WP1 — Tests for `MonitorState` (size M, no dependencies)

Goal: lock down the privileged logic before anything new is added.

Tasks:
1. Make `MonitorState` testable without running `vpncmd`: tests monkeypatch `_run_vpncmd`/`_run_vpncmd_batch` (or inject a runner object in `__init__` with a default).
2. Add `tests/test_monitor_requests.py`: valid and invalid `connect_vpngate` payloads (extra fields, wrong types, JSON booleans as ports, out-of-range port, non-IPv4, bad fingerprint, oversized or unterminated line, unknown action).
3. Add `tests/test_monitor_connect.py` with a fake runner: profile exists vs not, NIC exists vs not, already-connected profile triggers `AccountDisconnect` first, batch failure markers, success-marker count mismatch, certificate-first-use and certificate-changed results, timeout path.
4. Add a test that two simultaneous action requests give `action_in_progress` for the second.
5. Add status-mapping tests (connected / connecting / disconnected / unknown) feeding the fixture files.

Done when: `MonitorState` connect/disconnect/start/stop paths each have at least one success and one failure test, and CI runs them.

## WP2 — Close the small security and robustness items (size S–M, parallel with WP1)

1. `_same_user()` returns `False` when `SO_PEERCRED` is unavailable or `getsockopt` fails.
2. TLS probe: use a dedicated `ssl.SSLContext(PROTOCOL_TLS_CLIENT)` with `check_hostname=False`, `verify_mode=CERT_NONE`, lowered minimum version and `set_ciphers("ALL:@SECLEVEL=0")`, used only to read the leaf certificate for the fingerprint (no data is sent). Report the real `ssl.SSLError` text and port in the result. Add a test with a local TLS server using a weak/old certificate.
3. Count `The command completed successfully` markers on the **full** stdout, then truncate for display/logging.
4. Add stale-monitor cleanup: at GUI start, look for `monitor-v*.sock` of other protocol versions; ask them to exit (add a fixed `shutdown` message accepted only from the same user) or remove stale socket files when no process answers.
5. Rotate `sentry-process.log` (keep the last N KiB).
6. Add `ip -6 route show default` and `ip -6 -j addr show dev <iface>` to the read-only diagnostics, and report IPv6 separately.
7. Ruff: extend `select` with `B`, `UP`, `SIM`; fix what it finds.

Done when: each item has a test or a documented manual check, and FIX_LOG lists them.

## WP3 — Manual address-only experiment (size S, you at the keyboard, no code)

Purpose: prove the exact commands before encoding them. Run with a relay that connects, and write everything into FIX_LOG.

1. Connect through the GUI; confirm `vpn_vpngate` exists and is UP with no IPv4 address: `ip -j -d link show vpn_vpngate` and `ip -4 addr show dev vpn_vpngate`.
2. Write a dhclient hook script that applies **only** the address and ignores gateway/DNS options. Sketch (untested): on `reason` of `BOUND|RENEW|REBIND|REBOOT` run `ip addr replace "$new_ip_address/$new_prefix" dev "$interface"` (compute the prefix from `$new_subnet_mask` if `$new_prefix` is empty); on `EXPIRE|FAIL|RELEASE|STOP` run `ip addr flush dev "$interface"`; do nothing for everything else.
3. Run `dhclient -1 -v -sf ./hook.sh -lf /tmp/vpngate.leases -pf /tmp/vpngate.pid vpn_vpngate` (as root), then check the address, then ping the relay's gateway through the interface: `ping -I vpn_vpngate -c 3 10.211.254.254`.
4. Release: `dhclient -r -sf ./hook.sh -lf /tmp/vpngate.leases -pf /tmp/vpngate.pid vpn_vpngate`; confirm the address is gone and the default route never changed (`ip route` before and after).
5. Repeat on two or three different relays; note whether DHCP always works, how long it takes, and the lease times. Also try with the tool you plan to use (dhcpcd, or your own client) if different.
6. Note whether `dhclient` is even installed on the target distributions (it often is not on current Debian/Ubuntu desktops); this affects the backend choice below.

Done when FIX_LOG records the exact commands, the observed lease values, timings and cleanup result for at least three relays.

## WP4 — `sentry/network.py`, address only (size L, needs WP1; uses decision D1-a)

Design:
- `find_adapter_interface(vpncmd_nic_text) -> str`: correlate the SoftEther adapter name with the OS interface, falling back to scanning links for the SoftEther prefix, instead of hard-coding the name.
- `acquire_address(iface, timeout) -> LeaseResult` and `release_address(iface)`: backend chosen after WP3 (hook-script DHCP client, or a minimal built-in DHCP client). Behind an interface so the backend can be swapped.
- A small **journal** (JSON file in a Sentry-owned directory) that records every system change made (interface, address, lease expiry). On Sentry start it checks the journal and cleans up anything left over from a crash.
- Results are explicit: `no_session`, `no_adapter`, `dhcp_timeout`, `dhcp_nak`, `address_applied`, with the lease details.

Integration:
1. `connect_vpngate` flow: after "Session Established", call `acquire_address`; return the address in the action result; failure to get an address must be reported separately from a failed VPN session (your roadmap acceptance criterion).
2. `disconnect_vpngate`, failed connect and `stop_client` call `release_address` and remove the journal entry.
3. Add `vpn_address` and `vpn_lease_expires` to the status message; bump protocol version.
4. GUI: new phases, for example `CONNECTED_NO_ADDRESS` and `CONNECTED_ADDRESS_ONLY` (still labeled "routing unverified"). Show the address and lease in the dashboard.

Tests: fake command runner for the `ip` calls, journal create/clean/recover cases, timeout and NAK cases, interface correlation from fixture text.

Done when: connecting gives the adapter an address, disconnecting removes it, a killed Sentry leaves the journal and the next start cleans up, no route or DNS was touched, and the UI says exactly that.

## WP5 — Dashboard driven by phase (size S–M, parallel with WP1/WP2, do before WP4 GUI work)

1. Add `SafetyDashboard.show_phase(phase, detail, address=None)`; move all label text, dot colors and the duplicated stylesheet strings into it (constants for colors).
2. Delete the string-to-label mapping from `main.py::_on_sentry_status`; it passes the state machine's phase instead.
3. State machine cleanup: remove `_connected`, derive it from `phase`; add an `allowed transitions` table and a test that illegal transitions raise or are ignored; give the actions an enum instead of strings.
4. Offscreen widget tests for each phase's text and color.

## WP6 — Routes (size L, after WP4 and the D1-b service)

Order inside this package matters; each step is verified before the next:
1. Before connecting, record the physical route to the relay: `ip -j route get <relay_ip>` (gateway, device, source). Store it in the journal.
2. Add the relay host route: `ip route add <relay_ip>/32 via <gw> dev <dev>` (omit `via` for an on-link relay). Journal it.
3. After the address is applied, add the tunnel default as two routes so the original default is never deleted: `ip route add 0.0.0.0/1 via <vpn_gw> dev vpn_vpngate` and `ip route add 128.0.0.0/1 via <vpn_gw> dev vpn_vpngate`. The gateway comes from the DHCP lease, not a hard-coded address.
4. Verify: `ip route get 1.1.1.1` must go through the tunnel interface; `ip route get <relay_ip>` must still use the physical interface.
5. Egress check (see WP7b).
6. Rollback on any failure or disconnect: delete exactly the journaled routes, in reverse order. IPv6: decide explicitly whether to blackhole or route it; do not leave it unmentioned.

Tests: route-text/JSON parsing fixtures, journal replay, partial-failure rollback, the "relay route missing" case.

## WP7 — DNS and egress verification (size M, after WP6)

a. DNS (systemd-resolved): `resolvectl dns vpn_vpngate <server>`, `resolvectl domain vpn_vpngate '~.'`, `resolvectl flush-caches`; undo with `resolvectl revert vpn_vpngate`. Detect other setups (plain `/etc/resolv.conf`, NetworkManager-managed) and report "DNS not managed" rather than guessing. Decide and document whether to use the relay's DNS or a public one; both are visible to someone, so say so in the UI.

b. Egress verification: a Sentry-side check that fetches a public IP-echo endpoint **bound to the tunnel** and compares it with the pre-connect address, plus a DNS lookup through the tunnel. Only when both pass may the UI leave "routing unverified" and move to a verified phase. Treat any echo service as untrusted data; keep a timeout; treat failure as "unverified", never as protected.

## WP8 — Route/link watcher and loss policy (size M–L, after WP6 and WP7)

1. Watch `ip monitor route address link` (or netlink) for changes affecting the journaled routes, the interface, or the relay route.
2. On loss of the relay route, the tunnel interface, or the address: re-assert if possible; otherwise mark `connection_lost` and reconnect with a backoff (this mirrors the Windows client's forced reconnect).
3. Define behavior for suspend/resume and for the GUI heartbeat going away (reported only for now; actions come with the lockdown work).
4. Add an explicit user setting to disable all network management (the equivalent of Windows `NoRoutingTracking`).

## WP9 — Structure work (size M, spread across the above)

- `main.py`: extract `SettingsStore`, `FavoritesModel`, and move VPN-result decision flow into the controller; target under 500 lines.
- Sentry: new code goes into `sentry/network.py` from the start. Opportunistically split `monitor.py` into `vpncmd.py` (runner/parsers), `actions.py` (connect/disconnect/service), `server.py` (socket, validation, lock). Change the launch from file path to `python -m sentry.monitor` in the same commit and update `sentry_controller.py`.
- Widen `mypy` to every module a package touches.

## WP10 — Managed Sentry design document (size M, writing only, can start now)

Produce `docs/linux-client-gui/SENTRY_DESIGN.md` covering:
1. Threat model: who can reach the socket/D-Bus API, what a hostile GUI-side caller can make Sentry do, what a local user can already do through `vpnclient`'s unauthenticated localhost management interface.
2. Decision on a `vpnclient` management password readable only by root/Sentry, so account changes must go through Sentry.
3. Transport: group-restricted Unix socket vs D-Bus + Polkit; authentication and authorization model.
4. Fixed absolute paths, systemd unit hardening options, state directory ownership, journal location.
5. Pin store ownership (root-owned) and what the GUI may request.
6. Upgrade/uninstall behavior and what is cleaned up.
Review this before implementing the service.

---

## Suggested sequence and parallel lanes

- **Now, in parallel:** WP1 (tests), WP2 (small fixes), WP5 (dashboard/state), WP10 (design writing), and WP3 (you, manual experiment).
- **Then:** WP4 (address only) once WP1 and WP3 are done.
- **Then:** build the root Sentry service from WP10, then WP6 → WP7 → WP8.
- **Throughout:** WP9 as small, separate commits; do not mix structural moves with behavior changes in one commit.

## Suggested first three commits

1. `Add MonitorState request and connect tests` (WP1 steps 1–2).
2. `Make Sentry peer check fail closed and probe tolerant` (WP2 items 1–3, with tests).
3. `Drive the safety dashboard from ConnectionPhase` (WP5).

After those, record the WP3 experiment results in FIX_LOG and bring them back here; the exact outcome (is `dhclient` available, did the lease behave the same on several relays) decides which DHCP backend WP4 should use.

---

# After the work packages: making it a secure connection to a remote server

Once WP1–WP10 are done, the app can bring up a tunnel, give the adapter an address, route traffic through it, set DNS and verify egress. That is a *working* VPN client. It is not yet a *secure* one. The remaining work falls into five areas. Several of them depend on a decision that is not about code: **what the remote server is**.

## 0. Be clear about what "secure" can mean here

- **Public VPN Gate relays are volunteer machines.** The tunnel protects traffic from your local network and ISP. It does not protect it from the relay operator, who can see destinations and any traffic not protected end to end (for example by HTTPS), and may log it. Certificate pinning on first use only stops a *later* impostor, not a hostile first server. This is already in your docs; keep it in the UI wording.
- **A genuinely secure network needs a server you control**, running SoftEther VPN Server with certificate or strong-password authentication. The most valuable single feature for security is therefore **custom server profiles** (item 3 below), not more VPN Gate polish.
- Your release gate already says it: do not call the app "protected" until Sentry independently verifies tunnel, routes, DNS and egress, and can enforce the firewall policy across GUI and service failures. The steps below are how to get there.

## 1. Lockdown / kill switch (size L)

Prerequisite: the root Sentry service, route journal and watcher from the earlier packages.

1. **Firewall backend detection.** Detect nftables, UFW, firewalld and iptables-nft; report what was found; refuse lockdown with a clear message if safe coexistence cannot be established. Never flush or disable existing rules.
2. **Sentry-owned nftables table** with a recognizable name, so cleanup removes only that table. Default for outbound traffic while locked: drop, except what is needed.
3. **Allowed while locked:** loopback; traffic out the tunnel interface; traffic to the relay IP and port on the physical interface (the bootstrap path, which the connect step needs before the tunnel exists); DHCP on the physical interface so networking can recover; optionally the local subnet if the user chooses. Everything else is dropped, including direct DNS and IPv6.
4. **Order of operations:** apply the lock *before* connecting; open the tunnel path only after verification passes; on tunnel loss, keep the lock and retry.
5. **Explicit release** is the only way back to ordinary networking (button plus a plain explanation), and releasing removes only Sentry's own table.
6. **Decide and document** what happens at reboot (open questions in your design doc), on Sentry crash (the nftables rules persist in the kernel, which is the desirable fail-closed behavior, but Sentry must recognize and adopt them on restart), and on `vpnclient` restart.
7. **Tests:** run in a network namespace or VM, not on your daily machine. Assert with `nft list ruleset` that only Sentry's table was added/removed and that pre-existing UFW/firewalld rules are byte-for-byte unchanged afterwards.

## 2. Leak testing (size M, repeat for every release)

Build a repeatable harness rather than a one-off check:
- **Packet capture on the physical interface** during connect, steady state, disconnect, and failure. The only traffic that should leave it is relay traffic (plus DHCP, and anything you explicitly allowed). Any DNS query or application traffic there is a leak.
- **IPv6:** confirm there is no IPv6 egress outside the tunnel (blocked or routed, per your decision).
- **DNS:** confirm lookups go to the tunnel's resolver; test with `resolvectl status` and a capture.
- **Transitions:** tunnel drops mid-transfer, relay dies, DHCP lease expires, Wi-Fi to Ethernet switch, suspend/resume, GUI killed, Sentry killed, `vpnclient` killed, reboot. For each, record whether traffic leaks and what the UI says. A small table in `docs/` that must stay all-green is a good release gate.
- Local-network behavior (printer, NAS) should be a deliberate, visible setting, not an accident.

## 3. Real servers and real authentication (size L)

1. **Custom Connect:** user-defined server, port, hub, username, and authentication type (anonymous, password, client certificate).
2. **Credential storage:** passwords through the Secret Service (GNOME Keyring/KWallet), never the INI file or command lines; Sentry receives them in a way that does not expose them in process arguments or logs (the roadmap already warns about this; the `/IN` batch file approach must be reviewed for credentials, since the file contains whatever is in it).
3. **Server identity:** for your own server, prefer a proper CA-signed certificate or a pre-provisioned pinned certificate over trust-on-first-use. SoftEther Developer Edition can verify with the system CA store (see the comparison table in the root README); use that when available.
4. **Server-side checklist** you can ship as documentation for the remote end: disable anonymous access on non-public hubs, use certificate or strong password authentication, keep the server updated, restrict management ports, and use a valid certificate.
5. **Per-profile security options:** show the negotiated cipher and protocol (the GUI already reports encryption), decide defaults for compression (off), UDP acceleration, and multiple TCP connections, and document the trade-offs.

## 4. Harden the components (size M–L)

- **Root Sentry:** systemd sandboxing options appropriate to what it needs, minimal capabilities (`CAP_NET_ADMIN`, `CAP_NET_RAW` if you do your own DHCP), fixed absolute binary paths, root-owned state directory, a root-only `vpnclient` management password so only Sentry can change accounts.
- **API surface:** keep the fixed-verb, strictly validated style. Add fuzz/property tests for the parser of incoming messages and for every field that ends up in a command or a route.
- **Secrets and logs:** make sure logs and debug output cannot contain credentials, full certificates beyond fingerprints, or user traffic details; test redaction.
- **Supply chain:** pin dependencies with hashes, review the CI workflow permissions, sign release packages and the apt repository.
- **Independent review:** before calling anything "protected", get someone other than the author to review the Sentry code and the lockdown rules.

## 5. Package and operate (size L)

- Debian package that installs the GUI, Sentry service, Polkit/D-Bus or socket-group policy, and a desktop launcher; clean uninstall that removes only what Sentry created (including firewall table and routes).
- Test matrix on the distributions and architectures you decide to support.
- Update path for the SoftEther client component, and a clear message when the installed `vpnclient` is too old or too new.
- User-visible diagnostics bundle (with secrets redacted) so a failed connection can be debugged without guesswork.

## Suggested order and the question to answer first

1. **Decide what "the remote server" is for v1:** public VPN Gate only (privacy-from-your-ISP use case) or your own server (a security use case). My recommendation: implement custom profiles (section 3) *before* lockdown, so lockdown is tested against a server you control rather than flaky relays.
2. Lockdown and its tests (section 1), together with the leak harness (section 2), since neither is trustworthy without the other.
3. Hardening and review (section 4).
4. Packaging (section 5), then a public pre-release that still says "preview" until all release gates pass.

Until then the safe wording stays: *connected, routing unverified*, then *connected, routing verified, no kill switch*, and only at the end *protected*.

---

# Review of the ChatGPT feedback, and gaps to add to the plan

## What the feedback reports (as relayed, not independently verified by me)

- Test relay: `laud` at `115.179.206.241:443`. SoftEther reported the session connected; adapter `VPNGate` showed up as `vpn_vpngate`, link up, **no IPv4 address**; NetworkManager lists both SoftEther TAP interfaces as unmanaged.
- DHCP probe on `vpn_vpngate` was ACKed by the remote hub: client `10.211.1.152/16`, gateway `10.211.254.254`, DNS `10.211.254.254` and `8.8.8.8`, lease 3600 s. The probe used `dhclient -sf /bin/true`, so it only *observed* the exchange; nothing was applied.
- The default route stayed on `eno1` via `192.168.1.1`. Traffic and DNS through the VPN were **not** verified.
- Proposed next move: after SoftEther confirms the session, run a DHCP client on the adapter, apply only the address and subnet (ignore gateway and DNS for now), renew and release with connect and disconnect, show the address in the GUI, report failures clearly; then design routes/DNS; firewall lockdown last. Expect a Polkit prompt in the per-user development Sentry.

## Where it agrees with this document

It matches WP3 and WP4, the address-only milestone, the "separate route and DNS design", and "lockdown last". It also matches the finding that the Linux client leaves the adapter unconfigured (the Windows client triggers DHCP itself, see Part 2). Nothing in it contradicts the plan.

## Gaps and corrections

1. **"Confirmed DHCP" is narrower than it sounds.** One relay, one observation, nothing applied. Applying the address, renewing at about half the lease time, releasing, and behavior on other relays are all untested. Make "apply, renew, release on at least three relays" an acceptance test (WP3), not an assumption. VPN Gate relays are run by volunteers and their hubs can differ.
2. **The remote server controls every DHCP value, so treat the lease as untrusted input.** The plan says "ignore gateway and DNS for now", which is right, but the client must also ignore *all other options* (classless static routes, domain/search list, NTP, hostname options, anything a hook script would receive) and validate what it does use:
   - address and mask must parse, the prefix must be sane (for example /8 to /30 for a tunnel LAN), and the address must not be the gateway or a broadcast address;
   - **the offered subnet must not overlap** a local network, the physical default route's subnet, the relay IP, or another VPN. `10.211.0.0/16` happened not to collide with `192.168.1.0/24`, but a different relay or LAN will; detect this and refuse rather than create an ambiguous route table;
   - clamp lease times to a minimum and maximum, so a hostile hub cannot force rapid renewals or an endless lease.
3. **Bind the DHCP exchange to the VPN interface only.** The DHCP client must never send on the physical interface (`SO_BINDTODEVICE` or the client's interface argument), and the test should confirm with a capture on `eno1` that no DHCP packets leave there.
4. **Which DHCP client is not decided.** A client run with `-sf /bin/true` applies nothing. Applying needs either a hook script that does only the address, or a small built-in client. `dhclient` is often not installed on current desktop distributions; check availability and decide (see WP3/WP4). Also: a client launched by Sentry becomes a long-running child process that must be tracked, stopped on every exit path, and cleaned up after a Sentry crash (journal plus pidfile).
5. **Separate error states.** Report `no_session`, `no_adapter`, `dhcp_timeout`, `dhcp_nak`, `address_applied` distinctly. "VPN connected but no address" must never be shown as a failed VPN session or as a working one. This needs new connection phases in the GUI state machine (WP5).
6. **Correlate the interface, do not hard-code `vpn_vpngate`.** The feedback uses the current name; the roadmap already says not to assume it. Map the SoftEther adapter name to the OS link, and handle the case where the name differs or two SoftEther adapters exist.
7. **Reachability proof for the address-only milestone.** "Assigned an address" is not "the tunnel works". After applying, ping the lease's gateway *through the interface* (`ping -I <iface>`), and report the result. This proves the data path to the hub without changing any route.
8. **MTU.** SoftEther's TAP adapter often needs a smaller effective MTU than 1500 once encapsulated; large packets can silently stall while small ones (DNS, ping) work. Record the interface MTU, test a large-packet path once routing exists, and plan MSS clamping or an MTU setting. This will not show up until routes are added, so put it in WP7's verification.
9. **Relay-supplied DNS is a privacy choice.** The hub offered its own resolver and `8.8.8.8`. Using either means that party sees every lookup. When DNS is implemented, make the choice explicit in the UI and in the docs, and compare against using a resolver you pick.
10. **Privilege sequencing.** The feedback accepts a per-action Polkit prompt for this step. That is reasonable for address-only, but *each connect and each disconnect/cleanup then needs privilege*, including automatic cleanup after a failure. Design the first implementation as one batched privileged call per connect and one per disconnect, and do not extend that pattern to routes (see decision D1).
11. **Tests before more privileged code.** The feedback goes straight to implementation. WP1 (monitor tests) should come first, because the DHCP code will be added to the same `MonitorState` that is currently untested.
12. **Keep claims honest after this milestone.** Address assigned and gateway reachable still means *routing unverified*. The dashboard may show the address and lease, but the safety status stays at "connected, routing unverified".

## Additions to WP3 and WP4 from the above

Add to **WP3** (manual experiment): capture on the physical interface to confirm no DHCP packets leak; ping the gateway through the interface; record lease time, offered options, and whether the offered subnet overlaps anything local, on at least three relays.

Add to **WP4** acceptance criteria:
- lease validation (prefix range, overlap check, lease clamp) with unit tests, including hostile examples (overlapping subnet, gateway equal to the client address, absurd lease times, extra routing options present);
- the DHCP client is bound to the VPN interface and every exit path removes it and the address;
- the result distinguishes session, adapter, DHCP and reachability outcomes;
- the gateway-through-interface ping is part of the reported result.

## What I would tell ChatGPT (or any other reviewer) next

Share the whole comments file and ask for a targeted review of two things: the lease-validation list in item 2 above, and the privilege design in decision D1. Those are the places where a mistake becomes a security problem rather than a bug.

---

# Project progress update — 2026-12-21

This addendum records implementation progress after the reviews above. The
earlier review tables and suggested order are historical snapshots; use the
current [roadmap](docs/linux-client-gui/ROADMAP.md) and
[handoff](docs/linux-client-gui/HANDOFF.md) for present status.

- **WP1 — Monitor tests:** implemented. Request validation, action locking,
  connection/service actions, parsers, and state transitions have automated
  coverage.
- **WP2 — Small robustness/security work:** peer-credential checking fails
  closed; TLS fingerprint probing is intentionally permissive only for reading
  the fingerprint while SoftEther verifies the approved pin; full batch
  success markers are counted before truncation; process logs rotate; and
  startup cleans only verified stale same-user monitor instances. IPv6 route
  diagnostics remain outstanding.
- **WP3 — Manual address-only experiment:** partly validated on relay
  `115.179.206.241`: the ACK offered `10.211.2.4/16`; the helper applied it,
  gateway `10.211.254.254` answered 3/3 pings, and the release path removed it.
  The default route stayed on `eno1`, and DNS was unchanged. AppArmor blocked
  dhclient from executing the hook in the checkout and writing its explicitly
  selected `/tmp` state files, so apply/release used direct Python invocation.
  Real hook integration, renewal, and another relay remain outstanding.
- **WP4 — Sentry network backend:** not implemented. The manual dhclient hook
  prototype exists, but it has not been tested live or integrated into Sentry.
- **WP5 — Phase-based dashboard:** implemented with transition logging.
- **WP9 — Structure work:** settings persistence and favorites handling are in
  dedicated modules. VPN Gate action responses are classified and connection
  state is reconciled in `sentry_controller.py`. Splitting the Sentry monitor
  module remains deferred.
- **WP10 — Installed Sentry design:** documented in
  `docs/linux-client-gui/SENTRY_DESIGN.md`; no system service or persistent
  privilege policy has been installed.
- Latest code commit: `9a705d76` (“Move VPN result handling into controller”).
  The GUI suite had 101 passing tests, with Ruff and the configured mypy check
  passing. Commits remain local unless the user explicitly asks to push.

The user plans to continue the DHCP experiment when back at the computer. Keep
that step address-only; do not alter routes or DNS during the initial check.
