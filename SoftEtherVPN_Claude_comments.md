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
`ServerBrowser` still has ~55 methods: settings, favorites, catalog refresh, Sentry result handling, dialogs and selection logic. It is a clear improvement from 1,669, but not yet "wiring only". Next candidates: a `SettingsStore` (the `_setting`/`_save_*` group), a `FavoritesModel`, and moving `_on_vpngate_action_result` flow decisions into the controller (the prompts already live in `widgets/connection_prompts.py`).

### 1.3 Tooling gaps
- **mypy covers only 6 modules.** The riskiest code (`monitor.py`, `sentry_controller.py`, `widgets/`, `main.py`) is excluded. Widen gradually.
- **Ruff rules are minimal** (`E4,E7,E9,F`). Adding `B` (bugbear), `UP` and `SIM` is cheap and catches real bugs.
- **No tests for `MonitorState`.** This is now the biggest testing gap: request validation, the connect command batch, action lock behavior and status mapping run with privileged consequences and are covered only by manual runs. They are easy to test by faking `_run_vpncmd`. I would do this before adding network code.
- The Sentry split is best done *as part of* adding `network.py` (the new code goes in a new module from day one; extract the rest opportunistically).

### 1.4 Still open from my first two reviews (verified in the current code)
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

# Review of commits `dc407b2` … `f1ed2b7` (2026-12-21)

Method: fetched `f1ed2b7`, ran the suite myself (**101 tests pass, `ruff` clean, `mypy` clean on its 6 configured files**), and read `sentry/dhclient_address_hook.py`, `sentry/lifecycle.py`, the `monitor.py`/`client.py`/`protocol.py` diffs, `SENTRY_DESIGN.md`, and the FIX_LOG entries. I did **not** read `HANDOFF.md` or the new widget/favorites code in detail, and I did not run anything against a live VPN.

## 1. What you fixed from my earlier list (verified in code)

- **WP1 monitor tests:** `test_monitor_requests.py` and `test_monitor_connect.py` cover validation, oversize/malformed input, certificate approval, service dispatch, disconnect, action locking, and long output.
- **WP2 hardening:** `_same_user()` now fails closed (`_peer_credentials()` returns `None` without `SO_PEERCRED`); the TLS probe uses a permissive fingerprint-only context (`TLSv1` minimum, `@SECLEVEL=0`, no verification, no data sent); success/error markers are counted on the **full** output before truncating; process log rotates (1 MiB plus one backup); stale per-user monitors are cleaned up.
- **WP5 partial:** `SafetyDashboard.show_phase(...)` is the single renderer, `_connected` is gone, a `ConnectionAction` enum and an allowed-operation table exist, and transitions are logged once.
- **WP9 partial:** `settings_store.py`, `favorites.py`, and VPN result classification in the controller.
- **WP10:** `SENTRY_DESIGN.md` exists and is good (details in section 4).
- **WP3 partial:** one live address-only validation (details in section 2).

The pace and the discipline are good: small commits, tests with each, FIX_LOG entries that say what is and is not verified, and the "routing unverified" wording kept intact.

## 2. The most important finding: dhclient is the wrong backend for the product

Your FIX_LOG records that **AppArmor's `dhclient` profile denied executing the hook from the source checkout and denied lease/PID files placed in `/tmp`**. You correctly left AppArmor enabled and called the hook directly instead.

Consequences:
- An installed product that relies on `dhclient -sf <hook>` would need an AppArmor local override or a hook installed in a path the profile permits. Editing another package's confinement is intrusive and fragile across distributions.
- Placing the script in a system hook directory (for example a `dhclient-exit-hooks.d` style location) would make it run for **every** interface's DHCP event on the machine, including your physical NIC. The hook refuses other interfaces, but it would still be a system-wide behavior change.
- ISC has announced end of maintenance for its DHCP software, and `dhclient` is often not installed by default on current desktops (see the earlier gap list).

**My recommendation: build a minimal DHCP client inside Sentry** (roughly DISCOVER, OFFER, REQUEST, ACK, renewal at about half the lease, release) bound to the VPN interface with `AF_PACKET` or `SO_BINDTODEVICE`. Reasons: no external dependency, no AppArmor interaction, full control over what is accepted, timeouts and cleanup, and the lease never reaches a shell. It needs `CAP_NET_RAW`, which the design already lists as conditional. It should be built around a fake socket in tests, like the rest of your code. Record this as the resolved DHCP-backend decision in `SENTRY_DESIGN.md` (it is listed there under unresolved decisions).

If you would rather keep an external client for a while, `dhcpcd` or `udhcpc` are the alternatives to evaluate, but I would test their confinement and availability on your target distributions before committing.

## 3. The hook: good prototype, with gaps to fix before its logic is reused

Good: fixed `ip` path, interface whitelist (`vpn_vpngate` only), `/8`–`/30` contiguous mask check, rejects unspecified/multicast/loopback/link-local addresses, network/broadcast address, overlap with **every other interface's** addresses and **every non-default route**, and relay-inside-lease check; only `ip -4 address replace/del` is ever run; DHCP routes, DNS and all other options are ignored; tests use a fake runner.

Gaps:

1. **`TIMEOUT` and `REBOOT` apply a lease.** In dhclient, those events can mean "using an old lease from the lease file". On a different relay that would apply a stale address from a previous session. Use a fresh, per-session lease file and treat `REBOOT`/`TIMEOUT` as unexpected, or drop them.
2. **No address lifetime.** `ip addr replace` without `valid_lft`/`preferred_lft` makes the address permanent. If the client or Sentry dies without a clean `EXPIRE`, the address stays forever. Apply it with `valid_lft`/`preferred_lft` set to the (clamped) lease time so the kernel removes it, and renew by re-applying. Add the lease-time clamp from my earlier list (a minimum and maximum).
3. **The relay-overlap check is skipped if `SOFTETHER_VPN_RELAY_IP` is unset** (fail-open). When the logic moves into Sentry, make the relay address mandatory input and fail closed.
4. **Hook failure does not stop dhclient from holding the lease.** A non-zero hook exit leaves dhclient believing it is bound while no address exists. Sentry must verify the interface state itself after acquisition, send `DHCPDECLINE` or release for a rejected lease, and report a distinct "lease rejected" outcome. (A built-in client makes this natural.)
5. **Cleanup depends on `old_*` variables** present in the environment of `EXPIRE/FAIL/RELEASE/STOP`. If they are missing the hook reports success having removed nothing ("no_previous_address"). The Sentry journal (addresses it applied) must be the source of truth for removal, not the event environment.
6. **Gateway is never validated.** It is ignored now (correct), but when routes arrive it must be checked to lie inside the lease subnet and not equal the client address.
7. **Hard-coded interface and `ip` path.** `vpn_vpngate` and `/usr/sbin/ip` are fine for a hook experiment; in Sentry take the interface from adapter correlation and resolve/validate the `ip` path at start.
8. **Extract the validator.** Move the lease-validation functions into a pure module (`sentry/lease.py`, no subprocess calls except an injected runner) so any backend, including a built-in client, uses the same tested rules.

## 4. Validation evidence and what is still missing

Recorded: relay `115.179.206.241:443`, lease `10.211.2.4/16`, gateway `10.211.254.254`, DNS options `10.211.254.254` and `8.8.8.8`, 3600 s; a capture tied the ACK to `vpn_vpngate`'s MAC and transaction ID; the hook applied the address; **3/3 pings** to the gateway sent through `vpn_vpngate` succeeded; the kernel added the connected `10.211.0.0/16` route; default route stayed via `eno1`; DNS unchanged; the `RELEASE` event removed the address and the connected route disappeared.

Note the address differed from the earlier observation on the same relay (`10.211.1.152` before), so addresses are per request and nothing may assume a fixed one.

Still missing (you listed some): a real **renewal** through the hook (and, for the built-in client, a renewal test with a fake server); a **second relay** (and ideally a third); a capture on **`eno1`** showing no DHCP packets left the physical interface; behavior when the lease **expires without a clean event** (this is where gap 2 matters); an **AppArmor-compatible** placement (or the decision above to avoid dhclient).

## 5. `lifecycle.py` (stale monitor cleanup)

Careful and well tested: private-directory and ownership checks, `lstat` plus inode comparison before unlinking, exact `monitor.py` plus `--socket` cmdline matching through `/proc`, UID checks, a PID start-time check to avoid PID reuse, no kill unless the GUI heartbeat is lost **and** the recorded GUI process is gone, and injected test doubles so no real process is signaled.

Comments:
- It is roughly 265 lines of code plus 331 lines of tests for a per-user development process that the root service will replace. It is finished and safe, so keep it, but **do not invest more here**; new effort belongs to the installed Sentry.
- A narrow remaining window exists between verifying a PID and sending `SIGTERM` (the start-time check mitigates reuse). Acceptable for a development helper.
- Consider not terminating a stale monitor while it reports `action_in_progress`; a half-finished connect batch would be left behind. Low priority.
- The GUI-instance marker plus peer-credential PID plus `/proc` start time is a sound liveness design and worth reusing as an idea when the root service tracks its authorized clients.

## 6. `SENTRY_DESIGN.md`: strong, with these comments

It covers threat model, one-time installer authorization, fixed API, state ownership, hardening, staged network ownership, install/upgrade/uninstall, and release gates. It lists my management-bypass concern explicitly. Specific suggestions:

1. **Resolve the management-password question with an experiment now.** As far as I know the SoftEther client management interface supports a password (`PasswordSet` in `vpncmd /CLIENT`, plus `RemoteEnable`/`RemoteDisable`); verify on your build. The harder part is handing that password to the privileged side without it appearing in a process argument list. The `vpncmd` password option is visible in `/proc/<pid>/cmdline`. This is a real argument for Sentry eventually using SoftEther's client RPC (`src/Cedar/Client.h`) instead of `vpncmd`, as your design already prefers.
2. **Transport trade-off.** D-Bus brings Polkit integration and introspection, but needs a D-Bus library in the root service and more moving parts. A group-restricted Unix socket in `/run/softether-sentry/` (mode `0660`, `root:softether-sentry`, with `SO_PEERCRED` checks) is much less machinery, matches your current tested protocol, and is equivalent in strength for "only these users may call fixed methods". My lean is: keep the socket first, move to D-Bus only if you need Polkit per-action authorization. Either way, keep the message schema shared so the tests carry over.
3. **Who owns the `vpnclient` lifecycle?** The doc says Sentry starts and stops it. Decide whether a packaged `softether-vpnclient.service` unit exists (and Sentry talks to systemd) or whether Sentry spawns `vpnclient` itself. This affects hardening options, restart ordering, and how crashes are handled.
4. **Journal protocol.** Specify write-ahead entries (record the intent, fsync, make the change, mark done) and **idempotent undo** for each entry type, so a crash at any step is recoverable.
5. **Supervising the DHCP child or loop.** If DHCP is done by a child process, define how it is tracked and killed; if built in, define renewal timers and what happens when renewal fails near expiry.
6. **IPv6 policy** still needs a decision (route, block, or ignore with a documented warning). Put it in the unresolved list.
7. **Pin scope** is listed as unresolved; I suggest per Linux user with a system-wide read-only default only if you really need shared pins.

## 7. Scope and structure notes

- `main.py` is **990 lines** again (it was 933): it absorbed favorites markers and notes while other logic moved out. Favorites notes and catalog-presence markers are fine small features, but they are not on the path to a working secure connection. **Pause new GUI features until the address milestone is in Sentry**, and set a line budget for `main.py` (for example under 700) enforced in review.
- Widen `mypy` beyond the 6 files as modules stabilize (`sentry/monitor.py` and `sentry_controller.py` first).
- The comments file committed in your repo is shorter than the current version (474 vs 572 lines in my copy); sync it when convenient.

## 8. Recommended next actions

1. **Decide the DHCP backend** (my vote: built-in client) and write it into `SENTRY_DESIGN.md`.
2. **Extract `sentry/lease.py`** from the hook, add the lifetime clamp, mandatory relay check, and `REBOOT`/`TIMEOUT` handling, with tests including hostile leases.
3. **Prototype the built-in DHCP client** (acquire, validate, apply with `valid_lft`, renew, release) against a fake server in tests, then against the live relay.
4. **Finish the live checks**: second and third relay, real renewal, `eno1` capture, lease expiry without a clean event.
5. **Integrate address-only into Sentry** (WP4): distinct `session` / `adapter` / `dhcp` / `reachability` outcomes, journal, gateway ping, UI phases, protocol bump; still labeled "connected, routing unverified".
6. **Run the management-password experiment** and decide the credential handoff before writing the root service.
7. **Decide transport and `vpnclient` ownership**, then update the design doc.
8. Hold GUI feature work; set the `main.py` budget; widen type checking.

---

# Decision record: DHCP backend for the VPN adapter

Status: **proposed by Claude, for your approval.** When you agree, copy this into `docs/linux-client-gui/SENTRY_DESIGN.md` under "Decisions" and remove "Select a DHCP backend" from the unresolved list.

## Context

After SoftEther establishes a session, the Linux client leaves the `vpn_vpngate` TAP adapter with no IPv4 address. The remote VPN Gate hub offers a DHCP lease (observed: `10.211.2.4/16`, gateway and DNS options included, 3600 s). Sentry must acquire that lease, apply **only the address** at first, renew it, release it, and clean up after any failure or crash. The lease comes from an untrusted relay, so every field is hostile input.

Constraints that shape the choice:
- The relay controls the lease contents. Gateway, DNS, search domains, static routes and every other option must be ignored in the address-only milestone and validated later.
- Cleanup must survive crashes, so Sentry must know exactly what it applied (journal) and must not depend on an external program's events.
- The tool must work without editing other packages' security policy (AppArmor) and without changing behavior for the user's other network interfaces.
- It must be available on the Debian/Ubuntu-family targets without asking the user to install extra software.

## Options considered

| Option | Decision | Reasons |
|---|---|---|
| **ISC `dhclient` with a hook script** | Rejected | Your live test showed AppArmor denied executing the hook from the checkout and writing lease/PID files in `/tmp`. Fixing that means editing a confinement profile or installing the hook in a system hook directory, which would run for *every* interface's DHCP events. ISC has announced end of maintenance, and the package is often absent on current desktops. A hook failure also leaves the client believing it holds a lease the system never applied. |
| **NetworkManager manages the adapter** | Rejected for now | NM would apply routes and DNS by default and would own the adapter's lifecycle, competing with Sentry's rollback journal. Behavior varies by version and configuration, and the adapter is currently unmanaged. Reconsider only if the route and DNS stages decide to delegate to NM. |
| **systemd-networkd** | Rejected | Only works where networkd is active; the target desktops use NetworkManager, so it would conflict or simply not run. |
| **`dhcpcd` or `udhcpc` (external client)** | Fallback | Closest alternatives. Neither is guaranteed present, each needs its own AppArmor/availability testing, and both still make Sentry depend on a child process whose state, lease options and cleanup it does not control. Use only if the custom client spike fails. |
| **Small DHCP client built into Sentry** | **Chosen** | One exchange on one virtual link to one hub is a small protocol subset. Sentry reads only the fields it needs and ignores the rest, validates the lease with its own tested rules, applies the address itself, and records it in the journal. No external dependency, no script, no AppArmor interaction, no orphaned child process, and renewal/release are driven by Sentry's own timers. |

## Decision

Build a minimal DHCPv4 client inside Sentry for the VPN adapter only.

Scope (and the limits that keep it small):
- One interface (the correlated SoftEther adapter), IPv4 only, one lease at a time.
- Accepts only: message type, offered address, subnet mask, lease time, server identifier. Everything else is discarded, including routers, DNS, domain, search list, classless static routes, NTP and vendor options.
- Sends DISCOVER, selects the first valid OFFER, REQUEST, accepts ACK, handles NAK, renews at about half the lease time (unicast to the server), rebinds if needed, releases on disconnect, and declines (`DHCPDECLINE`) a lease it rejects.
- Never sends or listens on any interface other than the VPN adapter.
- Not a general client: no hostnames, no client-id configuration, no IPv6, no multi-lease handling.

## Why this is acceptable risk

- **The risk is parsing untrusted packets.** Mitigation: strict length and bounds checks, a decoder that returns a typed result or raises, ignoring unknown options, a hard cap on packet size, and **fuzz/property tests** on the decoder. Python's memory safety removes the usual buffer-overflow class of bug.
- **The risk is subtle protocol mistakes (renewal timers, XIDs).** Mitigation: inject the clock and the socket, and test acquire, renew, rebind, NAK, expire, release against a fake server, then confirm on real relays.
- **The risk is scope creep.** Mitigation: the scope list above is the contract; options are added only with a recorded reason.

## Lease validation (shared, backend-independent)

Move the hook's rules into a pure module `sentry/lease.py` and apply them before anything is configured:
- address parses; mask is contiguous with prefix `/8` to `/30`;
- address is not unspecified, multicast, loopback, link-local, network or broadcast;
- subnet does not overlap any other interface's address, any non-default route, or the relay IP (the relay IP is **mandatory** input; fail closed if missing);
- gateway (later stage) lies inside the subnet and is not the client address;
- lease time is clamped to a minimum and a maximum (suggested starting values: 5 minutes to 24 hours; tune after observing relays);
- apply with `ip -4 address replace <addr>/<prefix> dev <iface> valid_lft <n> preferred_lft <n>` so the kernel removes the address itself if Sentry dies; record it in the journal first (write-ahead), then apply.

## Consequences

- Sentry needs a privilege to bind and send DHCP on the adapter. **Correction to something I said earlier:** I suggested `CAP_NET_RAW` is probably not needed. That depends on the transport and kernel. Binding a UDP socket to port 68 and binding it to a device (`SO_BINDTODEVICE`) and sending broadcast (`SO_BROADCAST`) are privileged on some kernels, and an interface with no address cannot receive a unicast reply, so the client must set the broadcast flag or use a packet socket. Treat the capability list in the systemd unit as **to be confirmed by the spike**, not decided. Keep `AF_PACKET` as the fallback transport.
- Possible port conflicts with other DHCP clients bound to port 68 on other interfaces; the spike must check this on a machine running NetworkManager.
- The existing `dhclient_address_hook.py` is kept as an experiment record and as a source of tested rules, not as product code. Its validators move to `sentry/lease.py`.

## Build and acceptance steps

1. **Extract `sentry/lease.py`** from the hook with the changes above (`REBOOT`/`TIMEOUT` concepts disappear because there is no lease file; mandatory relay IP; lifetime clamp). Tests include hostile leases: overlapping subnet, gateway equal to client address, oversized or tiny lease time, extra routing options present, wrong prefix.
2. **Packet codec (`sentry/dhcp_packet.py`):** build DISCOVER/REQUEST/RELEASE/DECLINE, parse OFFER/ACK/NAK. Property tests (round-trip) and fuzz tests (random bytes never crash and never return an unvalidated field).
3. **State machine (`sentry/dhcp_client.py`)** with injected socket and clock, tested against a fake server: normal acquire; no offer (timeout); NAK; ACK with a rejected lease (decline, report `lease_rejected`); renewal at about half the lease; renewal failure near expiry; release on disconnect.
4. **Transport spike** on your machine: confirm which of UDP-with-broadcast-flag or `AF_PACKET` works on the VPN adapter while NetworkManager is running, record the capabilities needed, and confirm via capture on `eno1` that **no DHCP packets leave the physical interface**.
5. **Live runs** on at least three relays: acquire, apply, gateway ping through the interface, renew, release, plus an unclean exit (kill Sentry) and a check that `valid_lft` removed the address.
6. **Integrate into `connect_vpngate`/`disconnect_vpngate`** (WP4) with the distinct outcomes `no_session`, `no_adapter`, `dhcp_timeout`, `dhcp_nak`, `lease_rejected`, `address_applied`, and a gateway reachability result; bump the protocol version; keep the UI at "connected, routing unverified".

