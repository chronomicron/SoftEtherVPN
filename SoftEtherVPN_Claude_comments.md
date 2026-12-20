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
