# Linux GUI development handoff

Updated: 2026-12-21

This is a short current-status handoff for the next development session. The
repository rules and file map remain in the root [AGENTS.md](../../AGENTS.md).

## Current state

- Work is on the local branch `codex/linux-client-gui`. `origin` is upstream and
  `myfork` is the user's fork. Do not push unless the user asks; never push to
  `origin`.
- The Linux-first PySide6 preview browses VPN Gate servers, keeps per-user
  settings/cache/favorites, supports favorite notes and catalog-presence marks,
  and uses the existing SoftEther VPN Client through Sentry.
- Sentry uses protocol/socket v14. It reports SoftEther service and app-managed
  VPN Gate session state, associates its latest GUI heartbeat with a random GUI
  instance ID and kernel-reported PID, and cleans up only verified obsolete
  same-user monitors.
- `SentryController` classifies VPN action results and reconciles connection
  state. The main window still owns visible messages, prompts, and status
  rendering.
- Development checks are in `linux-client-gui/.venv`. At handoff, the GUI suite
  passed (101 tests), Ruff passed, and mypy passed its configured source set.
  This environment is for development only; the installed app should not
  require `.venv`.

## Important limits

- A connected SoftEther session does not mean that the VPN adapter has an IP,
  the system routes or DNS use the tunnel, or traffic egress is protected.
- The address-only dhclient hook is a manual experiment. It is not connected to
  the GUI or Sentry monitor and has not been exercised against the live adapter.
- No route, DNS, egress verification, firewall integration, or kill switch is
  implemented. Keep the dashboard and docs explicit about this.
- VPN Gate relays are untrusted and may observe traffic not protected
  end-to-end. Certificate pinning is trust-on-first-use.

## Next work

The next network step is the manual address-only experiment described in
[ROADMAP.md](ROADMAP.md) and the DHCP section of [FIX_LOG.md](FIX_LOG.md). With
the user at the computer, validate applying the lease address only, gateway
reachability through the VPN adapter, renewal, release, and behavior on more
than one relay. Keep routes and DNS untouched. Record the exact observed
results before choosing a DHCP backend or wiring anything into Sentry.

Do not begin route, DNS, or firewall implementation based only on the earlier
DHCP ACK capture. The Claude review's validation and privilege notes remain in
[`SoftEtherVPN_Claude_comments.md`](../../SoftEtherVPN_Claude_comments.md); its
older status sections are historical, while this handoff and the roadmap carry
the current project state.

## Development commands

From `linux-client-gui/`:

```bash
. .venv/bin/activate
QT_QPA_PLATFORM=offscreen python -m pytest -q
python -m ruff check .
python -m mypy
```

Run the preview from the same directory with `python main.py` after installing
the runtime dependencies. Check `git status` before editing or committing, and
keep all changes local unless the user explicitly asks to push.

## Read first

- [Prototype usage](../../linux-client-gui/README.md)
- [Product and architecture overview](README.md)
- [Roadmap](ROADMAP.md)
- [Fix log](FIX_LOG.md)
- [Sentry design](SENTRY_DESIGN.md)
- [Sentry prototype notes](../../linux-client-gui/sentry/README.md)