## What would change this decision

- The transport spike shows the custom client cannot coexist with NetworkManager's DHCP sockets without privileged workarounds that the design does not accept.
- A relay population uses DHCP behavior the minimal client cannot handle (for example only unicast replies, or vendor-specific requirements).
- Maintenance cost proves higher than expected. Then fall back to `dhcpcd` (configured to ignore routes and DNS), after confirming it is available and permitted by confinement on the target distributions.

## Other decisions recorded alongside this one

- **Keep `vpncmd` for SoftEther control for now;** plan the move to the client RPC in `src/Cedar/Client.h` when the management password handoff (design doc, section 6.1 above) is designed.
- **Network ownership order stays:** address only, then relay host route and split default route, then DNS, then watcher, then lockdown. No route, DNS or firewall change is part of the DHCP work.
- **Pause new GUI features** until the address-only milestone is integrated.

---

# Review of commits `13a88ae`, `7eb3d18`, `abe2031` (2026-12-22): built-in DHCP client

Method: fetched `abe2031`, ran the suite myself (**157 tests pass, `ruff` clean, `mypy` clean on 6 files**), read `sentry/lease.py`, `dhcp_packet.py`, `dhcp_client.py`, `dhcp_address.py`, `dhcp_lifecycle.py`, the hook diff and the FIX_LOG entries, and checked the packet-size assumption against SoftEther's own DHCP server code. I did not run anything against a live relay.

## Verdict

**No blocking errors.** This is solid, careful work and it follows the decision record closely. One real validation bug, one design trap that the tests cannot catch yet, and several smaller protocol items. Nothing here needs to be undone.

## What matches the decision record

- `lease.py` is the shared validator; the hook now imports it. Relay IP is **mandatory** (fail closed); lifetime below 5 minutes is **rejected** (stricter than my clamp suggestion, fine) and above 24 h is clamped; subnet-overlap check is separate and injectable.
- The hook refuses `REBOOT` and `TIMEOUT` events as stale-lease events.
- `dhcp_packet.py`: bounded length (300 to 1500 bytes), cookie check, required end marker, truncated and **duplicate** options rejected, only the options it needs are returned, client messages encoded with strict per-type rules. I checked that SoftEther pads its own DHCP replies to `DHCP_MIN_SIZE` = 300 (`src/Mayaqua/TcpIp.h`), so the 300-byte minimum is compatible with VPN Gate hubs.
- `dhcp_client.py`: one interface, `SO_BINDTODEVICE`, injected socket/clock/xid, offers validated *before* requesting, ACK re-validated, server-identity and address-change checks between OFFER and ACK, caps on rejected offers and ignored packets, renew (unicast), rebind (broadcast), release.
- `dhcp_address.py`: write-ahead journal (`applying`, `active`, `releasing`), atomic write with `fsync` of file and directory, mode 0600, address applied with `valid_lft`/`preferred_lft`, address verified after applying, removal verified, recovery from any journal state.
- `dhcp_lifecycle.py`: T1 (1/2), T2 (7/8), retries capped by expiry, NAK or rejected lease or server change removes the address, expiry removes it locally, no threads, injected clock.
- FIX_LOG is honest: the supervisor is not yet called by the monitor, transport and capability validation is outstanding, and no live network state changed.

## Issues, in priority order

### 1. Subnet-mask validation accepts an inverted mask (real bug, small fix)

I ran `parse_ipv4_lease` with mask `0.0.255.255`: it is **accepted as `/16`**. Python's `ipaddress` treats that form as a host mask, so the code's check for a valid mask passes. A hostile server can therefore send a malformed mask and still get a lease accepted. Fix: parse the mask as a 32-bit integer and require contiguous leading ones (and at least `/8`, at most `/30`), reject everything else, and add `0.0.255.255` and `0.0.0.0` to the hostile-lease tests. The same applies anywhere the old hook-style `IPv4Network("0.0.0.0/<mask>")` trick still exists.

### 2. The production `network_snapshot` does not exist yet, and it is a trap

The client takes a `network_snapshot` callable for the overlap check, but nothing in the repo implements it outside tests (grep finds only the parameter). On every **renewal and rebind** the client re-validates the ACK with that snapshot. If the real snapshot includes the VPN adapter's own address and its connected `10.211.0.0/16` route, the renewed lease will "overlap" itself, be rejected as `subnet_overlap`, and the lifecycle will **remove the address at the first renewal** (it treats `lease_rejected` as fatal). Fake snapshots in unit tests will never show this.

