# Linux Client GUI Preview

This is a Linux SoftEther VPN GUI prototype. It fetches the VPN Gate CSV catalog and displays servers in an expandable country-to-server tree. Its monitor-only Sentry companion exchanges local heartbeats and status with the GUI. The interface is a catalog and monitoring preview: it does not start SoftEther, connect to a VPN, configure routes, or change firewall rules.

## Run locally

```bash
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python main.py
```

The window refreshes the catalog when it opens. Use **Refresh list** to fetch it again. The last valid catalog is cached locally. Favorites are stored locally as well.

The tree shows VPN Gate's reported metrics. A server marked **Listed** is present in the latest catalog; that does not mean the VPN endpoint has been tested or that a connection will succeed.

## Interface layout

- A high-contrast safety dashboard stays at the top. It shows protection availability, Sentry health and heartbeat, SoftEther monitoring status, and firewall status. VPN protection is explicitly unavailable in this preview.
- The resizable main area has the country and server browser on the left, with search, sorting, Countries, and Favorites controls. The compact tree shows sessions, uptime, speed, and ping.
- The dark right panel keeps the action buttons at the top. Selecting a server fills a consistent labeled form with country, server name, IP, sessions, uptime, speed, ping, score, catalog presence, logging, and operator.
- A terminal-style activity log spans the bottom. It records catalog refreshes, favorite changes, Sentry status transitions, and button actions.

**Refresh list** and **Add to favorites** work. **Connect** and **Disconnect** are interface previews only: clicking either records that no VPN action was performed. SoftEther connection control is not implemented yet.

## Monitor-only Sentry preview

When the GUI starts, it connects to a per-user Unix socket and starts the Sentry monitor process if needed. The safety panel displays Sentry health and heartbeat counts. The socket and JSON protocol are described in [sentry/README.md](sentry/README.md). At this stage, VPN and firewall status are explicitly reported as unmonitored; this is not a kill switch and does not protect or route network traffic.

## Per-user settings and data

On Linux, the preview writes `settings.ini` under Qt's per-user application config directory (normally `~/.config/SoftEtherVPN/LinuxClientGuiPreview/`). The catalog cache and favorites are kept under the per-user app data directory (normally `~/.local/share/SoftEtherVPN/LinuxClientGuiPreview/`). Each login therefore has separate settings and favorites.

`settings.ini.example` shows the supported settings. `paths/data_directory` can override where the catalog cache and favorites are stored; paths beginning with `~` are expanded. The application never stores user data in its install folder.