Required: implement the snapshot (reuse the hook's `_existing_networks` logic), **exclude the VPN adapter's own addresses and routes** (by interface), and add a test that builds the snapshot from realistic `ip -j` output containing the active VPN interface and then renews successfully.

### 3. `DhcpClient` protocol details

- **No retransmission.** One DISCOVER, one 8-second wait. A single lost packet fails the connection. Retry with backoff (for example sends at 0, 2, 4 seconds inside the window), reusing the same `xid`.
- **`DHCPDECLINE` for an unwanted OFFER is not protocol-correct.** DECLINE is for an address the client received in an ACK and found unusable. For a rejected OFFER, simply do not send a REQUEST. Keep DECLINE for rejected ACKs only.
- **Reply source is ignored** (`_source` is discarded). For unicast replies (renewals) require the source address to equal the recorded server identifier; log a warning if an OFFER/ACK arrives from a source different from its own server-identifier option.
- **`yiaddr` fallback.** `parse_packet` uses `ciaddr` when `yiaddr` is zero. For an OFFER or ACK, a zero `yiaddr` is invalid; falling back to `ciaddr` means a renewal ACK that omits the address would compare equal to the bound address and pass. Reject OFFER/ACK with `yiaddr == 0.0.0.0`.
- **Other clients on the same virtual hub can spoof replies.** The `xid` and MAC match only identifies the exchange; anyone on that L2 segment sees the broadcast. The existing server-identifier consistency checks are a good partial mitigation; add the source check above and log a changed server on rebind (the RFC allows another server to answer a rebind, but on an untrusted hub it should be noticed).
- **Port 68 sharing** with the host's other DHCP clients is still unverified (the transport spike). Capture and test with NetworkManager running before relying on `0.0.0.0:68` bound to the device.

### 4. Lifecycle ordering and timing

- **`stop()` order is right** (remote RELEASE first, while the address and connected route still exist, then remove the address). **`start()`'s failure path is not:** it calls `address_manager.recover()` first and `client.release()` second, so the release is sent after the address and route are gone and will usually fail (reported only as a cleanup message). Where the address was applied but verification failed, release first, then recover; where it was never applied, the server lease can only expire.
- **Lease start time.** T1/T2/expiry are measured from after `apply()` finishes. The lease actually starts when the REQUEST was sent. Capture `monotonic()` before sending the REQUEST (inside `DhcpLeaseGrant`) and compute timers from it. The difference is seconds, but expiry should be conservative.
- **Caller obligations.** `poll()` can raise `AddressManagerError` (for example from `release()` during expiry or rejection) and `LeaseLifecycleError`; the event loop must catch them and leave the system in a defined safe state, and it must define the policy after `REJECTED`/`EXPIRED` (re-acquire, reconnect the VPN session, or surface the failure).
- **Production capability and ownership** are still a design item: the code assumes the privileges of the future root Sentry, and `IP_COMMAND = "/usr/sbin/ip"` is still hard-coded (check it exists at start).

### 5. Smaller points

- `DhcpClient.release()` sends with `broadcast=False` to the server's unicast address; good, but it only works while the address is applied (same ordering point as above).
- No DHCP client-identifier or hostname option is sent, which is good for privacy; keep it that way and say so in the docs.
- The journal directory is created with `0o700` but an existing directory's ownership and mode are not verified; add the same owner/mode checks you wrote for `lifecycle.py` when it moves to `/var/lib`.
- Lease rejection below 300 seconds means a hub that offers short leases will always fail. That is safe; just make sure the UI message says why.

## What to do next (in order)

1. **Fix the mask validation** and add the hostile-mask tests (issue 1).
2. **Write the real `network_snapshot`** excluding the VPN adapter, with a realistic-output renewal test (issue 2).
3. **Protocol fixes**: DISCOVER retransmission, no DECLINE for offers, source check, reject zero `yiaddr` (issue 3).
4. **Lifecycle fixes**: release-before-recover ordering and request-time lease start (issue 4).
5. **Transport spike on your machine** (the open item in FIX_LOG): with NetworkManager running, connect to a relay and run one real acquire through `DhcpClient` against the live hub, apply with `DhcpAddressManager`, ping the gateway through the interface, force a renewal (temporarily scale the timers in a test harness rather than waiting 30 minutes), release, and capture on `eno1` to confirm no DHCP packets left the physical interface. Record which capabilities were actually required.
6. **Run a controlled live test of `valid_lft` expiry** (kill the process after apply and confirm the kernel removes the address when the lifetime ends; use a short lifetime in a test harness only).
7. Then proceed to the integration step (WP4): call the lifecycle from the monitor behind a feature flag, with the distinct outcomes `no_session`, `no_adapter`, `dhcp_timeout`, `dhcp_nak`, `lease_rejected`, `address_applied`, and keep the UI at "connected, routing unverified".

---

# Review of commits `822ed38` and `67da350` (2026-12-23): live DHCP validation, packet transport, doc updates

Method: fetched `67da350`, ran the suite myself (**170 tests pass, `ruff` clean, `mypy` clean on 18 files**), read the full FIX_LOG additions, the diffs for `dhcp_client.py`, `dhcp_packet.py`, `monitor.py`, `lifecycle.py`, `dhcp_lifecycle.py`, the roadmap and `SENTRY_DESIGN.md` changes, and the `dhcp_client.py` transport code in full. I did not run anything live; the live results below are the ones you recorded in FIX_LOG. I did not read `HANDOFF.md` or `manual_dhcp_transport_probe.py` line by line.

## Verdict

**No blocking errors, and this is the most valuable stretch of work so far because it replaced assumptions with live evidence.** The docs are accurate: they keep saying "not run live", "manual probe", "immediate renewal only", and "no route or DNS changed". Several of my earlier warnings were confirmed by your own tests, and one of my claims was wrong; both are below. The remaining issues are mostly the unfinished items from my previous review plus one new hang risk in the packet transport.

## Where I was right and where I was wrong

- **Wrong: "SoftEther pads DHCP replies to 300 bytes."** I read `DHCP_MIN_SIZE = 300` in `src/Mayaqua/TcpIp.h` and the padding code in `Virtual.c`, and told you your 300-byte minimum was compatible. Your capture showed a valid **290-byte** OFFER from a VPN Gate relay, so the decoder rejected real replies and the first probe timed out. You found it with a live capture and fixed it (`DHCP_MIN_REPLY_BYTES`, with tests for the observed 290-byte offer and a minimal NAK). Lesson recorded: reading the server source is not a substitute for the capture, and the relay may not run the stock virtual DHCP code path. Keep decoder bounds as loose as the protocol allows and validate the *fields*, not the padding.
- **Right: the self-overlap trap.** I predicted that the production snapshot would see the VPN adapter's own connected route and reject its own renewal. Your first live `--renew-once --apply-address` hit exactly that (`10.240.0.0/16` on `vpn_vpngate`). The fix, excluding only the target adapter's connected route when it exactly matches one of its own addresses and keeping every other route in the overlap check, is the right narrow fix.
- **Resolved: the capability question.** The built-in client now needs `AF_PACKET`, which needs **`CAP_NET_RAW`** (the root Sentry will have it; put it in the unit's capability list explicitly with `CAP_NET_ADMIN`). The UDP/68 route failed live: the Discover left with the physical LAN address as source (`192.168.1.116`) and the Python socket never received the offer. Moving to interface-bound packet sockets with source `0.0.0.0` was necessary, not just a preference.

## What is good

- Live evidence recorded for: offer-only probe, full ACK and release, address apply and exact removal, immediate renewal on **two relays**, and a capture showing **no DHCP packets on `eno1`**. Each stage is a separate opt-in probe mode (`--acquire-release`, `--apply-address`, `--renew-once`), which is exactly how risky changes should be validated.
- The `AF_PACKET` byte-order bug (protocol number converted twice) was found and explained precisely in the log.
- `AccountRetrySet /NUM:0` and `AccountStartupRemove` are now part of the connect batch, so a failed GUI attempt cannot keep retrying in the background or auto-connect at boot. Correct and well documented.
- IPv6 adapter-address and default-route diagnostics are read-only and clearly labeled as not protection.
- `action_in_progress` now protects an old monitor from being killed mid-request; the lifecycle code requires a version-checked `gui_process_alive` before terminating.
- `SENTRY_DESIGN.md` decisions now match the earlier discussion: group-restricted Unix socket with `SO_PEERCRED` and per-request UID checks, per-user pins keyed by UID, a write-ahead idempotent undo journal, built-in DHCP, and a package-owned `softether-vpnclient.service` unit. It also records that `PasswordSet` with an argument would expose the password in the process list.
- Tooling: ruff now includes Bugbear/pyupgrade/simplify rules; mypy covers 18 files including the monitor and DHCP modules.

## Open issues (the transport code is new; items 1 to 3 are the ones to fix first)

1. **The packet receiver can hang past its deadline (new).** `DhcpClient._receive` computes a deadline and sets a socket timeout for each call, but `_LinuxPacketSocket.recvfrom` contains its own `while True` loop that silently discards every frame that is not DHCP. That inner loop never checks the deadline or counts frames. On a shared virtual hub, other clients' IPv4 broadcast traffic (or a hostile member) arriving more often than the timeout keeps the loop alive indefinitely, so an acquire, renew or release can block Sentry's request thread. Fix: pass the deadline into the transport (or make it return control to `_receive` after every frame), add a frame-count cap, and add a test that feeds endless non-DHCP frames and expects a timeout.
2. **Subnet-mask validation still accepts an inverted mask.** I re-ran it: `0.0.255.255` is **accepted** (parsed as `/16`); `255.0.255.0` and `0.0.0.0` are correctly rejected. `lease.py` was not changed in these commits. Parse the mask as a 32-bit integer and require contiguous leading ones, then add the hostile-mask tests.
3. **No DISCOVER retransmission.** One DISCOVER and one 8-second wait; a single lost frame fails the connection. Retry with backoff inside the window, same `xid`.
4. **`DHCPDECLINE` is still sent for an unwanted OFFER.** DECLINE belongs only after an ACK you cannot use. For a rejected OFFER simply do not send a REQUEST.
5. **Reply source is ignored** (`_source` discarded). Require the source address of renewal replies to equal the recorded server identifier, and log when an OFFER's source differs from its own server-identifier option. Also log a changed server on rebind.
6. **`yiaddr == 0` falls back to `ciaddr`** in `parse_packet`. An OFFER or ACK with no `yiaddr` is invalid; reject it instead of reusing the client's own address.
7. **Unicast frames use a broadcast destination MAC.** The raw sender always writes `ff:ff:ff:ff:ff:ff` even for renewals and releases to the server's unicast IP. It works on the observed hubs, but it is non-standard and makes your renewal visible to every client on the hub. Resolve the server's MAC from the OFFER's source MAC (the cooked receive socket exposes it) and use it for unicast messages.
8. **Lifecycle timing and ordering (from last review, unchanged):** timers start after `apply()` rather than when the REQUEST was sent, and `start()`'s failure path still removes the address before sending DHCPRELEASE. `stop()` has the right order.
9. **The probe is a manual tool inside the `sentry` package.** Make sure packaging does not install it as an executable entry point for ordinary users, and that it can never be invoked through the Sentry API.

## Important consequence for the lockdown design

`AF_PACKET` raw sends **bypass netfilter's output hooks**, and the cooked receive socket sees frames **before** the firewall's input chain. That is good news: the DHCP exchange on `vpn_vpngate` will keep working under a default-drop firewall without any DHCP exception rules, so lockdown does not need to open UDP 67/68 on the tunnel interface. It also means the firewall will *not* protect against anything Sentry itself sends over packet sockets, so keep that code path minimal and reviewed.

## Where the project actually stands

- **The GUI's Connect button still produces no usable network.** `monitor.py` contains no reference to the DHCP modules (I grepped). The built-in client, address journal and lifecycle supervisor are validated by the manual probe only. A user clicking Connect gets a SoftEther session with no address, no routes and no DNS, exactly as before.
- Live-verified: offer, ACK, release, address apply and exact removal, immediate renewal, on two relays. **Not verified:** timed T1/T2 behavior, rebind, unclean expiry (`valid_lft` removal after a crash), a third relay, the installed service's sandbox and capabilities, and any behavior with NetworkManager actively managing a different interface at the same time.
- Not started: relay host route, default routing through the tunnel, DNS, egress verification, route/link watcher, root service, firewall lockdown.

---

# Recommended path to a complete VPN, then the lockdown

## A. Finish and harden the DHCP stage (small, do first)

1. Fix open issues 1 to 6 above (receiver deadline, mask, retransmit, no decline for offers, source check, `yiaddr`), each with a failing test first.
2. Ordering/timing fixes (issue 8) and unicast MAC (issue 7).
3. Outstanding live checks with a **scaled-timer harness** (inject the clock so T1/T2 happen in seconds rather than 30 minutes): timed renewal, rebind, NAK, server vanishing, unclean expiry with a short `valid_lft`, a third relay, and a capture on `eno1` for each.

## B. Integrate address handling into the connect flow (WP4)

4. Correlate the SoftEther adapter with its OS interface instead of using `vpn_vpngate` as a constant.
5. After "Session Established", run the lifecycle supervisor in the monitor behind a feature flag. Report distinct outcomes: `no_session`, `no_adapter`, `dhcp_timeout`, `dhcp_nak`, `lease_rejected`, `address_applied`, plus a gateway-reachability result (ping through the interface).
6. On disconnect, failed connect, expiry, rejection, and crash recovery: send RELEASE first, then remove only the journaled address.
7. New GUI phases (for example "connected, no address", "connected, address only"), protocol bump, and the dashboard still labeled "routing unverified".

## C. Root Sentry service skeleton (before routes and firewall)

Neither routes nor firewall rules can be managed safely from the per-user prototype. Build, in this order:
8. `softether-sentry.service` as root with a group-restricted socket in `/run/softether-sentry/` (mode `0660`, dedicated group), `SO_PEERCRED` plus per-request UID authorization, fixed absolute paths, a root-owned state directory for the journal and pins, and a minimal capability set (`CAP_NET_ADMIN`, `CAP_NET_RAW`; add others only when a test proves they are needed).
9. The package-owned `softether-vpnclient.service` unit and Sentry control of it through systemd.
10. The management-password experiment from the design doc (prompt-based handoff, never an argument), then move account setup and connection to the protected interface.
11. Move the existing actions onto the service one at a time, keeping the message schema and tests.

## D. Make the tunnel carry the traffic

12. **Relay host route** before anything else: record the physical route (`ip -j route get <relay>`), add `<relay>/32` via the physical gateway, journal it.
13. **Tunnel default**: two routes, `0.0.0.0/1` and `128.0.0.0/1` via the lease's gateway on the tunnel interface, never deleting the original default; verify with `ip route get` for a public address and for the relay; roll back from the journal.
14. **DNS**: apply to the tunnel interface through `resolvectl` (`dns`, `domain '~.'`), flush caches, revert on disconnect; decide relay DNS versus a resolver you choose; report "DNS not managed" on unsupported setups.
15. **IPv6**: decide and implement either routing through the tunnel or blocking. VPN Gate relays are IPv4-only in practice, so the expected answer is block.
16. **Egress and MTU verification**: bind a check to the tunnel interface, compare the observed public address with the pre-connect one, verify a DNS lookup through the tunnel, test a large packet path and set MSS clamping or MTU if needed. Only after this passes does the UI leave "routing unverified".
17. **Route/link watcher** (netlink or `ip monitor`): re-assert the relay route when the physical network changes, detect tunnel or adapter loss, reconnect with backoff.

## E. Lockdown (kill switch): design for "VPN drops, everything stops, tell the user"

Goal as you stated it: all traffic goes through the VPN; if the VPN server disconnects, **all other traffic is blocked**, and the user is told the VPN is disconnected. The key design principle: **routes alone cannot do this.** When the tunnel interface disappears, its routes disappear and the normal default route on `eno1` takes over, so traffic leaks. Only a firewall policy that stays in the kernel independently of the tunnel and of any user-space process enforces "stop".

### E.1 Firewall shape (nftables, Sentry-owned table)

- One dedicated table, `table inet softether_sentry`, covering IPv4 and IPv6 with a **drop policy** in its own base chains (`output`, `input`, `forward`). Because other tables (UFW, firewalld, Docker) are evaluated independently and a verdict of `drop` in any of them wins, our table can only *add* restrictions. That is the right property for coexistence: it never touches their rules. (The limit: we cannot override *their* drops, so a user firewall that blocks the relay will block the tunnel; Sentry must report that rather than fight it.)
- Allowed while locked, and nothing else:
  - loopback;
  - traffic to and from the **tunnel interface** (the correlated adapter name);
  - outbound **TCP to the relay IP and SoftEther port** (and the matching replies) so the tunnel can be established or re-established. Optionally restrict this to `meta skuid 0` so only the root `vpnclient` can use the bootstrap path, not user processes;
  - optionally, DHCP on the *physical* interface so the machine can keep its local lease (a user setting, default on);
  - optionally, the local subnet (a user setting, default **off**, because LAN access is a deliberate exception).
- IPv6 has no exceptions except loopback and the tunnel; **forwarded traffic** (containers, VMs, hotspot) is dropped; say so in the UI because it surprises users.
- A sketch (untested, interface and addresses are placeholders; generate it from a fixed template with validated values, never from free-form strings):

```
table inet softether_sentry {
  chain output {
    type filter hook output priority filter; policy drop;
    oifname "lo" accept
    oifname "vpn_vpngate" accept
    meta skuid 0 ip daddr 219.100.37.118 tcp dport 443 accept
    udp sport 68 udp dport 67 accept          # optional: physical DHCP
  }
  chain input {
    type filter hook input priority filter; policy drop;
    iifname "lo" accept
    iifname "vpn_vpngate" accept
    ip saddr 219.100.37.118 tcp sport 443 ct state established accept
    udp sport 67 udp dport 68 accept          # optional: physical DHCP
  }
  chain forward { type filter hook forward priority filter; policy drop; }
}
```

  The relay rule deliberately does not name the physical interface, so Wi-Fi/Ethernet changes do not break reconnection. Check it with `nft -c -f` before loading and load it as one atomic transaction.

### E.2 State machine and order of operations

| State | Firewall | What the user sees |
|---|---|---|
| Protection off | none of ours | "Unprotected" |
| Locked, connecting | table loaded, only bootstrap allowed | "Lockdown on. VPN not connected. Internet blocked." |
| Protected | same table; tunnel carries traffic, verified | "VPN connected. Internet protected via [relay]." |
| VPN lost | table unchanged (this is the point) | **"VPN disconnected. All network traffic is blocked."** with Reconnect, Choose another server, Release protection |
| Released | table deleted (ours only) | "Protection released. Internet is unprotected." |

Order: **load the lock first**, then connect, then address, relay route, tunnel default, DNS, verify, and only then report "Protected". Never remove the lock automatically. Release is a separate, explicit, confirmed action that deletes only Sentry's table.

### E.3 Survive failures, including Sentry's own

- **GUI crash or exit:** nothing changes; rules live in the kernel. The next GUI start asks Sentry for state and shows the blocked banner.
- **Sentry crash or restart:** rules persist; on start Sentry **adopts** the existing table (matches by table name and journal entry), verifies it matches the expected ruleset, and never opens traffic as a side effect of starting.
- **`vpnclient` restart or tunnel loss:** the lock stays; Sentry reconnects with backoff to the same relay.
- **Someone flushes the ruleset** (some distributions' `nftables.service` begins with `flush ruleset`, and some tools run it on reload): the lock would vanish. Sentry should (a) re-verify the table on a timer and on netlink events and reapply it, reporting "protection uncertain" in the gap, and (b) evaluate the nftables **`owner`** table flag (newer kernels and `nft` versions), which makes the table untouchable by other processes' `flush ruleset`. Check version support and the exact `persist` semantics on your target kernels before relying on it.
- **Reboot:** by default the lock is gone. Provide an opt-in **"always-on" mode**: a tiny blocking-only ruleset loaded early in boot by a systemd unit ordered before the network comes up, so the machine never has unprotected network between boot and the VPN. State this choice clearly in the UI, because it makes an unconfigured laptop appear to have no network at all.
- **Relay dies:** the machine stays blocked. The user chooses another relay explicitly; Sentry adds *that* relay's IP to the allow rule (and removes the old one). The catalog cannot be refreshed while locked except through a working tunnel, so the cached list is used, which the docs already state. A user-configured failover list is optional and widens the bootstrap hole, so it must be an explicit setting.

### E.4 Telling the user

- Sentry pushes a `vpn_lost` event to the GUI over the socket; the GUI shows a prominent, persistent banner and tray state, wording as in the table, plus a desktop notification.
- **If the GUI is not running**, the user would just see a dead network with no explanation. The root Sentry should notify logged-in users through logind and their session bus (root can address `/run/user/<uid>/bus`), and also write to the journal. Prototype this early; it is the difference between a kill switch and a mysterious outage.
- A command-line fallback (`softether-sentryctl status` and `release`) and a documented emergency step (`nft delete table inet softether_sentry`, run as root) so nobody gets locked out.

### E.5 Safety valves while developing

- Never enable lockdown from the per-user prototype; it needs the root service.
- In development builds give the lock a **dead-man timer**: automatically release after a few minutes unless the developer confirms. Test first in a **network namespace or VM**, not on your daily machine.
- Add a hidden "release all" path that does not depend on the GUI or on network access.

### E.6 Tests for lockdown

- Golden-text tests of the generated ruleset and strict validation of every substituted value (IPv4 literal, port integer, interface name regex).
- Netns tests: with the lock loaded and the tunnel interface removed, assert that **no packet reaches the physical interface** except the bootstrap traffic; assert that pre-existing UFW or firewalld tables are byte-for-byte unchanged after load and after release; assert adoption after killing and restarting Sentry; assert reapplication after `nft flush ruleset`.
- The leak harness from the earlier section: packet capture on the physical interface during connect, steady state, tunnel loss, reconnect, suspend/resume, network switch, and reboot with always-on mode.

### E.7 Where lockdown fits in the order

The *blocking-only* ruleset does not depend on routes, DNS or verification, so it can be built and tested in a namespace as soon as the root service skeleton (section C) exists, in parallel with section D. What must wait for D is the **"Protected" claim** and the *automatic* lock-before-connect flow, because the lock must never be applied before the connect path knows how to open the tunnel through it. Do not call the product protected until egress, DNS, IPv6 and the loss-of-tunnel tests all pass; until then keep the wording "connected, routing unverified".

## F. Suggested order of work

1. Fix the DHCP transport items (A), then finish the live checks.
2. Integrate the address stage into connect (B).
3. Root Sentry service skeleton (C); develop the lockdown ruleset module and its netns tests in parallel.
4. Routes, DNS, IPv6 policy, verification, watcher (D).
5. Lockdown integration, notification path, always-on option, leak harness (E).
6. Packaging, then an independent security review before any "protected" wording.

---

# Findings from a live `AccountStatusGet` (2026-12-23, relay `219.100.37.104:443`)

Source: output you pasted from `/usr/local/vpnclient` (`vpncmd` 4.44 build 9807; `vpnclient` runs as root with working directory `/root`, `hamcore.se2` lives beside the binaries in `/usr/local/vpnclient`).

What it shows:
- Session established; one TCP connection; server is SoftEther VPN Server **4.32 build 9729**; compression off; QoS off.
- **Encryption: `AES128-SHA`.** That is an RSA-key-exchange CBC suite with no forward secrecy. Acceptable for a throwaway public relay (the relay operator is already trusted with the traffic), but not what you want for a server you control. For custom profiles, expose cipher selection (`AccountCipherSet` in `vpncmd`; verify the exact name and options on your build) and recommend an ECDHE/AEAD suite on your own server.
- **UDP Acceleration is Supported: Yes, Active: Yes.** The data path is partly UDP to the relay, not just the TCP 443 connection.
- Adapter counters: outgoing unicast packets **0**, outgoing broadcast **29**, incoming unicast **13**. Consistent with "link up, nothing configured": only broadcasts leave the adapter and no normal traffic flows through it.

## Consequences for the lockdown design (correction to my earlier sketch)

My nftables sketch allowed only **TCP to the relay IP and port**. With UDP acceleration active, that rule set would drop the UDP data path. SoftEther would probably fall back to the TCP connection, but the behavior would be unpredictable and slower. Decide explicitly, per profile:
1. **Disable UDP acceleration** for the app-managed profile (check `AccountDetailSet`/`AccountCreate` help for the exact option on your build) so the firewall only needs TCP to the relay. This is my recommendation for the first lockdown version: fewer holes, predictable rules, and it matches the Windows client's route-tracking code, which has to add extra host routes for the NAT-T/UDP peer when acceleration is on.
2. Or **allow UDP to the relay IP** (any port, because the acceleration port is negotiated) and add the matching host route. More performance, a wider bootstrap hole.

Either way, record the choice in `SENTRY_DESIGN.md`, and make the lockdown tests assert that no UDP leaves the physical interface except to the relay when option 2 is chosen.

## A safe way to prove the data path before touching the system default route (proposed, not yet implemented)

Today no command can prove traffic crosses the tunnel, because the probe applies and removes the address in one run. Add a `--hold SECONDS` mode to `manual_dhcp_transport_probe.py` that keeps the validated address (journaled, with `valid_lft` set) until the timer ends or Ctrl-C, then releases and cleans up as it does now.

While it holds, use **source-based policy routing**, which affects only traffic that originates from the VPN address and leaves your main default route alone (untested sketch; substitute the real address and gateway):

```bash
VPNADDR=10.239.x.y            # address printed by the probe
GW=10.239.254.254             # server/gateway from the lease
sudo ip route add default via $GW dev vpn_vpngate table 100
sudo ip rule add from $VPNADDR lookup 100
curl --interface $VPNADDR http://1.1.1.1/cdn-cgi/trace    # 'ip=' should be the relay's public address, not yours
ip route get 1.1.1.1 from $VPNADDR
# cleanup
sudo ip rule del from $VPNADDR lookup 100
sudo ip route del default table 100
```

Why this is safe and informative: the relay's own packets still use the main table (no loop), your normal traffic is untouched, and a changed `ip=` value in the trace proves the relay is carrying and NATing the traffic. Also compare `Outgoing Data Size` and unicast packet counters in `AccountStatusGet` before and after. Remember that `1.1.1.1` is a third-party service; use it only as a test.

This experiment is exactly the first half of the route stage (WP6): it checks the gateway, NAT, and MTU behavior of the relay before Sentry takes responsibility for system routes. Record the results in FIX_LOG.

---

# Review of commits `8199dc2` … `21f0c53` (2026-12-24): managed Sentry service, DHCP in the connect path, route planner

Method: fetched `21f0c53` (14 commits, 39 files, +2,602/-152), ran the suite myself (**242 tests pass, `ruff` clean, `mypy` clean on 21 files**), and read `system_service.py`, `systemd/softether-sentry.service`, `route_plan.py`, the `monitor.py`, `lease.py`, `dhcp_client.py` and `dhcp_packet.py` diffs, the `network_session.py` poll/stop paths, and the FIX_LOG, ROADMAP and SENTRY_DESIGN changes. I did not read the GUI/controller diffs in detail or `HANDOFF.md`, and I ran nothing live.

## Verdict

**No blocking errors, and this is the biggest step so far:** a root-owned managed Sentry now exists, the DHCP lifecycle is wired into Connect/Disconnect, and a manual live run on your host acquired and applied `10.239.96.44/16` through it and removed the address on disconnect. The docs remain accurate ("one host", "not packaged", "no route, DNS or firewall"). The issues below are about robustness, a few items carried over from earlier reviews, and what must exist before routes are applied.

## What is good

- **Adapter name correction.** You found that `NicGetSetting` is unsupported on Linux (SoftEther error 33), confirmed it in the source, and switched to Cedar's naming rule (`vpn_` plus the lowercased adapter name, truncated to 15 characters) with a link-up check. A real example of a live test beating an assumption. The socket version was bumped so a stale monitor could not be reused.
- **Fail-closed managed startup.** Recovery must leave the DHCP owner idle before the socket is exposed; a failure removes only the socket the process created and exits non-zero with the reason on stderr (journal). Orderly stop releases the lease and removes the exact journaled address before closing the socket.
- **Authorization.** Per-request check of `SO_PEERCRED` UID against current group membership, root allowed, errors in lookup treated as "unauthorized". The socket is created inside a `0750 root:softether-sentry` directory and only chowned/chmod'ed `0660` after recovery succeeds, so there is no window where it is reachable.
- **Serialization.** One reentrant lock across start, poll, stop and recovery, with a test proving stop waits for an in-flight poll.
- **Disconnect order is right:** DHCP release and address removal happen before `AccountDisconnect`. Reconnecting to a different relay cleans the old lease first and aborts if cleanup fails.
- **Route planner** is pure and strict: usable-unicast IPv4 checks, valid interface names, physical and tunnel interfaces must differ, lease prefix `/8`–`/30`, relay must not lie inside the lease subnet, gateway must be inside the subnet and not the network or broadcast address. The relay pin plus two `/1` routes is the right shape, and the existing default route is preserved.
- **DHCP router option** is now requested, bounds-checked, validated against the subnet, and retained across renewals that omit it.
- **Unit tests for the systemd unit** (capabilities, `AF_NETLINK`, `AF_PACKET`, search path) and a regression test for standalone `monitor.py --help`.

## Issues, highest priority first

1. **`vpnclient` may live and die with Sentry.** If the managed service starts `vpnclient`, the daemon runs inside `softether-sentry.service`'s cgroup and sandbox. With default `KillMode=control-group`, `systemctl restart softether-sentry`, a crash followed by `Restart=on-failure`, or a package upgrade will kill the VPN client and drop the session. The sandbox (`ProtectSystem=strict`, bounded capabilities, restricted address families, `NoNewPrivileges`) also applies to a daemon that was not designed for it. Check with `systemctl status softether-sentry` (look for `vpnclient` under the CGroup tree). The design document already says a package-owned `softether-vpnclient.service` is the answer; make that decision real before routes depend on a long-lived session. As a stopgap, `KillMode=process` in the Sentry unit avoids killing the client, but a separate unit is cleaner.
2. **The DHCP session is not tied to the SoftEther session.** The lease lifecycle runs on its own timers. If the relay drops the VPN session, the adapter keeps its address until a renewal fails and the lease expires. Nothing reconciles "SoftEther says disconnected" with "DHCP says active". Add a reconciliation step in the status path: when the profile reports not connected while the DHCP owner is active, stop the DHCP session (remote release will fail with no path, so skip it) and remove the journaled address, and emit a `vpn_lost` event. The same event is what the lockdown stage needs.
3. **Lifecycle failure leaves state behind.** `DhcpNetworkSession.poll()` catches lifecycle, address-manager and OS errors, sets the phase to `failed`, and clears its handles. The applied address then remains until `valid_lft` expires, and `stop()` has no lifecycle to work with. Make the failed phase actively retry address removal (or remove immediately), keep the journal entry until removal succeeds, and surface "needs attention" until it does. Also consider whether a failed lease should end the SoftEther session when the user selected a protected mode (see issue 6).
4. **Mask validation still accepts an inverted mask.** I re-ran it on this commit: `255.255.0.0` accepted (correct), **`0.0.255.255` accepted as `/16` (wrong)**, `255.0.255.0` and `0.0.0.0` rejected. `lease.py` gained only the gateway validator in this range. Fix by parsing the mask as a 32-bit integer and requiring contiguous leading ones.
5. **Transport items from the previous review are not in this diff:** receiver loop that can outlast its deadline on a busy hub, no DISCOVER retransmission, `DHCPDECLINE` for unwanted offers, reply source ignored, `yiaddr == 0` falling back to `ciaddr`, unicast frames sent to a broadcast MAC, lease timers measured from after apply, and `start()` releasing after recovery. Treat them as still open; the first one (a hang in the managed root process) matters more now that the code runs in the service.
6. **DHCP failure leaves a connected session with no address.** The connect response is `ok: true` with a `dhcp_status` detail when DHCP fails, and the SoftEther session stays up. That is honest for development. For any mode that promises protection, a session without an address must fail closed (disconnect and report), because it silently carries no traffic.
7. **Unit hardening can go further** (all low risk; verify with `systemd-analyze security softether-sentry`): `ProtectKernelModules=yes`, `ProtectKernelLogs=yes`, `ProtectClock=yes`, `ProtectHostname=yes`, `RestrictRealtime=yes`, `RestrictNamespaces=yes`, `SystemCallArchitectures=native`, and `DevicePolicy=closed` with `DeviceAllow=/dev/net/tun rw` if `vpnclient` stays in this unit. Record the resulting exposure score in FIX_LOG. Also note that `ReadWritePaths=/usr/local/vpnclient` gives the service write access to the directory containing the SoftEther executables; in the package, separate configuration and logs from binaries.
8. **Route planner gaps before it is applied:** it needs a companion that captures the physical route (`ip -j route get <relay>`), handles an on-link relay (no gateway), validates that the captured gateway is not inside the VPN subnet, and returns an ordered step list (relay route first, tunnel routes second) with the reverse order for rollback. IPv6 has no plan yet; the doc's rule ("route it through the VPN or block it") needs an implementation choice.
9. **Unconfirmed in the docs (the docs say so honestly):** remote `DHCPRELEASE` on disconnect is not separately confirmed. Check `journalctl -u softether-sentry -n 100` for the release line, or capture on the adapter during a disconnect.

## Where the project stands now

- **Works and is live-verified once:** session established, adapter identified, DHCP lease acquired and applied by the managed root Sentry, address removed on disconnect.
- **Not implemented:** relay host route application, tunnel default routes, DNS, IPv6 handling, egress verification, tunnel-loss reconciliation and reconnect, firewall lockdown, packaging.
- **So the VPN still does not carry your traffic.** The next code is the route stage; the managed service it needs now exists.

## Recommended next steps (in order)

1. **Small fixes first (a day):** inverted-mask validation; receiver deadline and frame cap; DISCOVER retransmission; no DECLINE for offers; source check and `yiaddr` strictness; release-before-recover ordering. Each gets a failing test first.
2. **Decide `vpnclient` ownership** (issue 1): check the cgroup, then either add `KillMode=process` as a stopgap or create the separate unit.
3. **Add tunnel-loss reconciliation** (issue 2) with a `vpn_lost` event, and make failed DHCP cleanup retry (issue 3).
4. **Live checks that are still cheap:** `kill -9` the Sentry process and confirm the restart removes the journaled address; confirm the release line in the journal; one more relay for a genuinely different third result.
5. **Build the route stage (WP6) in the managed Sentry, off by default behind an explicit setting:**
   - `route_apply.py` captures the physical route, builds the plan, and applies with a write-ahead journal entry per route (`ip route replace`), relay route first, then the two `/1` routes.
   - Verify with `ip route get` for a public address (must use the tunnel) and for the relay (must use the physical interface); roll back automatically on any failure, on disconnect, on tunnel loss, and on startup recovery.
   - For the first live tests, give it a **dead-man timer** that removes the routes after a few minutes unless confirmed, so a mistake cannot strand your network.
   - Tests: fake command runner, partial-failure rollback, journal replay after a crash, planner/journal agreement.
6. **DNS (`resolvectl`), IPv6 policy, egress and MTU verification** (the checks listed in the earlier sections). Only then may the UI leave "routing unverified".
7. **Lockdown module in parallel** (design in the earlier section): the blocking-only nftables ruleset and its network-namespace tests do not depend on routes or DNS, and the managed root service now exists. Remember the UDP acceleration correction: either disable UDP acceleration for the profile or allow UDP to the relay.
8. **Tunnel watcher and reconnect policy**, then **packaging** once the connection path is complete (your own roadmap already defers packaging).

## Answer to "I want the VPN to work"

Steps 1 to 5 are the shortest path to a working, reversible VPN that carries your traffic, with a rollback and a safety timer. Steps 6 and 7 turn it into one you can trust when the tunnel fails. The route stage is the next piece of code worth writing.

---

# Consolidated roadmap (supersedes the earlier "next steps" lists)

Baseline: commit `21f0c53` (2026-12-24). Sizes: **S** under a day, **M** a few days, **L** about a week or more. Sizes are rough and assume one developer. Nothing below has been run by me; every "exit" criterion is something you verify on your machine.

## 1. Decision record: which firewall?

**Decision: use the kernel's nftables with one Sentry-owned table. Do not write a packet filter, and do not drive UFW or firewalld.**

Reasons:
- **Writing a filter** means a kernel module or eBPF program: much more code, harder to audit, and a bug means a leak or a self-lockout.
- **UFW/firewalld** are user-managed policy layers. Editing them violates your rule never to modify the user's firewall, their reloads/resets can erase our rules, they cannot cleanly express "drop everything except the tunnel and one relay", and behavior differs per distribution.
- **An owned nftables table** gives full control with about 30 lines of ruleset generated from a fixed template. Other firewalls' tables are untouched; a `drop` in any table wins, so ours can only add restrictions. It stays in the kernel when the GUI or Sentry dies.

Known limits to document: a user firewall that blocks the relay will also block the tunnel (report it, do not fight it); containers and VMs lose network unless the forward chain is excepted; some systems run `flush ruleset` on reload (detect and reapply; evaluate the table `owner` flag); `iptables` frontends are compatibility layers, so detect `nft` and kernel support and report "lockdown unavailable" otherwise.

## 2. Where we are

| Area | Status |
|---|---|
| SoftEther session via managed root Sentry | Works, live-verified |
| Adapter identification (`vpn_` naming rule) | Works, live-verified |
| DHCP (built-in client, journal, lifecycle) | Acquire, apply, immediate renewal, release verified on two relays; managed-service acquire and disconnect cleanup verified once |
| Route plan | Pure planner only, not applied |
| DNS, IPv6, egress verification | Not implemented |
| Tunnel-loss handling | Not implemented |
| Firewall lockdown | Not implemented |
| Custom servers and authentication | Not implemented |
| Packaging | Deferred by decision |

The VPN session exists, but **no user traffic crosses it yet**.

## 3. Phases

### Phase 0 — Stabilize what exists (M, do first)

Tasks (each with a failing test first):
1. **Lease and DHCP fixes:** inverted-mask rejection (`0.0.255.255` is accepted today), packet receiver deadline and frame cap, DISCOVER retransmission with backoff, no DECLINE for unwanted offers, reply source check, strict `yiaddr`, unicast destination MAC, lease timers from request time, release-before-recover ordering in `start()`.
2. **`vpnclient` ownership:** check whether `vpnclient` sits in the Sentry cgroup; then either add a package-style `softether-vpnclient.service` (preferred) or `KillMode=process` as a stopgap. Sentry controls it via systemd or direct start accordingly.
3. **Loss reconciliation:** if SoftEther reports the profile disconnected while the DHCP owner is active, stop the owner and remove the journaled address; emit a `vpn_lost` event (this event is reused by the lockdown phase).
4. **Failed-cleanup retries:** in the `failed` DHCP phase keep retrying address removal and keep the journal entry until it succeeds; surface "needs attention".
5. **Cheap live checks:** `kill -9` Sentry then confirm recovery removes the address; confirm the remote RELEASE line in the journal; one more distinct relay; timed T1 using a scaled-clock harness; unclean expiry via short `valid_lft`.
6. **Hardening pass on the unit:** add the low-risk sandbox options, run `systemd-analyze security`, record the score.

Exit criteria: all tests green; live checks recorded in FIX_LOG; killing Sentry, `vpnclient`, or the relay session leaves no stale address.

### Phase 1 — Route stage: make traffic use the tunnel (L)

Prerequisites: Phase 0 items 2 to 4.

Tasks:
1. `sentry/route_state.py`: read-only capture of the physical route to the relay (`ip -j route get <relay>`), handling an on-link relay and rejecting a gateway inside the VPN subnet.
2. `sentry/route_apply.py`: from the validated plan produce an **ordered step list** (relay `/32` first, then `0.0.0.0/1` and `128.0.0.0/1`), apply each with `ip route replace` after writing a **write-ahead journal entry**, verify, and provide the exact reverse rollback. Journal replay runs at Sentry startup.
3. Verification: `ip route get <public address>` must use the tunnel interface; `ip route get <relay>` must use the physical interface; mismatch triggers rollback.
4. Off by default behind an explicit user setting ("Route traffic through VPN (experimental)"), with a clear UI state and protocol fields.
5. **Dead-man timer** for the first live runs: routes are removed automatically after a few minutes unless confirmed.
6. Tests with a fake command runner: partial failure rollback, crash then journal replay, planner and journal agreement, relay route present before tunnel routes.

Exit criteria: with the setting on, `curl` through the default path shows the relay's public address; disconnect, failure, and Sentry restart each restore the original routing exactly; the UI says "connected, routing verified for IPv4, DNS and egress unverified".

### Phase 2 — DNS, IPv6, egress and MTU (M–L)

1. **DNS:** apply to the tunnel interface with `resolvectl dns` and `domain '~.'`, flush caches, `resolvectl revert` on teardown; detect unsupported setups and report "DNS not managed". Decide relay DNS versus a user-selected resolver and say so in the UI.
2. **IPv6:** VPN Gate relays are IPv4-only in practice, so implement **block** (unreachable default or firewall drop in Phase 4) and verify no IPv6 egress outside the tunnel.
3. **Egress verification:** a tunnel-bound request to an IP-echo endpoint compared with the pre-connect public address, plus a DNS lookup through the tunnel; treat any endpoint as untrusted data with a timeout; failure means "unverified", never "protected".
4. **MTU:** record the interface MTU, test a large-packet path, set MSS clamping or an MTU value if large transfers stall.
5. **UDP acceleration decision:** disable it for the app-managed profile (recommended, keeps the firewall rule to TCP only) or allow UDP to the relay.

Exit criteria: leak checks (capture on the physical interface) show only relay traffic; DNS lookups go through the tunnel; the UI may say "connected, routing verified" but **not "protected"**.

### Phase 3 — Watcher and reconnect (M)

1. Route/link/address watcher (netlink or `ip monitor`): re-assert the relay route when the physical network changes; detect adapter or tunnel loss.
2. Reconnect with backoff to the same relay; explicit user choice for another relay; reaction to suspend/resume.
3. Emit `vpn_lost` and `vpn_restored` events to the GUI.
4. User setting to disable all network management (equivalent of the Windows client's `NoRoutingTracking`).

Exit criteria: pulling the network cable, switching Wi-Fi/Ethernet, and killing the session each end in a defined, reported state with routes restored or re-asserted.

### Phase 4 — Lockdown (kill switch) (L)

Prerequisite for the module: managed Sentry (exists). Prerequisite for integration: Phases 1 to 3.

- **L1 Ruleset module (M, can start now, in parallel with Phases 1 to 3):** `sentry/lockdown.py` generates the owned `inet softether_sentry` table from a fixed template with strict validation of every substituted value (IPv4 literal, port integer, interface-name regex). Default drop for output, input and forward; allow loopback, the tunnel interface, TCP to the relay (restricted to `meta skuid 0`), and optional physical DHCP and local subnet. Check with `nft -c -f`, load atomically, verify with `nft -j list table`. Golden-text tests. **No integration with Connect yet.**
- **L2 Namespace tests (M):** with the lock loaded and the tunnel interface removed, no packet reaches the physical interface except bootstrap traffic; other tables (UFW, firewalld, Docker) are byte-for-byte unchanged after load and after release; the table is adopted after a Sentry kill and restart; reapplied after `nft flush ruleset`.
- **L3 Integration (M):** lock first, then connect, address, routes, DNS, verify, then open the tunnel path; explicit confirmed **Release** deletes only Sentry's table; `vpn_lost` leaves the lock in place and starts reconnect.
- **L4 Telling the user (M):** event push to the GUI with a persistent banner "VPN disconnected. All network traffic is blocked."; fallback notification through logind and the user's session bus when the GUI is not running; a `softether-sentryctl status|release` command and a documented emergency `nft delete table inet softether_sentry`.
- **L5 Persistence (S–M):** optional always-on mode that loads a blocking-only ruleset early in boot; clear UI wording; default off.
- **L6 Dev safety:** dead-man auto-release in development builds; first tests only in a namespace or VM.

Exit criteria: the leak harness passes for tunnel loss, relay death, GUI kill, Sentry kill, `vpnclient` kill, suspend/resume, network switch and (if enabled) reboot; only then may the UI say "protected".

### Phase 5 — Real servers and authentication (L)

1. Custom Connect: server, port, hub, username, authentication type (anonymous, password, client certificate).
2. Credential storage in the desktop Secret Service; hand credentials to Sentry without process arguments; decide `PasswordSet` for `vpnclient` management and how Sentry receives it.
3. Proper server identity (CA-signed or pre-provisioned pinned certificate); cipher selection (`AES128-SHA` was negotiated with the relay; prefer an ECDHE/AEAD suite on your own server).
4. Server-side hardening checklist document.

Exit criteria: connect to a server you control with certificate or strong-password authentication and no trust-on-first-use prompt.

### Phase 6 — Harden, package, review (L)

1. Fuzz and property tests for the API message parser and every field that reaches a command or ruleset; log redaction tests.
2. Debian package per the agreed goal (one `amd64` `softether-gui` package with bundled runtime, Sentry, SoftEther client files, unit, group setup, clean uninstall that removes only what Sentry created including the firewall table and routes); install tests on the candidate matrix.
3. Pinned, hashed dependencies; reviewed CI permissions; signed packages.
4. **Independent security review** of Sentry and the lockdown rules before any "protected" claim.

## 4. Dependencies and parallel lanes

```
Phase 0 ──► Phase 1 ──► Phase 2 ──► Phase 3 ──► Phase 4 L3–L5 ──► Phase 6
   │                                                ▲
   └──► Phase 4 L1–L2 (ruleset module + netns) ─────┘
Phase 5 can start after Phase 1 and proceeds independently of Phases 2–4.
```

Suggested lanes: **Lane A** Phase 0 then Phase 1 to 3 (the working VPN). **Lane B** lockdown L1 and L2 (pure module and tests, no host risk). **Lane C** Phase 5 design and credential handling. Do not mix structural moves and behavior changes in one commit.

## 5. What the UI may claim at each milestone

| After | Allowed wording |
|---|---|
| Today | "Connected, routing unverified" |
| Phase 0 | same; plus accurate "no address" and "connection lost" states |
| Phase 1 | "Connected, IPv4 routes verified; DNS and egress unverified" |
| Phase 2 | "Connected, routing verified" (no protection claim, no kill switch) |
| Phase 4 (all gates) | "Protected" only after the leak harness and failure matrix pass |

## 6. Rules for every phase

- Tests first for anything that parses or decides; `pytest`, `ruff`, `mypy` stay green; widen `mypy` as modules stabilize.
- No firewall flush, no GUI as root, no stored admin password, per-user data stays per-user.
- Every change that touches routes, DNS, or the firewall has a journal entry, an automatic rollback, and a dead-man timer during development.
- FIX_LOG entries state what was verified and what was not; keep "routing unverified" wording until a phase actually verifies it.
- Bump `PROTOCOL_VERSION` for any message or status change.

## 7. Open decisions (with my default recommendation)

| Decision | Default recommendation |
|---|---|
| Firewall backend | Owned nftables table (decided above) |
| `vpnclient` lifecycle | Separate package-owned systemd unit |
| UDP acceleration | Disable for the app-managed profile at first |
| IPv6 | Block, verify no leak |
| DNS source | Relay DNS only as an explicit, labeled choice; otherwise a user-selected resolver |
| Local network access while locked | Off by default, user setting |
| Containers and VMs while locked | Blocked by default, documented |
| Always-on across reboot | Opt-in |
| Reaction to DHCP failure in protected mode | Disconnect and report (fail closed) |
| Transport for the Sentry API | Keep the group-restricted Unix socket |

## 8. Release gates (all must pass before the word "protected")

1. Egress through the tunnel, DNS through the tunnel, no IPv6 leak, MTU sane.
2. Lockdown survives GUI kill, Sentry kill, `vpnclient` kill, tunnel loss, relay death, suspend/resume, network switch, and (if enabled) reboot, with no packets on the physical interface other than bootstrap.
3. Existing firewalls' rules are unchanged by load and release.
4. Every change reverses on disconnect, release, uninstall, and crash recovery.
5. Independent review completed and findings addressed.

## 9. Suggested first three tasks

1. Phase 0 item 1: the inverted-mask fix and the receiver deadline fix (smallest, concrete, protect the root service).
2. Phase 0 item 2: check the cgroup and decide `vpnclient` ownership.
3. Phase 1 item 1: read-only physical route capture with tests; it is safe to run live and unblocks everything after it.

---

# Review of commits `c71771f` and `ff6482f` (2026-12-24): managed routing and DNS, DHCP hardening, tray

Method: fetched `ff6482f` (51 files, +3,195/-390), ran the suite myself (**294 tests pass, `ruff` clean, `mypy` clean on 21 files**), read `route_manager.py`, `dns_manager.py`, `network_configurator.py` in full, the `network_session.py`, `monitor.py`, `system_service.py`, `route_plan.py`, `network_state.py`, `lease.py`, `dhcp_client.py`, `dhcp_packet.py`, `dhcp_lifecycle.py` diffs, and the README changes. I did not read the tray or favorites UI code in detail and ran nothing live; the READMEs say this code is not yet installed or live-tested, and I agree with that description.

## Verdict

**No blocking errors in what the tests can see, but two things must be settled before the first live run on your daily machine:** routing and DNS are switched on by default in the managed service with no opt-in and no safety timer, and I found a likely stuck-state bug in cleanup. The rest is strong, and you fixed nearly everything I listed last time.

## Items from my previous review that are now fixed (verified)

- **Inverted subnet mask:** `parse_ipv4_lease` now parses the mask as an integer and requires contiguous ones. I re-ran my cases: `255.255.0.0` accepted; `0.0.255.255`, `255.0.255.0`, `0.0.0.0` rejected.
- **Receiver hang:** the packet transport now raises after each ignored frame so `_receive` re-checks its deadline and counts ignored frames toward the cap.
- **DISCOVER retransmission:** three attempts, each with a share of the total timeout.
- **No DECLINE for unwanted offers:** removed.
- **Reply source check:** replies must come from the DHCP server identifier on port 67, otherwise they are ignored and counted.
- **`yiaddr` fallback:** removed; an unspecified offered address is no longer replaced by `ciaddr`.
- **Lease timers:** now start at the validated ACK, not after the address was applied.
- **Loss reconciliation:** `reconcile_network_with_softether()` runs in the poll loop and calls `vpn_lost()` when SoftEther reports the client stopped or the profile disconnected; remote RELEASE is skipped because the tunnel is gone.
- **Failed cleanup retries:** the `cleanup_pending` phase is retried by the poll loop from the durable journal.
- **DNS from the lease:** option 6 requested and validated (unusable DNS addresses reject the lease).

Still open from earlier: unicast frames are sent with a broadcast destination MAC; `start()`'s failure path order; the management-password handoff; and the other design-level items below.

## What is good in the new code

- **Route manager:** the full three-route rollback set is journaled and fsynced **before the first `ip route add`**; relay `/32` goes in first; routes are tagged `proto 200`; existing routes are never replaced (conflict refuses the whole operation); recovery only deletes routes whose destination, gateway, device and protocol still match, and refuses (leaves untouched) a route whose identity changed.
- **DNS manager:** per-link only (`resolvectl dns`, `domain ~.`, `default-route yes`), previous per-link state journaled and restored exactly with verification; other links are never modified.
- **Configurator ordering:** routes before DNS on apply, DNS restored **before** routes removed on release; DNS failure rolls routes back; failed rollback keeps the guard and reports it.
- **Lifecycle design:** a systemd restart of Sentry deliberately **keeps** the route and DNS journals ("guarded") instead of restoring ordinary networking, and a renewal that changes address, gateway or DNS is treated as a failure.
- **`disconnect_required`:** you cannot pick another server while a guard is installed.
- **Honest docs in the READMEs** ("not yet installed or live-tested", "IPv6 is not routed").

## Issues

### 1. Routing and DNS are on by default, with no opt-in and no safety timer (important)

`system_service.py` always constructs `SystemNetworkConfigurator` and passes it to the session. My roadmap asked for an explicit setting (off by default) and a dead-man timer for the first live runs; neither exists (I grepped for a timer). Once the unit is installed, the first Connect changes your whole machine's IPv4 default path and DNS. The rollback design is good, but a first-run bug in a code path that has only been tested with fake runners could leave you without usable networking.

Recommendations before the first live install:
- **Test in a VM first.** Your repository now has a `vm-downloads/` directory, which suggests you already planned that; do it.
- Add an explicit switch (for example an environment variable or a root-owned config file read by Sentry; later a GUI setting) that defaults to **off**.
- Add a **dead-man timer** for the first live runs: a development-only watchdog that calls the same recovery path after N minutes unless confirmed.
- Keep the emergency undo handy and tested: `sudo ip route flush proto 200`, `sudo resolvectl revert vpn_vpngate`, then stop the VPN client.

### 2. Likely stuck state when the adapter disappears (bug to reproduce and test)

`SystemdResolvedManager.recover()` restores state by running `resolvectl dns/domain/default-route <interface>`, then `inspect()`. If the TAP interface no longer exists (for example `vpnclient` killed or stopped outside the GUI), I expect `resolvectl` to fail with an unknown-link error. Then:
- `release()` raises, the route guard is deliberately retained, and the status stays `cleanup_pending`;
- the DNS journal is never cleared;
- **Disconnect cannot succeed** and **Connect is refused** (`disconnect_required` and `guarded`), so there is no path out except deleting journal files by hand.

Normal Stop in the GUI is safe, because the monitor releases the network session before stopping `vpnclient`. The risky cases are crashes and external stops. Please reproduce it: connect, then `sudo pkill -x vpnclient`, then press Disconnect, and look at the status. If confirmed, the fix is that a missing link means "nothing to restore": detect absence (`ip link show <iface>` failing or an unknown-link message) and clear the DNS journal, and in route recovery treat vanished routes as already removed (that part already works because absent routes are skipped). Add a test `test_dns_recover_when_link_is_gone`.

### 3. The route "guard" may not hold, and it is not a kill switch

After `vpn_lost()` or an expired lease the address is removed but the `/1` routes stay in the journal as a "guard against direct-network fallback". Whether the kernel keeps routes that use a gateway on a subnet whose address was just removed is something to **check empirically** (`ip route show proto 200` immediately after `sudo ip addr flush dev vpn_vpngate`); my expectation is that the kernel may flush them, in which case traffic falls back to `eno1` and leaks. Even if they stay, routes do not stop applications that bind to the physical interface, traffic to more-specific local routes, or IPv6. Treat the "guard" wording as describing intent, keep telling the user the firewall lockdown is a separate unimplemented feature, and use the firewall design for real fail-closed behavior.

### 4. No verification step after applying routes

`route_manager` verifies that each route exists with the right owner, but nothing yet asks the kernel the user-relevant questions: `ip route get 1.1.1.1` must go through the tunnel, `ip route get <relay>` must use the physical interface, and DNS must resolve through the tunnel. Add a verification step that rolls everything back if it fails, then egress verification as in the roadmap. Until then the UI must not say "routing verified".

### 5. Behavior on hosts without systemd-resolved

DNS setup failure rolls the routes back and fails the connect, so Connect will not work at all on systems using plain `/etc/resolv.conf` or another resolver. Failing closed is defensible, but decide it explicitly: either require systemd-resolved and say so, or offer a clearly labeled "DNS not managed" degraded mode.

### 6. IPv6 is still unmanaged

The code and docs both say so. A dual-stack host will send IPv6 traffic outside the tunnel. Implement the planned **block** (unreachable default or firewall drop) and test it, or document loudly that the tunnel is IPv4-only.

### 7. Route plan edge cases

- `RouteJournal.load()` requires exactly three routes; any future IPv6 route will change the format, so keep `version` and plan a migration.
- If a route to the relay already exists (for example from the manual `ip route add <relay>/32` I suggested earlier), connect fails with `route_conflict`. Remove such manual routes before the first test, and consider reporting that case with a clearer message.
- `/1` routes have no explicit metric; fine today, but another VPN or VM network using the same `/1` split would also conflict (the manager refuses, which is correct).

### 8. Documentation drift

The READMEs were updated, but `FIX_LOG.md`, `ROADMAP.md`, `SENTRY_DESIGN.md` and `HANDOFF.md` were **not** changed in these two commits (the docs directory is untouched; the newest route/DNS mentions in FIX_LOG are older DHCP entries). Someone reading only FIX_LOG would believe no route or DNS code exists. Add FIX_LOG entries for: route manager, DNS manager, configurator, the `guarded` semantics, loss reconciliation, the DHCP hardening items above, and "fake-tested only, not installed". Move "route stage" from future work to "implemented, not yet live-validated" in the ROADMAP.

### 9. Icon and tray

- `assets/softether-gui-icon.png` is **1.35 MB**. For a window/tray icon provide appropriately sized PNGs (for example 16, 24, 32, 48, 64, 128, 256) or an SVG; a photorealistic image will not read at 16 px in a tray.
- State must be visible by symbol and text, not only the app icon: the design requires distinct Protected, Blocked and Unprotected tray states, which this icon cannot show. Add overlay or alternate icons when lockdown exists.
- Confirm the image's provenance and license (the project README restricts reuse of the Icons8 set; a custom image is fine, but record where it came from, especially if it is generated).
- Behavior is reasonable: minimize hides to the tray when one is available, Quit closes only the GUI, Sentry keeps running.

## Live test plan for routing and DNS (VM first, then host; commands are untested)

Run each step and write the result in FIX_LOG.

1. **Before Connect:** `ip route`, `ip -6 route`, `resolvectl status`, `curl -s http://1.1.1.1/cdn-cgi/trace | grep ip=` (note your public address).
2. **Connect in the GUI.** Then check: `ip route show proto 200` (expect the relay `/32` via your gateway on `eno1` and two `/1` routes via `vpn_vpngate`), `ip route get 1.1.1.1` (must show `vpn_vpngate`), `ip route get <relay>` (must show `eno1`), `resolvectl status vpn_vpngate` (VPN DNS and `~.`), `resolvectl query example.com`, and the `curl` trace again (the `ip=` value should be the relay's).
3. **Large-transfer check** for MTU trouble (a large download or `ping -M do -s 1372 <relay-side address>` through the tunnel); note any stalls.
4. **Disconnect in the GUI:** everything in step 1 must return exactly (no `proto 200` routes, DNS link settings gone, address removed).
5. **Failure injection, one at a time, each followed by a recovery check:** `sudo pkill -x vpnclient` (this reproduces issue 2); `sudo systemctl restart softether-sentry` (guard must persist, then Disconnect must restore); `sudo kill -9` the Sentry process (restart adopts the journal); unplug and replug the network; suspend and resume.
6. **IPv6 check:** `curl -6 https://ifconfig.co` (or any IPv6 endpoint) while connected; if it works, IPv6 is leaking, as documented.
7. **Capture on `eno1`** during connect and steady state to confirm only relay traffic leaves the physical interface after the routes are in place.

## Recommended next steps

1. Gate routing behind an off-by-default switch and add the development dead-man timer (issue 1).
2. Reproduce and fix the stuck-state bug with a failing test first (issue 2); check the guard behavior empirically (issue 3).
3. Add route verification and rollback inside Sentry (issue 4), then egress and DNS verification.
4. Run the live test plan in a VM, then on the host, and record results in FIX_LOG.
5. Update the stale docs (issue 8).
6. Implement the IPv6 block and decide the no-resolved behavior (issues 5 and 6).
7. Start the lockdown ruleset module and namespace tests in parallel (the managed service exists, and the route work gives them a real tunnel to test against). That is the first piece that turns "traffic uses the tunnel" into "traffic stops when the tunnel dies".

---

# Review of commits `788b865` and `b298cf5` (2026-12-25/26) and a two-VM lockdown lab

Method: fetched `b298cf5` (21 files, +925/-118), ran the suite myself (**304 tests pass, `ruff` clean, `mypy` clean on 21 files**), read the FIX_LOG additions, the `route_manager.py`, `dns_manager.py` and `dhcp_client.py` diffs, `install_preview.sh`, and the doc changes. I did not read the formatter/tray changes line by line, did not run the install script, and ran nothing live. Everything about live behavior below is from your FIX_LOG.

## Verdict

**Good progress, no blocking errors.** The two items I considered most urgent last time (route verification and the stuck DNS state) are both implemented with tests, your live results are recorded with the right caveats, and the docs now match the code. This is also the first time the real use case is confirmed end to end: IPv4 traffic routed through the tunnel, relay pinned via the physical interface, VPN-link DNS applied, clean restore on Disconnect, and Radiko playback through a Japan egress.

## What changed and my assessment

- **Route-path verification (done, live-checked once).** After installing the three journaled routes, Sentry asks the kernel for the relay path (must stay on the physical interface and gateway) and a public IPv4 target (must use the tunnel interface and gateway), and rolls back Sentry-owned routes on any mismatch. It picks `1.1.1.1`, falling back to `8.8.8.8` or `9.9.9.9` if the relay is that address. This is the verification step I asked for; note it checks the kernel's *route lookup*, not actual packet flow.
- **Missing-link DNS recovery (done, fake-tested only).** `_default_interface_exists()` separates "link is gone" (clear the stale journal, because systemd-resolved dropped the per-link state with the link) from "inspection failed" (keep the journal and report uncertainty). That is the right distinction and it matches the stuck state I described. It has not been triggered live.
- **DHCP NAK restart (done, fake-tested).** After a NAK the client now restarts one fresh DISCOVER/REQUEST with a new transaction ID; a second NAK fails closed. The refactor into `_acquire_once()` is clean and keeps DECLINE only for an unusable ACK. Your FIX_LOG correctly says the later successful connection did not prove the retry branch ran.
- **Live checks recorded:** route selection, relay route, DNS scopes, restore after Disconnect (no `proto 200` routes, no VPN-link DNS settings, no IPv4 address on the adapter), and one IPv6 check showing only link-local addresses and no IPv6 egress **on that host**. The docs rightly say that proves nothing about dual-stack networks.
- **Docs are consistent now.** README, ROADMAP, SENTRY_DESIGN, HANDOFF and FIX_LOG agree, and each lists what is still outstanding (failure injection, resolver path verification, independent egress verification, IPv6, firewall, package).
- **`install_preview.sh`:** sensible and honest (asks before `sudo apt-get install python3-venv`, uses a local `.venv`, says it does not install SoftEther or Sentry or change networking). Details below.

## Issues and suggestions

1. **Committed binary and duplicate files in the repository root.** `SoftEtherVPN-GUI-preview-source.tar.gz` (1.49 MB) and its `.sha256` are now in Git history, and the comments file also sits in the root. A tarball goes stale with every commit and cannot be diffed or removed from history cheaply. Remove them from the branch, add `*.tar.gz` to `.gitignore`, and produce transfer bundles with `git archive` at release time (or attach them to a GitHub release). Move the comments file into `docs/linux-client-gui/`.
2. **Find out why the hub sent a NAK.** The retry hides a symptom. Log the NAK's message option (option 56, if present), the address that was requested, and the offer's server identifier at debug level, and note whether it correlates with a recently used address or a re-used adapter MAC. A server that NAKs a REQUEST immediately after its own OFFER often points to a stale lease for another MAC or a race with a previous session.
3. **Total acquire time now doubles in the worst case** (up to two full DISCOVER/REQUEST rounds). Confirm it still fits comfortably inside the GUI's connect timeout and the 45-second session wait, and show "retrying DHCP" in the status text.
4. **Routing and DNS are still unconditional in the managed service**; there is still no opt-in setting and no development dead-man timer. Since the host check passed this matters less than before, but a **lab or CI service should be able to run with routing disabled** (an environment variable read by Sentry is enough), and the dead-man timer is still the cheapest protection when testing lockdown.
5. **Route "guard" behavior is still unverified.** After `vpn_lost()` removes the address, do the `/1` routes survive in the kernel? The VM lab (below) can answer this precisely.
6. **IPv6 remains the largest gap.** Your single-host result was "no IPv6", which is luck, not protection. The lab should provide IPv6 so the leak can be measured, then implement the block.
7. **`install_preview.sh` details:**
   - Qt 6.5+ on X11 commonly needs `libxcb-cursor0`; on a fresh Mint VM the GUI may fail to start with an "xcb platform plugin" error. Check for it and offer to install it (verify the package name on your Mint release).
   - `requirements.txt` is `PySide6>=6.8,<7`; pin an exact tested version (and ideally hashes) so the VM and your host run the same build.
   - Add a `--no-launch` option and a Python version check, and have the script print the PySide6 version it installed.
   - It runs the GUI at the end, so a failed launch shows only in the terminal and the log; fine for a preview.
8. **Small:** the first FIX_LOG entry for 2026-12-24 states that tray status reports "firewall status is not managed". Keep that wording; it prevents the tray from implying protection.

## A two-VM lab for the firewall and lockdown work

Your idea is right: the firewall must be judged by what physically leaves the client, observed from outside the client. The key design point is **where you capture**. The server VM only sees packets sent *to it*, so a leak that goes elsewhere would be invisible there. Capture on the hypervisor's virtual switch instead, which shows every frame the client emits regardless of what the client's own firewall does.

### Topology (two VMs plus the host as observer)

```
 host: virtual switch "lab" (isolated, no NAT, no host routing)   <-- tcpdump here = ground truth
   |
   +-- client VM (Linux Mint)      lab IP 10.77.0.10, default gateway 10.77.0.1
   +-- server VM (Ubuntu/Debian or Mint)
         lab IP 10.77.0.1
         roles: SoftEther VPN Server (hub VPNGATE, anonymous user "vpn", SecureNAT)
                "ISP router" for the client's physical path (ip_forward)
                "Internet" targets: echo web server on 203.0.113.10:8080 (IPv4)
                                    and 2001:db8::10 (IPv6), both bound to a dummy/lo address
                two DNS resolvers with query logging (one on the lab address = "physical",
                  the tunnel's SecureNAT/DNS = "VPN")
```

Use isolated networks only. Never bridge these VMs to your home LAN, so a leak cannot reach real hosts. Give the client **no NAT NIC during lockdown tests**; use a separate snapshot with a NAT NIC only for installing packages.

Why this distinguishes tunnel from leak without any third party:
- **Echo target:** it answers with the source address it saw. Through the tunnel, SecureNAT connects from the server's own address, so you see `10.77.0.1`. A direct leak arrives from the client's lab address, `10.77.0.10`.
- **DNS:** each resolver logs queries. A query in the "physical" resolver's log is a DNS leak; queries only in the tunnel resolver's log are correct.
- **IPv6:** give the lab network IPv6 (a ULA prefix with router advertisements) so the client has a working IPv6 path. Then the IPv6 echo target shows whether IPv6 bypasses the tunnel, which your host check could not show.
- **Relay on-link:** the server is on the client's subnet, so the relay route has no gateway. That exercises the on-link branch of the route manager, which is fake-tested only.

### Hypervisor choice

- **Linux host:** libvirt/KVM (virt-manager) is the best fit: `tcpdump -i <bridge>` on the host, `virsh snapshot-create-as` for quick rollback, `virsh domif-setlink` to cut or restore the client's link, and the **QEMU guest agent** (`virsh qemu-agent-command`) to run commands inside the guest over virtio-serial, so you can still control the client after lockdown has blocked all of its networking.
- **VirtualBox:** use an "Internal Network" and the per-NIC capture options (`VBoxManage modifyvm <vm> --nictrace1 on --nictracefile1 client.pcap`; verify option names on your version). `VBoxManage guestcontrol` needs Guest Additions and works over a separate channel from the network.
- In both cases, **do not rely on SSH to the client** during lockdown tests; the lockdown is supposed to cut it. Use the console, the guest agent, or a separate management network that is excluded from captures. Remember a management NIC is itself a bypass path, so keep it on a different virtual switch and exclude it from your "no leak" assertions.

### Server VM setup (outline; check command names against `vpncmd` help, I have not run these)

1. Build `vpnserver` from the same repository so the server version is under your control; run it as a service in the VM.
2. In `vpncmd /SERVER`: set an admin password; `HubCreate VPNGATE`; `UserCreate vpn` and set anonymous authentication for it (`UserAnonymousSet`); `SecureNatEnable` on the hub (this gives hub DHCP like a VPN Gate relay does, which your DHCP client expects); listener on TCP 443 (`ListenerCreate 443`).
3. Add the "Internet" addresses (`ip addr add 203.0.113.10/32 dev lo`, an IPv6 documentation address likewise) and run the echo service on them.
4. Run two resolvers (for example two `dnsmasq` instances on different addresses, `log-queries` on).
5. `net.ipv4.ip_forward=1` (and IPv6 forwarding) so the client's direct path works and leaks are therefore *visible* rather than silently dropped.

### Client VM setup

1. Linux Mint matching your target; install the SoftEther client and managed Sentry as you did on the host; install `libxcb-cursor0` (see issue 7) and run `install_preview.sh`.
2. **Make the GUI see the lab server.** The GUI connects only to catalog entries, but the catalog URL is configurable (`catalog/url` in `settings.ini`). Serve a one-row CSV from the server VM (for example `python3 -m http.server`) and point the setting at it. I verified this sample parses with your `parse_vpngate_csv()`:

```
*vpn_servers
#HostName,IP,Score,Ping,Speed,CountryLong,CountryShort,NumVpnSessions,Uptime,TotalUsers,TotalTraffic,LogType,Operator,Message,OpenVPN_ConfigData_Base64,SETcpPort
lab-server,10.77.0.1,1000,1,100000000,Lab,LB,0,100000,0,0,none,lab,test,,443
```
   The VPN Gate page lookup will fail in the isolated lab (no internet), which is harmless: the CSV port is kept.
3. Take snapshots: `clean-install`, `connected-baseline`, and one before each destructive test.
4. For scripted runs, write a tiny **developer CLI** that talks to Sentry's socket using your existing `sentry.client.exchange` (connect, disconnect, status). Scenarios then run without clicking in the GUI.

### Test matrix for lockdown (capture on the host bridge for every row)

| # | Scenario | Expected result |
|---|---|---|
| 1 | Connected baseline | Only TCP/443 client-to-server (plus ARP, and DHCP if allowed); echo shows source `10.77.0.1`; DNS only in tunnel resolver log; nothing on IPv6 |
| 2 | Stop `vpnserver` in the server VM | Lockdown on: no packets except reconnect attempts to server:443; UI says VPN disconnected and traffic blocked |
| 3 | Black-hole 443 on the server (drop rule), then add loss/latency with `tc netem` | Same as 2; reconnect backoff visible, nothing else leaks |
| 4 | Pause the server VM, then cut the client link and restore it | No leak during or after restore |
| 5 | Kill `vpnclient`; kill and restart Sentry; kill and restart the GUI | Lock persists through each; Sentry adopts the existing table after restart |
| 6 | `nft flush ruleset`, and `systemctl restart nftables` | Sentry detects loss of its table and re-applies; report "uncertain" in the gap |
| 7 | UFW enabled with rules; Docker installed | Other tables untouched byte-for-byte after lock and release; forwarded container traffic follows your chosen policy |
| 8 | `curl --interface <physical nic> http://203.0.113.10:8080` | Blocked while locked (this is the case routes alone cannot stop) |
| 9 | `dig @10.77.0.1 example.com` direct to the physical resolver | Blocked while locked |
| 10 | IPv6 echo and IPv6 DNS | Blocked (or routed, per your decision); never direct |
| 11 | Reboot the client with and without always-on mode | Matches the documented behavior; capture the whole boot |
| 12 | Suspend and resume the VM; hot-add a second NIC as a "network switch" | Lock persists; watcher re-asserts the relay route |
| 13 | Desktop background chatter (NetworkManager connectivity checks, mDNS/avahi, SSDP, NTP, apt timers) | Appears only as blocked attempts, not as packets on the bridge |
| 14 | Explicit **Release** | Ruleset identical to the pre-lock snapshot; direct path works again |
| 15 | Routing-guard question: after `vpn_lost()` does `ip route show proto 200` still list the `/1` routes? | Answers issue 5 empirically |

### How to judge a capture

Filter by the client's MAC and assert: during locked states the allowed set is exactly {ARP, traffic to server:443, optional DHCP on the lab network}; anything else is a failure. Keep, for every scenario, the pcap, `nft list ruleset`, `ip route`, `resolvectl status`, and Sentry's journal, in a dated folder (for example `lab-results/<date>/<scenario>/`), and summarize in FIX_LOG with "verified in lab" separated from "verified on host".

### Two complementary layers

- **Network-namespace tests** (no VMs) are fast and belong in CI for the ruleset logic: load the table in a namespace, remove the tunnel interface, assert nothing reaches the "physical" veth.
- **The VMs** test the real stack: systemd units, NetworkManager, systemd-resolved, UFW, suspend and reboot. Run the namespace tests on every change and the VM matrix before each release candidate.

### Safety rules for the lab

- Dead-man timer on the lock during development (auto-release after a few minutes), and keep the guest-agent or console path working.
- Snapshot before every lockdown test, and revert instead of repairing a broken VM.
- Keep a "reference" rule: the firewall module should never be enabled on your daily-use host until the matrix passes in the lab.
- The server VM does not have to be Mint; a minimal Ubuntu or Debian server is simpler. Keep the **client** on the exact Mint release you ship for.

## Recommended next steps

1. Clean the repository (remove the tarball and checksum, move the comments file) and pin PySide6.
2. Build the lab: server VM with hub VPNGATE, SecureNAT, echo targets and loggable resolvers; client VM from your install steps; capture on the host bridge; guest-agent control.
3. Write the developer CLI for Sentry's socket so scenarios are scriptable.
4. Run the **existing** behavior through the lab first (rows 1, 5, 14, 15 and the IPv6 row without lockdown) to establish a baseline, and record the guard and IPv6 findings.
5. Add the environment switch to disable routing, and the dead-man timer, then start the lockdown ruleset module (`inet softether_sentry`) with namespace tests; then run rows 2 to 14 in the lab.
6. Implement the IPv6 block now that the lab can measure it.
7. After the matrix passes, update FIX_LOG and ROADMAP with "verified in VM lab" results and only then consider any wording stronger than "routing verified".

---

# Review of commits `c7364c9` … `67c372f` (2026-12-27/28): VM lab, route/DNS switch, connected-state firewall, IPv6 lab

Method: fetched `67c372f` (8 commits, 56 files, +4,634/-273). I ran the suite: **365 pass, 1 fails in my sandbox** (see issue 8), `ruff` clean, `mypy` clean on 28 files. I read `firewall_policy.py`, `firewall_manager.py` and `firewall_preflight.py` in full, the `monitor.py` and `system_service.py` diffs (firewall control, lab profile, route/DNS switch), the FIX_LOG entries on the VM lab, firewall, GUI abort and IPv6, the shell test scripts and `vm-lab/create_vm.sh`. I did **not** read `main.py`/widget changes, `single_instance.py`, `HANDOFF.md` or `share_project.sh` in detail, and I ran nothing live. All live results below are from your FIX_LOG.

## Verdict

**Strong work with no blocking errors, and it follows the plan closely.** You acted on my earlier advice almost point by point: the preview tarball was removed and ignored, a build-time switch disables route/DNS for tests, the first firewall experiments run with a **systemd dead-man timer** (`systemd-run --on-active=5m nft delete table ...`), the VM lab uses isolated networks with the NAT adapter off by default and a verified ISO checksum, and the firewall started as a small, explicit, journaled, connected-state feature instead of a boot-time kill switch. The conservative sequencing (isolated lab, then VM, then explicit GUI control) is exactly right for security-sensitive work.

## What is good

- **Firewall manager design.** Ownership token in the table comment, SHA-256 of the rendered rules, write-ahead journal (`applying`, then `active`) with fsync, `nft --check` before load, ownership verified after load, release deletes only a table whose marker matches the journal, and an apply failure cleans up only if the table did not load. Status inspection is read-only and defaults to `unknown` whenever something does not match.
- **Parameters come from Sentry, not the GUI.** `_connected_firewall_parameters()` derives relay, tunnel and underlay from live state and cross-checks them (DHCP session, route journal, SoftEther `AccountGet` host/port/hub/adapter, a fresh `verify_active_paths`). A compromised GUI cannot ask for rules naming arbitrary addresses. Enabling is refused unless DHCP, routes and DNS are all active.
- **IPv6 handled safely for now.** The table is `inet` with a default-drop policy and no IPv6 accepts except loopback and the tunnel, so direct IPv6 egress is blocked. The status text says so and says it does not route IPv6.
- **Honest wording** continues ("not boot-time lockdown", "does not filter forwarded traffic", "firewall coexistence not validated").
- **Lab discipline.** Mint 22.3 client and server VMs, isolated Internal Network, SoftEther 4.44 server with SecureNAT, persistent NM addresses, reboot checks, a manual SecureNAT route/DNS test that restored the original state, and an IPv6 transport test through a second server-side namespace.
- **Real bugs found by live testing:** a Qt abort (`QThread: Destroyed while thread is still running`) after a firewall action, now fixed by retaining worker threads until `finished`, and a recorded NAK restart earlier. This is what the lab is for.
- **Other additions:** single-instance GUI guard, `run_gui.sh`, resizable/sortable browser, contrast fixes, and fixed-action protocol tests for the firewall messages.

## Issues in the connected-state policy (fix before relying on it)

1. **All inbound traffic on the tunnel interface is accepted.** The input chain contains `iifname "<tunnel>" accept`. Other clients on a public relay's virtual hub, or the relay operator, can then open new connections to any service listening on your machine (SSH, SMB, a dev web server, CUPS). The old, unmanaged behavior was the same, but a firewall that claims to protect should not accept it. Accept only `ct state established,related` on the tunnel, plus explicit exceptions if you ever need them.
2. **No `forward` chain.** The status text admits forwarded traffic is not filtered. Docker, libvirt, VirtualBox host-only networks, hotspots and containers can still forward out the physical interface if the tunnel routes disappear. Add a `forward` chain with default drop (accept only established/related and, if desired, traffic from local bridges to the tunnel). Test with Docker or a second VM NATing through the client.
3. **The underlay interface is frozen at apply time.** If the user moves from Ethernet to Wi-Fi, the relay and DHCP rules name the old interface and the tunnel cannot reconnect (fail closed, but with no automatic repair). Match the relay by address and port without naming the underlay interface, as in my earlier sketch, or have the planned watcher regenerate and atomically replace the table when the underlay changes.
4. **`inspect_status()` reports "active" if the table and marker exist.** It does not check that the chains, hooks, priorities, `policy drop` and rules are still there. Someone running `nft delete chain inet softether_sentry output` or `nft flush chain ...` (which may leave a permissive or empty table with the same marker) would still be reported as active. Compare the live table (`nft --json list table`) with a normalized form of the expected ruleset, or at least verify both chains exist with hook, priority, `drop` policy, and the expected rule count; use the stored digest for this purpose.
5. **Relay UDP is allowed on every port.** `ip daddr <relay> meta l4proto udp accept` was chosen because UDP acceleration is active, but it widens the hole to the whole relay. Either disable UDP acceleration for the app-managed profile (recommended earlier) and drop the rule, or restrict it to `meta skuid 0` so only root's `vpnclient` can use it, and keep the TCP rule root-only too.
6. **Add `ct state invalid drop`** early in both chains and consider rate-limited logging of dropped output packets in development builds so the lab can see what was blocked.
7. **Preflight depends on absolute paths and treats "binary missing" as failure.** `inspect_firewall_state()` runs `/usr/sbin/ufw`, `/usr/sbin/iptables-save` and `/usr/sbin/ip6tables-save`; if any is not installed, `_run_checked` raises and the preflight refuses forever. That works on Mint (UFW is present but inactive) and would block lockdown on minimal Debian, Fedora, or any nft-only system. Treat "not installed" (file not found) as "this manager is absent", and refuse only on a failed inspection of something installed. Longer term the preflight refuses *any* existing nftables table (Docker and libvirt create tables), which is the right conservative test gate but not a product rule; the coexistence work in my roadmap is still needed.
8. **Recovery of an unfinished `applying` journal is not reachable from the GUI.** If Sentry dies between the journal write and the final save, status becomes `unknown`, the GUI disables its controls (by design), and nothing calls `manager.recover()` at startup or through an action. The only way out is manual `nft delete table`. Call `recover()` on service start (reconcile only, never open traffic) or add a fixed `recover_firewall` action, and test the crash window.

## Other issues and observations

1. **What happens on Disconnect or Stop while the firewall is active is untested** (your FIX_LOG says so). As written the table stays, so the machine has no connectivity until the user presses Release. That is arguably correct kill-switch behavior, but it must be deliberate and visible: prompt "Release the firewall too?" on Disconnect and Stop, and make the unprotected-versus-blocked state obvious in the dashboard and tray.
2. **Lab code lives in the production Sentry API.** `monitor.py` now contains `connect_lab`/`disconnect_lab`, fixed constants (`192.168.77.1`, hub `IPV6LAB`, adapter `lab6`) and extra `vpncmd` calls in every status poll. It is narrow (fixed profile, no network changes), but it enlarges the root daemon's attack surface and costs two more process spawns per status refresh on every machine. Gate it behind an explicit development switch (like the route/DNS one), keep it out of packaged builds, or move it to a separate module loaded only when enabled.
3. **`monitor.py` keeps growing** (well over a thousand lines). The split I suggested earlier (vpncmd runner/parsers, actions, request server, firewall control) is still not done; the firewall control is a good first thing to move into its own module before it grows more.
4. **The route/DNS switch is correct but only for tests.** `SOFTETHER_SENTRY_DISABLE_ROUTE_DNS` rejects invalid values and keeps DHCP, which is good. Make sure the packaged unit never sets it and that the GUI shows "routing disabled for testing" when it is on, so nobody mistakes a test build for a protecting one.
5. **No ground-truth capture is recorded yet.** All firewall checks in FIX_LOG are from the client's point of view (`curl`, `nft list`, a bound request that timed out). The point of the lab is an observer outside the client. With VirtualBox, record each client NIC (`VBoxManage modifyvm <vm> --nictrace1 on --nictracefile1 <file>.pcap`; verify option names on your version) and assert from the pcap, not from the client.
6. **The checksum-verifying `create_vm.sh`** is good. Two small points: re-check the checksum against the Mint release page whenever you update the ISO constant, and make `nat-on` print a clear banner when it is enabled so a lockdown test is never run with a NAT adapter attached.
7. **Test scripts at repository root.** `test_firewall_and_disconnect.sh` and `test_firewall_rollback.sh` are well guarded (rollback timer, ownership checks, cleanup) but sit next to application code and use `sudo` throughout. Move them under `vm-lab/` or `scripts/` and mark them clearly as test-only.
8. **A test failed in my environment.** `tests/test_single_instance.py::test_second_instance_requests_activation_from_primary` asserts that `app.processEvents()` has delivered the activation signal; in my offscreen run it had not. The test skips only for "Unknown error 1". Local-socket signals are asynchronous, so a single `processEvents()` is racy. Wait for the signal with `QTest.qWait`/`QSignalSpy.wait` and a timeout, or loop until the list fills (up to a second), so the test is deterministic. Your report said the suite passes, so this is probably a timing difference.
9. **Repository root still contains `SoftEtherVPN_Claude_comments.md`**; move it into `docs/linux-client-gui/` when convenient.

## Things I would have done differently

- **Allow-list the relay with an nftables named set** (`set relays { type ipv4_addr; }`) instead of embedding the address in rule text. Reconnecting to another relay then updates one element atomically rather than regenerating the whole ruleset, and the lock-before-connect design needs exactly that operation.
- **Default the firewall policy from the same plan object as the routes** (relay, tunnel, underlay) so routes and firewall cannot drift apart; the current cross-check is good, but a single source of truth removes the need for it.
- **Keep the connected-state table as a stepping stone only.** The real feature is the sequence "lock first, then connect", which this manager cannot yet do (it refuses to enable unless a tunnel exists). I would write the lock-first state next, because it is what changes the security properties, rather than extending the connected-state policy.
- **Gate every test-only capability at build time**, not only with an environment variable, for anything that expands the root daemon's behavior (lab profile, route/DNS disable).

## Direction for future work (in order)

1. **Harden the connected policy** (issues 1 to 6) and verify its content in `inspect_status()`; add the missing recovery action or startup reconcile (issue 8).
2. **Define and test Disconnect/Stop/Release semantics** with the firewall active, including GUI prompts and tray state.
3. **Add ground-truth capture to the lab** (NIC traces) and run the matrix from my earlier lab section against the *current* behavior, especially: tunnel loss while the table is active, `vpnclient` kill, Sentry restart, `nft flush ruleset`, Docker forwarding, underlay change, IPv6 echo with the table on and off, and local-network chatter.
4. **Lock-before-connect** ("locked, connecting"): load a restrictive table before `AccountConnect`, allowing only the chosen relay (via a named set), then add the tunnel allowances after verification. Decide how the user picks a different relay while locked (explicit, adds one element to the set) and how the catalog refresh works (cached list, or refresh only through the tunnel).
5. **Persistence and boot:** adopt the table after Sentry restarts (the code already supports status; add reconcile), and design the optional always-on mode and its early-boot ordering.
6. **IPv6 policy:** keep blocking by firewall for VPN Gate use, and test the block with a working lab IPv6 default route; only consider routing IPv6 for your own server.
7. **Coexistence:** move from "refuse if any table exists" to detecting and describing existing managers (UFW, firewalld, Docker, libvirt) and proving, in the lab with each enabled, that their tables are unchanged and the lock still holds.
8. **Own server and authentication** (custom profile, credentials in the Secret Service, proper certificate verification), since the lab already provides a server you control.
9. **Refactor `monitor.py`**, gate or extract lab code, then **packaging** (unit, group, uninstall that removes only Sentry-owned tables, routes and DNS state) and an **independent review** before any "protected" wording.

---

# Mid-point review of commits `fce654a` … `d5639b9` (2026-12-28): firewall hardening, recovery, tunnel-loss status

Method: fetched `d5639b9` (9 commits, 28 files, +1,345/-103), ran the suite (**380 pass, 1 fails in my sandbox, same as before**; `ruff` clean; `mypy` clean on 28 files). Read the updated `firewall_policy.py`, the `firewall_manager.py`, `system_service.py`, `network_session.py`, `dhcp_address.py`, `route_manager.py`, `network_configurator.py` and `monitor.py` diffs, the full set of new FIX_LOG entries, and looked up the UDP acceleration option in the SoftEther source. I did not read the three new shell test scripts line by line and ran nothing live; the live results are the ones in your FIX_LOG.

## Verdict

**Good midway state: most of my firewall-policy findings are fixed, several by real live tests, and the docs are accurate about what is still unverified.** One new risk in the apply path and one explanation for the UDP problem are below.

## Recommendations from my last review: status

| My finding | Status |
|---|---|
| Tunnel accepted all inbound | **Fixed.** Input on the tunnel is now `ct state established,related` plus IPv6 neighbor solicitation/advertisement only (not router advertisement, which is correct). Loaded live through the GUI. |
| No `forward` chain | **Fixed**, with `policy drop`, and tested by a two-namespace script: the routed flow passed before Enable, was blocked while active, and passed again after Release. The UI text now warns it can interrupt containers, VMs and sharing. |
| `ct state invalid drop` | **Done** at the top of input, output and forward. |
| "Active" only checked table and marker | **Fixed.** A canonical fingerprint of the live rules is stored in the journal (journal version 2, legacy v1 still readable). A modified rule (you added a harmless loopback accept) turned status to Unknown while Release stayed available. |
| Unfinished `applying` journal unrecoverable | **Fixed.** Startup reconcile promotes an exactly matching owned table to active and otherwise leaves state untouched; Release is available for unknown states and clears a stale journal. Crash-before and crash-after-apply are tested with simulated crashes. |
| Disconnect/Stop with the firewall active | **Verified live and deliberate:** the table stays, direct traffic times out, and GUI Release restores connectivity. |
| Route "guard" might not hold | **Answered empirically, and the answer matters:** after an external disconnect, `ip -4 route show proto 200` returned nothing and `ip route get 1.1.1.1` chose the underlay, so the `/1` routes **do not survive tunnel loss**. Only the firewall blocked the traffic. You changed the status logic to verify journaled routes are actually present and to say "direct traffic may use the underlay unless the Sentry firewall is active". Correct and important. |
| Stuck DNS/DHCP journal when the adapter vanishes | **Fixed.** The first restart test exposed a startup loop (address recovery treated the expected missing-device response as fatal and the socket never came back); recovery now clears the journaled address when `ip` confirms the adapter is gone. A good example of the lab paying for itself. |
| Underlay interface frozen at apply time | **Open.** |
| Relay UDP allowed on every port | **Open, investigated** (see UDP finding below). |
| Preflight fails when `ufw`/`iptables-save` is not installed | **Open.** |
| Lab code in the production daemon; `monitor.py` size; ground-truth NIC capture | **Open.** |

Also good: Disconnect treating SoftEther error 37 (already disconnected) as a successful, idempotent disconnect when Sentry's own cleanup succeeds; idempotent repeated Stop cleanup; journal version bump with a legacy path; docs updated alongside each step.

## New findings

1. **A failed post-apply verification leaves the machine blocked.** In `apply_connected_policy()`, if `ownership_verify_failed` or the new `rules_verify_failed` is raised after the table loaded, nothing removes the table: it stays active with an `applying` journal and a default-drop policy. You already hit this: your first VM enable "correctly refused to report Active" because nft prints `icmpv6 type` rules without the redundant `meta l4proto ipv6-icmp`, and the normalizer had to be taught that. Another nft version may print some other construct differently, and then Enable will block the user's network and report failure. Recommended:
   - On verification failure, delete the table Sentry just created (it holds the unique marker, so the removal is safe), clear the journal, and report the error.
   - Make the check version-robust: compare structure from `nft --json list table` (chains, hook, priority, policy, rule count, expressions) instead of the pretty-printed text, or add that as the primary check and keep the text fingerprint as a secondary signal.
   - Test the normalizer against the `nft` versions on your target distributions (Mint 21 and 22, Debian 12, and a current Fedora if you ever support it) using saved `nft list table` outputs as fixtures.
2. **After an `nft` upgrade the journaled fingerprint can mismatch** the new rendering, turning a correct table into "Unknown". It fails safe (Release stays available), but document it, or store a structural digest that survives pretty-printer changes.
3. **A flushed table is a silent unprotected window.** If another tool runs `nft flush ruleset` or deletes the table, status becomes Unknown and offers Release, but nothing re-applies the policy or tells the user loudly. The journal stores a digest only, not the policy parameters, so Sentry cannot re-render the rules. Store the validated parameters (underlay, tunnel, relay, port) in the journal, add a `repair`/re-apply path that runs the same checks as Enable, push an event to the GUI when protection disappears, and test with `nft flush ruleset` in the lab.
4. **After tunnel loss nothing reconnects.** The lock stays, which is the intent, but the user is blocked until they act. The reconnect-with-backoff watcher from the roadmap is now the missing half of the loss story; its relay rule is already in the policy.
5. **DHCP renewal while locked is untested.** The DHCP client uses `AF_PACKET`, which should bypass netfilter, but that is an inference. Test it with a short server lease (below).
6. **The relay UDP rule remains broad.** The test showed the acceleration flow between a local ephemeral UDP port and a relay UDP port (`40003` in that session, not a constant). `ip daddr <relay> udp` with no port is the correct conservative rule while acceleration is on.

## The UDP acceleration option: the installed client is probably older than your source tree

Your log says `AccountDetailSet /DISABLEUDP:yes` was rejected and the installed `vpncmd` help does not list it. In **this repository's source** (`src/Cedar/Command.c`, last changed 2026-02-21) the `AccountDetailSet` command defines a `DISABLEUDP` parameter and applies it to `ClientOption->NoUdpAcceleration`. The installed client in your VMs and host reports "Version 4.44 Build 9807, compiled 2025/04/16", so it is most likely built from older code than your tree. I have not built or run it, so treat this as a strong lead, not a confirmed fix.

Suggested check: build `vpnclient` and `vpncmd` from your own checkout, install them in a VM, run the `AccountDetailSet` help, and try `/DISABLEUDP:yes`. If it works, disable acceleration for the app-managed profile, verify with `AccountStatusGet` and a capture that no UDP flows remain, then remove the UDP rule from the policy so the only outbound hole is TCP to the relay. This also fits the packaging plan, where you would ship the SoftEther client built from the same source anyway, and it removes the version skew between what you review and what runs.

## Smaller observations

- The new ingress rule accepts neighbor solicitation and advertisement on the tunnel; routers advertisements are not accepted, which is right.
- `_recover_firewall_table()` prints problems to stderr only; the GUI status carries the user-facing message, which is fine, but also log it to the journal at a distinct level so it shows in `journalctl -u softether-sentry`.
- `test_single_instance.py::test_second_instance_requests_activation_from_primary` still fails in my sandbox for the same reason (a single `processEvents()` is not guaranteed to deliver the activation); wait for the signal instead.
- The three new shell scripts (`test_firewall_forwarding.sh`, `test_firewall_restart.sh`, `test_firewall_stop.sh`) follow the same guarded pattern with rollback timers; keep them in one `vm-lab/` or `scripts/` directory rather than the application directory.

## Using the lab to close the open items

You now have a lab that can answer three questions quickly:

1. **Short lease on the server.** Lower the DHCP lease time of the lab hub's SecureNAT (check the server `DhcpSet` help for the exact option) to something like 60 to 120 seconds. Then watch real T1 renewal, T2 rebind, a NAK path, and renewal **while the firewall is active** without waiting 30 minutes. This closes the long-standing "timed renewal and rebind unverified" item and finding 5 above.
2. **Ground-truth capture.** Record the client NIC (`VBoxManage modifyvm <vm> --nictrace1 on --nictracefile1 <file>.pcap`; verify option names on your version) and assert from the pcap that, with the firewall active and the tunnel killed, only relay-bound traffic and DHCP appear. Today every check is from inside the client.
3. **Interference tests:** `nft flush ruleset` and `systemctl restart nftables` with the table active (finding 3), UFW enabled, Docker installed, an Ethernet-to-second-NIC change (underlay frozen), and an IPv6 echo through the lab's IPv6 path with the firewall on and off.

## Recommended next steps (in order)

1. Make the apply path fail safe (delete your own table on verification failure) and add structural verification plus multi-version `nft` fixtures (finding 1).
2. Store policy parameters in the journal and add a repair/re-apply action and a loss event (finding 3).
3. Run the short-lease and interference tests in the lab, with NIC capture, and record them in FIX_LOG.
4. Build the client from your tree; test `/DISABLEUDP:yes`; if it works, drop the UDP rule.
5. Handle underlay changes (regenerate the table atomically, or match the relay without naming the underlay interface).
6. Reconnect with backoff after tunnel loss, then **lock-before-connect** using a relay set so a new relay can be added explicitly.
7. Fix the preflight's missing-binary handling, gate or extract the lab code, split `monitor.py`.
8. After that: own-server profile and credentials, always-on/boot lockdown, coexistence with UFW/firewalld/Docker, packaging, and an independent security review.

---

# Review of branch `codex/firewall-renewal-and-capture` (`e72bd77` … `539678f`, 2026-12-28 to 12-30) and GUI feature gaps

Note on where the work is: nothing new was pushed to `codex/linux-client-gui` (still `d5639b9`). The new work, **26 commits (49 files, +5,908/-482)**, is on a **new branch, `codex/firewall-renewal-and-capture`**, and is not merged into the GUI branch. Method: fetched `539678f`, ran the suite (**390 pass, 1 fails in my sandbox: the same `test_single_instance` timing test as before**; `ruff` clean; `mypy` clean on 28 files); read the full FIX_LOG additions, the `firewall_manager.py`, `monitor.py` and `state.py` diffs, the translation code, the tray and widget code, and the ROADMAP/HANDOFF plans. I did not read the ten new VM shell scripts line by line, the `.ts` catalogs in detail, or the server-UI design beyond its architecture section. Live results are from your FIX_LOG.

## Verdict

**Excellent progress, no blocking errors.** The lab is now producing exactly the kind of evidence the project needed: timed DHCP renewal under the firewall, NIC-level captures from outside the client, failover behavior, and honest records of what is still unproven. One systemic bug in the new translation work needs fixing early (below).

## What was done (verified against the diff and log)

- **Firewall repair and recovery:** journal version 3 stores the validated policy parameters (underlay, tunnel, relay, port). A fixed `repair_firewall` action re-applies *only* the saved policy, and only when the live VPN path matches it, the table is absent, preflight passes, and the saved fingerprint still equals the current template's. This is the repair path I asked for. A loss/recovery of the table is now logged.
- **Failed verification is retained, deliberately.** I had recommended deleting the table when post-apply verification fails. You chose the opposite: keep the table and the `applying` journal, report Unknown, and keep Release available. On reflection your choice is defensible: the table was loaded from Sentry's own template and still allows the tunnel and relay, so retaining it fails closed without cutting an established VPN, and the user is told how to release it. I withdraw that recommendation, with one caveat: make sure the GUI message says plainly "the firewall is on but could not be verified" so users are not left guessing.
- **Clear Guard (GUI):** the Actions panel can run the idempotent cleanup for a guarded VPN state after an unexpected loss; `state.py` now allows Disconnect from any state with `network_guarded`. Validated in the VM.
- **Evidence from the lab:**
  - **DHCP renewal at T1 under the active firewall** (about 30 minutes, with DHCP, routes, DNS and firewall all still active). This closes the longest-standing "timed renewal unverified" item for T1. T2/rebind and expiry remain open.
  - **Stability check:** 20 VPN and DNS checks over five minutes with the firewall on; public IP via the tunnel; an `enp0s8`-bound request blocked.
  - **NIC captures** (VirtualBox, all client NICs): during firewall-on tunnel loss the NAT NIC carried 71 IPv4 packets, all to or from the relay (42 TCP, 29 UDP), the internal NIC only ARP, the backup NIC nothing. A second capture and a lab-server run found no packets to the test destination. This is the outside observer I recommended.
  - **UDP:** observed relay UDP ports `40003` and `40001` in different sessions, so the port must not be hard-coded; a rollback-protected test that dropped relay UDP ended the session, so acceleration is required in that session; the installed Stable 4.44 `AccountDetailSet` does not offer `DISABLEUDP`, and a Developer Edition 5.02 `vpncmd` built from the tree could not talk to the Stable client. The relay-scoped UDP rule stays. (More on the version question below.)
  - **Underlay failover:** with a second NAT network, direct IPv4 failover works, a VPN connection over the backup underlay works with the firewall off, and **with the firewall on the VPN is lost and not recoverable over the backup NIC** because the relay rule names the original interface. This confirms my "frozen underlay" finding and shows exactly where reconnect and policy regeneration are needed.
  - **Coexistence preflight:** an empty unrelated nftables table makes Enable refuse (fail closed), as designed.
- **Docs:** FIX_LOG, ROADMAP, HANDOFF, SENTRY_DESIGN and READMEs all updated; guided prompts for Sentry startup, closing with an active firewall, and VPN loss are written up as planned work; a separate `docs/linux-server-gui/README.md` records a future server web-management design.
- **Translations:** Qt Linguist catalogs (French partial: 180 entries unfinished; Japanese complete), a Language menu, `run_gui.sh` compiling catalogs, and a contributor README. Good structure.

## Bugs and issues

1. **Systemic translation bug: strings are formatted before they are translated.** About fifty calls in `main.py` have the form `self.tr('Sentry: {0}'.format(message))` (for example lines 214, 509, 534, 604, 606, 621, 715, 771, 805, 1033, 1048, 1166, 1188, 1363). Qt looks up the translation of the *already-formatted* string, which never exists in a catalog, so these messages (tray tooltip, most activity-log lines, status labels) **stay in English even in the Japanese UI**, while the catalog appears to contain them. The correct form is `self.tr('Sentry: {0}').format(message)` (as `connection_prompts.py` and `formatters.py` already do). Your smoke test covered widgets and formatters, so it could not see this. Also, words injected through `.format('start' if is_start else 'stop')` or `'On'/'Off'` are not translatable at all; make them separate `tr()` calls. Add a test that parses the source with `ast` and fails on any `tr(` whose argument is a `.format(...)` call or an f-string, and add one that sets a language and asserts a translated activity-log line.
2. **Firewall relay rule still names the underlay interface** (finding confirmed in the lab). Until it is fixed, a network change under an active firewall silently ends the VPN. Match the relay by address and port without naming the underlay (and, if you want to keep an interface match for DHCP, treat DHCP separately), then add reconnect with backoff.
3. **No reconnect after tunnel loss.** After loss the machine stays blocked (intended) and the GUI shows Guard/Clear Guard, but there is no automatic or one-click reconnect. This is the next functional gap and is already in your planned prompts.
4. **Branch hygiene.** Two long-lived `codex/*` branches now diverge, and `master` is still upstream's. Merge or fast-forward the feature branch into the GUI branch (or open a PR) before more work lands, and consider a short-lived-branch convention.
5. **Flaky test** (`test_single_instance`): still racy (single `processEvents()`); wait on the signal with a timeout.
6. **Version question that affects packaging:** the lab shows two incompatible client lines in play: the installed **Stable 4.44** client (no `DISABLEUDP`) and the **Developer Edition 5.02** from your tree (has the option, cannot manage the Stable client). Decide which SoftEther client you will ship. If Developer Edition: build **both** `vpnclient` and `vpncmd` from the tree, then test it against real VPN Gate relays (which run older servers) and check `AccountDetailSet /DISABLEUDP:yes`; DE also provides standard TLS verification against the system CA store, which is useful for your own server. If Stable: keep the relay UDP rule and drop the expectation of disabling it. Record a small compatibility matrix.
7. **Lab hygiene:** both guests logged RCU stalls under the new kernel and the server needed a manual fsck after an incomplete shutdown. Keep reverting from snapshots rather than repairing guests, shut down cleanly before every capture, and avoid the E1000 NIC model for the new adapter (you already moved to VirtIO). Do not treat the stalls as evidence about Sentry.
8. **Capture timestamps** from VirtualBox traces are near 1969, so they cannot be aligned with GUI logs. Add a marker packet (for example a one-off `ping`/`nc` to a distinctive lab address at the start and end of each scenario) so you can find the window by content, not time.
9. **`vm-lab` and `test_*.sh` files:** ten scripts now sit in `linux-client-gui/`. Move them under `vm-lab/` (or `scripts/vm/`) with a README that states each script's preconditions, rollback behavior and which finding it supports.
10. **Remaining items from earlier reviews that are still open:** preflight missing-binary handling, lab code inside the production daemon, `monitor.py` at 1,823 lines, structural (JSON) rule verification, T2/rebind and expiry tests, ground-truth capture for the *GUI-managed* flows beyond IPv4 numeric requests, IPv6 echo through the lab with the firewall on, UFW/Docker/`nft flush ruleset` interference.

## Missing GUI features

What exists today: country/server browser with search and ascending/descending sort, favorites with editable labels/notes, a details form, Connect/Disconnect/Clear Guard, a safety dashboard (Sentry, SoftEther client Start/Stop, VPN/DHCP/route/DNS status, firewall Enable/Release/Repair), an activity log with a Debug toggle, a tray icon with a one-line status, single-instance guard, trust-on-first-use certificate prompts, service-stopped and favorite-not-listed prompts, a Language menu, and a VM Lab Debug menu.

What the design goals or normal VPN-client expectations call for and the GUI does not yet have:

**Connection and daily use**
1. **A connection detail view:** connected relay, time connected, bytes in/out, tunnel address and gateway, DNS in use, negotiated cipher and whether UDP acceleration is active (the data is available from `AccountStatusGet`).
2. **Reconnect and quick connect:** a Reconnect button, "connect to last server", "connect to a favorite", and a one-click "best Japan server" for your original radio use case.
3. **Auto-reconnect and a VPN-lost prompt** (planned in the roadmap): Reconnect or Release, shown once per loss event.
4. **Desktop notifications:** nothing calls `QSystemTrayIcon.showMessage`, so a lost tunnel is only visible if the window is open. The design requires a clear notification when the tunnel is lost.
5. **Tray that reflects state and can act:** the icon is static and the menu only shows status text, Show and Quit. Add state icons (Protected/Blocked/Unprotected by shape and text, not color alone) and tray actions: Connect/Disconnect, Release firewall.
6. **Verification tools in the UI:** a "Check my IP / run leak test" button (egress IP, DNS resolver in use, IPv6 status, MTU result). The code verifies route lookups only; no actual egress verification exists, and the UI cannot yet say "routing verified".

**Safety and firewall UX**
7. **The planned guided prompts:** start Sentry when it is stopped; closing the window while the firewall is active (leave active / release and close / cancel); VPN loss while locked.
8. **Firewall options and explanation:** a settings area for local-network exception, physical DHCP, and (later) always-on and lock-before-connect, plus a plain-language "what is blocked right now" summary instead of status strings alone.
9. **Clear distinction in the dashboard between three states:** Unprotected, Connected-routing-verified-no-firewall, and Blocked-by-firewall, as the design document specifies.

**Servers and profiles**
10. **Endpoint reachability checks** (the green/gray/red favorite states in the design): the gray state currently means only "not in the catalog"; there is no real probe.
11. **Custom profiles and Custom Connect:** own server, port, hub, authentication types, with credentials in the Secret Service. Today only VPN Gate anonymous connections and the fixed lab profile exist.
12. **Certificate management:** view, compare and forget pinned fingerprints; today they live in the INI file and are invisible.
13. **History:** recently used servers and last-connected times; failed-server marking so a dead relay is not retried blindly.
14. **Operator/logging warning:** show the public-relay trust warning persistently on the connect action, not only in the first-use dialog.

**Settings, help and supportability**
15. **A Settings dialog:** catalog URL, refresh on start, route/DNS management switches, DNS source, notification and tray behavior, start at login, minimize to tray; today these are INI-file edits or environment variables.
16. **Diagnostics:** export a redacted support bundle (status, journals' summaries, recent log, versions), copy-to-clipboard, log search/level filter.
17. **First-run/onboarding and prerequisites check:** is Sentry installed and running, is the user in the control group, is the SoftEther client present and which build, are `nft` and `systemd-resolved` available; with a clear fix path for each.
18. **About/version/help:** application and Sentry version, protocol version, links to the guides (translated quick-reference guides are in the roadmap).
19. **Hide developer features in release builds:** the VM Lab Debug menu and Debug controls should be gated.

**Accessibility and polish**
20. **Accessibility is not implemented in code:** I found no accessible names or descriptions, mnemonics, keyboard shortcuts or tab-order handling, while the design lists keyboard operation, screen readers and scalable text as requirements. Add accessible names to the dashboard cards and buttons, shortcuts for Refresh/Connect/Disconnect/Release, a keyboard walkthrough test, and verify with a screen reader and a larger font size. The hard-coded dark palette and `pt` sizes in style sheets deserve a high-contrast/large-text check.
21. **Complete the translation pass** (French is 180 entries short) after fixing the `tr()` formatting bug, and decide how raw SoftEther and Sentry messages are presented to non-English users.

## Recommended next steps (in order)

1. Fix the `tr()` formatting bug and add the AST lint and a language test (small, high value).
2. Merge the feature branch into the GUI branch; move the shell scripts into `vm-lab/` with a README.
3. Make the relay rule interface-independent, add reconnect with backoff, and implement the three planned prompts together with tray notifications (they are one feature: telling the user what happened).
4. Decide the SoftEther client line to ship and write the compatibility matrix; test `/DISABLEUDP:yes` with a DE-built pair.
5. Complete the remaining lab items: T2/rebind and expiry with a short lab lease, IPv6 echo with the firewall on, `nft flush ruleset` with the repair path, UFW/Docker interference.
6. Add the connection detail view and the egress/leak check, then the Settings dialog and diagnostics export.
7. Start lock-before-connect with a relay set, then custom profiles and credentials, certificate management, onboarding, accessibility work, and packaging with an independent review.

---

# Review of `codex/linux-client-gui` at `931b6a3` (2026-12-30/31) and the next 10 steps

Where the work is now: the firewall branch (`f8e5458`) has been **merged into `codex/linux-client-gui`**, which now sits at `931b6a3`; the old `codex/firewall-renewal-and-capture` branch is a subset and can be deleted. Since my last review: 25 commits, 25 files, +2,455/-985. Method: fetched and checked out `931b6a3`, ran the suite (**404 pass, 0 fail, `ruff` clean, `mypy` clean on 28 files**, so the previously flaky single-instance test is fixed), and read the FIX_LOG and ROADMAP additions, `FIREWALL_TEST_PLAN.md`, the `firewall_policy.py` and `firewall_preflight.py` diffs, and the DHCP probe changes. I did not read the new backup-reconnect shell script, the regenerated `.ts` catalogs, or the new Sentry README section in detail, and I ran nothing live. Live results are from your docs.

## Verdict

**Strong, no blocking errors.** Almost everything I listed last time is either done or consciously deferred with a recorded reason. The project is now well past "does it connect" and into "does it hold up when things go wrong", which is the right place to be.

## Status of my last list

| My finding | Status |
|---|---|
| `tr()` called on pre-formatted strings (about 50 places) | **Fixed.** Templates are translated before formatting, display labels translated separately, state comparisons use untranslated identifiers, plus an AST regression test and a Japanese runtime-catalog test. Language change now offers **Restart now / Cancel**. |
| Relay rule named the underlay interface | **Fixed for the relay rule.** Relay TCP/UDP and replies now match the relay address and port, not one NIC. The route journal and DHCP exception are still tied to the selected underlay; your docs say so honestly ("does not implement full interface migration"). |
| No reconnect over a backup underlay | **Validated manually, not automated.** Firewall-on failover passed in the final run: session dropped, backup-bound direct HTTPS stayed blocked, GUI Disconnect/Clear Guard then Connect re-established the VPN over the backup NIC with tunneled HTTPS working, direct backup still blocked, primary route restored, Release removed the table. Host capture: relay traffic on both NICs, nothing to `1.1.1.1:443`. |
| Flaky `test_single_instance` | **Fixed** with a bounded `QSignalSpy` wait. |
| Preflight failing on missing tools | **Changed, not as I suggested.** It now names the missing tool and still refuses (fail closed). See issue 2. |
| T2/rebind and expiry unverified | **Done at lifecycle level** in the lab with bounded `--wait-for-t1/t2/expiry` probes (refuse leases over 600 s, apply, wait, renew/rebind, release or confirm expiry cleanup). T1 renewal at about 150 s on a 300 s lease; T2 rebind about 270 s; expiry removes the journaled address with no RELEASE. |
| Active UFW | **Validated:** Enable refused with UFW enabled under rollback; UFW restored. |
| Branch divergence, scripts clutter | Branches merged. Scripts are still in `linux-client-gui/` (now about 15 `test_*.sh`). |
| `monitor.py` size, lab code in the daemon, structural rule verification, IPv6 and firewalld/Docker tests | Open. |

## What is good

- **The test plan document is excellent.** `FIREWALL_TEST_PLAN.md` separates completed checks from remaining ones, says "do not repeat unless a source change affects it", lists safe stopping conditions, and ends with a clear completion boundary, including the sensible rule not to hold ordinary source work for an environment you do not have. Keep this style.
- **Probe discipline:** the timed lifecycle probes are bounded, refuse long leases, release and journal-clean after themselves, and say in the docs exactly what they do not cover (injected timeouts are not wire loss; the Sentry event loop and firewall are not exercised).
- **You kept recording failed attempts** (the earlier route-restoration miss, the setup attempt that stopped at its baseline check). That is what makes the passing run believable.
- **Mixed evidence handled correctly:** the final reconnect pass is described as verifying the path in that run, "not establishing that route restoration is deterministic".

## Issues and recommendations

1. **Relay exception is now global.** `ip daddr <relay> tcp dport <port> accept` and the UDP rule no longer name an interface or user, so any local process can reach the relay address outside the tunnel. For a connected-state policy that is acceptable (it is the one address already trusted by the tunnel), but restrict it to root's `vpnclient` with `meta skuid 0` (and keep it that way when UDP acceleration remains on), so a user-level program cannot use the bootstrap hole.
2. **Preflight: refuse-on-missing-tool is a test-phase rule, not a product rule.** On a system with nftables but without `ufw`, `iptables-save` or `ip6tables-save` (common on minimal Debian and newer distributions), Enable will always be refused even though nothing is managing the firewall. Absence of a manager is evidence of absence; only an *installed* manager that cannot be inspected should refuse. Decide this before packaging (a package can also declare what it needs).
3. **Underlay migration is the largest remaining functional hole.** With the firewall on, a link change still needs a manual Disconnect/Clear Guard/Connect. The real problem is deeper than the rule: the relay `/32` route, the DHCP underlay exception and the journal are tied to one NIC and one gateway. Sentry should detect an underlay change (a watcher), re-pin the relay route to the new best path, update the DHCP exception, and reconnect with backoff, while the lock stays on.
4. **Route restoration after the primary link returns was not deterministic** (one run failed at 20 seconds; another needed `ip -4 route flush cache`). Do not just lengthen the wait. Capture `ip -4 route show`, `ip -4 route show cache`, NetworkManager's connection state, route metrics and `ip route get <relay> fibmatch` before and after the restoration, and find what delays the primary default route (NM `ipv4.route-metric`, DHCP timing, a cached nexthop exception, or Sentry's own relay pin). Decide which component should make the choice.
5. **Relay resets during reconnect** (captured TCP resets from the relay for flows sourced through the primary) suggest connection attempts leaving by a path the relay no longer expects, which is another symptom of issue 3: a half-migrated route state. Resolve it in the watcher work rather than treating it as a relay quirk.
6. **The lab profile is the bottleneck for the remaining tests.** The IPv6 comparison cannot run in the client VM because its NAT underlay has no working public IPv6, and the GUI-managed firewall cannot run against the lab server because the lab profile deliberately skips DHCP, routes, DNS and firewall. The lab server already runs SecureNAT with DHCP, and the lab has static IPv6. If the lab profile becomes a real **custom server profile** that goes through the full managed path, you can test IPv6 leak/block, the Sentry event loop with a short lease (the T1/T2/expiry behavior in the real service, not the probe), and firewalld/Docker coexistence (in a throwaway VM) against a server you control, without depending on VPN Gate relays that reset or vanish.
7. **Probe results use injected timeouts.** T2 and expiry were tested by returning timeouts to the lifecycle, not by dropping packets. A cheap complement: on the lab server, drop DHCP replies with a firewall rule for a bounded time and observe the same sequence on the wire (and, later, inside the Sentry loop).
8. **Structural verification of the live rules and multi-version `nft` fixtures** are still open. The fingerprint is text-based; add a structural check from `nft --json list table` and store saved outputs from your target distributions as test fixtures.
9. **Housekeeping:** move the `test_*.sh` scripts into `vm-lab/` with a README per script (preconditions, rollback, which finding it supports); move the comments file into `docs/`; delete the merged branch; keep `monitor.py` (1,823 lines) from growing by splitting firewall control and lab code out first.
10. **SoftEther client pair** (Stable 4.44 versus the Developer 5.02 in your tree) is still undecided and your roadmap rightly lists it as a packaging prerequisite. It also decides whether UDP acceleration can ever be disabled.

## Recommended next 10 steps (in order)

1. **Housekeeping and branch cleanup (small).** Delete the merged branch, move scripts into `vm-lab/` with per-script READMEs, move the comments file under `docs/`, and add `meta skuid 0` to the relay accepts (with a test), then re-run the relay-scope check in the VM.
2. **Make the lockdown automatic and one-click recoverable.** Add a setting "Enable firewall automatically after the VPN is verified" (off by default), a **Reconnect** button that runs the validated Clear Guard then Connect sequence, desktop notifications for connect, loss and firewall changes, and the VPN-loss prompt (Reconnect or Release, once per loss event). This is the user-facing kill switch, built from pieces you have already validated.
3. **Decide the SoftEther client pair.** Build `vpnclient` and `vpncmd` from your tree, install both in a fresh VM, test against VPN Gate relays and the lab server, check `AccountDetailSet /DISABLEUDP:yes`, TLS verification behavior and the pinned-certificate flow, and record a compatibility matrix in the docs.
4. **Promote the lab profile to a custom server profile.** Server, port, hub, anonymous/password authentication, credentials in the Secret Service, and the full managed path (DHCP, routes, DNS, firewall). Gate the old "VM Lab Debug" menu behind a development switch or remove it.
5. **Underlay change handling in Sentry.** A watcher for default-route and link changes that re-pins the relay route, updates the DHCP exception, and reconnects with backoff while the lock stays on; investigate and fix the non-deterministic primary-route restoration with the diagnostics listed in issue 4.
6. **Close the IPv6 gap in the lab.** With step 4, run the IPv6 echo and DNS tests with the firewall on and off, add the capture marker packets, and decide the IPv6 policy (block remains the expected answer for public relays). Add a disposable VM with firewalld and Docker installed for the refused-coexistence tests, leaving their policies untouched.
7. **Harden verification and preflight.** JSON-structural rule check, `nft` version fixtures from Mint 21/22 and Debian 12, and the "missing manager means absent manager" preflight rule with tests for each installed/absent/uninspectable combination.
8. **Wire-level and service-loop lease tests.** Drop DHCP replies on the lab server to test T1/T2/expiry on the wire, then repeat them inside the managed Sentry event loop with a short lab lease and the firewall active.
9. **Lock-before-connect and always-on design, then implementation.** A relay set (named nft set) so the first connection and later relay changes do not require regenerating the table, an explicit "connecting with lock" state, and an early-boot mode as an opt-in. Write the design and tests (namespace plus lab) before the code.
10. **GUI completeness and release readiness.** Connection details view (relay, uptime, bytes, tunnel address, DNS, cipher, UDP state), an egress/leak check button, a Settings dialog, a redacted diagnostics export, accessibility (accessible names, shortcuts, keyboard walkthrough), the first-run prerequisites check, split `monitor.py`, and a dry-run package install/uninstall on a clean Mint VM. Then request an independent security review of Sentry and the firewall rules before any wording stronger than "routing verified".

---

# Review of `179f39a` (2026-12-31), then: packaging, updates, and what to build next

Since my last review: 2 commits (`a676e73`, `179f39a`), 49 files, +4,617/-449. Method: checked out `179f39a`, ran the suite (**420 pass, 0 fail; `ruff` clean; `mypy` clean on the 28 configured files**), read the FIX_LOG additions, `run_gui.sh` (the launcher that installs and updates Sentry), the test list, and the diff stat. I did not read `firewall_manager.py`, `monitor.py` or `main.py` line by line this round, so code-level comments below are limited to what the FIX_LOG and tests show; I ran nothing live.

## What changed and my assessment

**Done well**
- **Additive firewall coexistence.** Preflight no longer refuses unrelated nftables tables or iptables rules; it inspects them and leaves them alone. Active UFW and firewalld are still refused; a pre-existing table at the reserved `inet softether_sentry` name is refused. The ownership comment is now a key/value label (`SoftEtherVPN-GUI`, component, random instance ID) with the old forms still recognized, and repair can remove orphaned `inet` tables carrying that exact project label before one verified apply. It never removes unmarked tables.
- **Relay exception scoped to root** (`meta skuid 0` on TCP and UDP), validated live: a regular-user direct HTTPS attempt to the relay timed out while the tunneled HTTPS worked, and the in-guest capture showed the live relay TCP and bidirectional UDP acceleration. You correctly note that UID 0 is not a per-process identity.
- **Structural nft check** from `nft --json list table` (three hooked drop-policy chains, rule counts, root-UID matches on both relay rules) in addition to the text fingerprint, with schema fixtures for two layouts.
- **Shutdown & Clean Up:** disconnects the VPN, restores journaled address/routes/DNS, stops the SoftEther client, removes all Sentry-labeled tables, stops Sentry, and **keeps the firewall on and reports exactly what failed** if restoration cannot be verified. Live-validated: Sentry inactive, no `vpnclient`, no table, both original default routes back, no rollback timers left.
- **Service-startup bug found by the journal:** the hardened unit deliberately omits `CAP_CHOWN`, but startup called `os.chown`, causing a restart loop before the socket existed. You removed the calls (systemd now creates the directory with the right group), added a start limit (3 per minute) and a launcher retry for socket readiness, and bumped the protocol. This is exactly how the hardening should surface mistakes.
- **Installed natural T1 renewal with the firewall active** (lease renewed, DHCP/routes/DNS/firewall all stayed active).
- **VPN-loss prompt, About dialog with the Apache-2.0 text, hover guidance, safety-card descriptions, checkbox contrast, and a read-only GitHub release check.** Documentation updated alongside each change.

## Issues and recommendations

1. **The installed Sentry is copied from a user-writable checkout to a root service.** `run_gui.sh` compares `sentry/*.py` with `/usr/lib/softether-gui/sentry` and, after a `[y/N]`, runs `sudo install` of the checkout's files and restarts the service. For development this is convenient, but it is a privilege boundary problem for a release: any process running as your user can edit the checkout, and the next update approval installs that code as root. The installed product must never take code from a user-writable tree. Root-owned files from a package (or a checksum-verified tarball installed by root) are the boundary. Keep `run_gui.sh` as a clearly labeled developer launcher.
2. **The window close button now runs the same confirmed shutdown flow as "Shutdown VPN & Sentry."** Your design says the GUI may close or minimize without stopping Sentry or removing the lock. Make sure the close dialog offers three choices (minimize to tray, quit the GUI only, or shut down VPN and Sentry), that the default is the least destructive one, and that the tray path stays available when the window is closed with the firewall active.
3. **The update check phones GitHub at startup.** For a privacy tool, a request to `api.github.com` before the VPN is up reveals to the network and to GitHub that this machine runs the application, and under an active firewall it is blocked or goes through the tunnel unpredictably. Make it opt-in (or manual), cache the result, skip when the firewall blocks direct traffic, and prefer sending it through the tunnel when connected.
4. **The firewall fixtures are synthetic.** The schema JSON files are handwritten representatives, not captures. Replace them (or add to them) with real `nft --json list table inet softether_sentry` outputs from the distributions you support, recorded by a script.
5. **Repair removes labeled orphans, then applies.** As described this is two steps with a short unprotected gap between them. Use one atomic `nft -f` transaction (delete the old table and add the new one together) so protection never lapses during a repair.
6. **The extra status lines and the firewall code keep growing in the same files:** `monitor.py` is now 2,012 lines and `main.py` 1,981 (it was 1,366 two reviews ago). The FIX_LOG also notes 69 mypy issues across modules outside the configured set. The split I keep suggesting is now blocking maintainability: move firewall control, update checks and shutdown orchestration out of `monitor.py` into modules under `sentry/`, and split the GUI window into controller classes (firewall controller, updates controller, favorites/profiles). Then widen `mypy` a module at a time.
7. **Eighteen `test_*.sh` scripts still live in `linux-client-gui/`.** Move them to `vm-lab/` (with one README per script), so the application directory only contains the application.
8. **Coexistence is validated only for an empty unrelated table.** Active foreign chains, firewalld and Docker remain untested; your own text says so. Since the forward chain drops by default, Docker and VM users will see container networking stop; keep the warning and add a tested option to allow forwarding from local bridges to the tunnel only.

## Tarball or something else? Installation and update plan

**Short answer: do both, in this order. A tarball is the right release artifact to start with; a `.deb` built from the same tree is the right installation method for users; an apt repository is the right update method later. Do not build an in-app self-updater yet.**

### Why not only a tarball, and why not something else

- A plain tarball with a script that copies files as root is essentially what `run_gui.sh` already does. It is fine as an intermediate step if the script is **run by root from a root-owned, checksum-verified tree**, not from the user's checkout.
- Your stack needs system integration that only a real package does well: a root systemd service, a dedicated group, a root-owned state directory, a desktop entry, icons, and a clean uninstall that also removes Sentry's firewall table, routes and DNS state. `dpkg` gives you file ownership, upgrade/downgrade/remove/purge semantics, dependency resolution and a standard update path.
- Flatpak, Snap and AppImage are poor fits: the application must install a privileged system service and talk to host nftables, systemd and resolved. Sandboxed formats either cannot do that or need holes that defeat their purpose. Keep the GUI and Sentry as a system package.

### What to put in the release

1. **Source tarball** (`softether-gui-<version>.tar.gz`) made with `git archive` (reproducible, with `SOURCE_DATE_EPOCH`), plus `SHA256SUMS` and a detached signature (for example minisign or GPG), attached to a GitHub release. This is the audit and build-from-source path and the input to the `.deb`.
2. **A `.deb`** built from that tarball by a script in the repository (`tools/build_deb.sh`) and by a GitHub Actions workflow. One architecture first (`amd64`), as you already decided.
3. A single **`VERSION`** file used by the GUI (About), Sentry (status), the package and the update check, separate from the Sentry protocol number.

### Suggested package layout (FHS)

- `/usr/lib/softether-gui/` GUI code, `sentry/` (root-owned, not writable by users), and the SoftEther client files you decided to ship (or depend on a distribution package once you pick the client pair).
- `/usr/bin/softether-gui` (launcher), `/usr/share/applications/softether-gui.desktop`, icons under `/usr/share/icons/hicolor/...` (provide several sizes), translations under `/usr/share/softether-gui/translations`.
- `/lib/systemd/system/softether-sentry.service` with the group and start-limit settings folded in (no `/etc` drop-in needed), plus a tmpfiles or `StateDirectory` for `/var/lib/softether-sentry`.
- Python dependencies: decide this early. Today `requirements.txt` pins `PySide6>=6.8`, which forces a pip-installed virtualenv. If the GUI also runs on the PySide6 in current Debian/Ubuntu/Mint repositories, the `.deb` can declare normal `Depends:` and get security updates from the distribution; otherwise the package must ship its own pinned, hash-verified environment (large, and you own its updates). Test the GUI against the distribution's PySide6 version before choosing.

### Maintainer scripts

- `postinst`: create the `softether-sentry` group, enable and start the service. **Do not silently add the installing user to the group** (it grants control of a privileged service). Have the GUI's first-run check explain and offer "add me to the group" through an authorized helper, or print the exact command.
- `prerm`: run the existing clean-up path (disconnect, restore address/routes/DNS, remove Sentry's firewall tables, stop the client, stop Sentry) before files are removed; refuse or warn if clean-up cannot be verified, since removing the program while a firewall table is active would leave the user blocked.
- `postrm purge`: remove `/var/lib/softether-sentry` only after the above.
- Upgrades: stop, clean up, replace, start. A firewall table that survives a restart is adopted by the new Sentry, which is the behavior you want; test it.

### Updates, in increasing ambition

1. **Now:** notify-only (manual check or opt-in), showing the release notes and the asset links, with checksum and signature verification instructions. No installation from the GUI.
2. **Next:** "Download and verify" button that fetches the `.deb` over HTTPS, verifies the checksum and signature against a public key embedded in the application, then shows the exact `pkexec apt install ./file.deb` (or opens the file with the system installer) for the user to confirm. Keep the previous package for rollback.
3. **Later:** host a signed apt repository (you already list this) so updates arrive through the normal system updater. Then the in-app check only needs to say "an update is available".
4. Never let the GUI (an unprivileged process) hand code to the privileged service. Updates go through the package manager, with Sentry's protocol check refusing to serve a mismatched GUI with a clear "update required" message.

### Test matrix for packaging (on clean Mint snapshots)

Fresh install; install, connect, enable firewall, then upgrade (firewall table must persist and be adopted); downgrade; remove; purge; install over a development checkout; uninstall while the firewall is active; reinstall; first run with no group membership; first run without `systemd-resolved` or `nft`.

## Good next features, prioritized

1. **Packaging and release pipeline** (tarball, checksums, signature, `.deb`, clean install/upgrade/uninstall tests). This is what turns the project from a developer tool into something another person can try, and it forces the launcher-versus-installer separation fixed above.
2. **Automatic reconnect and the underlay watcher.** The biggest missing behavior in everyday use: after a link change or relay reset, the user is blocked until manual Clear Guard and Connect. Include backoff, a visible "reconnecting" state, and re-pinning of the relay route.
3. **Custom server profile with credentials.** It serves your own security goal (a server you control), removes dependence on flaky public relays for testing, and unlocks the IPv6, coexistence and service-loop tests still open.
4. **Lock-before-connect and always-on mode.** Today the firewall is enabled after a connection (manually or by the automatic setting); a true kill switch blocks traffic from the moment protection is requested, before the first connection attempt, and optionally at boot.
5. **Connection details and leak check.** Relay, uptime, bytes, tunnel address, DNS, cipher, UDP state, and a "check my connection" button (egress address, DNS resolver, IPv6 result, MTU probe). This is what lets the UI honestly say "routing verified."
6. **Local-network exception** (printers, NAS, casting) as a deliberate firewall option, off by default with a clear explanation. Users will ask for this first.
7. **Smart server selection for your original use case:** real reachability probes for favorites (the green/gray/red states), "connect to the best Japan server", failover to the next favorite when one fails, and recent/last-used servers.
8. **Tray states and notifications** (Protected/Blocked/Unprotected by shape and text, tray actions for Connect/Disconnect/Release, notifications on loss and recovery).
9. **Settings dialog and diagnostics export.** Catalog URL, update-check policy, DNS choice, firewall options, and a redacted support bundle.
10. **Accessibility and translations:** accessible names, shortcuts, keyboard walkthrough, scalable text; finish French.
11. Later: IPv6 routing (for your own server), per-application or per-destination exceptions (consider carefully; they weaken the lock), Windows and macOS clients, and the server-management GUI from your `docs/linux-server-gui` plan.

## Recommended order for the next weeks

1. Housekeeping: move the shell scripts to `vm-lab/`, start splitting `monitor.py` and `main.py`, widen `mypy`, replace synthetic nft fixtures with captures, make repair atomic, fix the close-button semantics, make the update check opt-in.
2. Tarball plus checksum and signature, built by a script and CI; a root-owned installer path; `VERSION` file.
3. `.deb` with maintainer scripts and the packaging test matrix; decide the PySide6 source and the SoftEther client pair at the same time.
4. Reconnect and underlay watcher, then the custom server profile.
5. Lock-before-connect and always-on, then connection details and leak check, then local-network exception and server selection.
