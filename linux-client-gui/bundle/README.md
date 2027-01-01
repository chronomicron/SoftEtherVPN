# Experimental Linux install bundle

This is an early install prototype for Debian, Ubuntu, and Linux Mint systems that use systemd and APT. It installs the GUI and managed Sentry, provides a desktop launcher, and includes an uninstaller. It is intended for a disposable test VM. The GUI still includes developer-facing VM Lab Debug controls, so this is not a public release build.

The bundle includes the repository's Apache License 2.0 text. PySide6 is installed separately at the pinned version shown in `app/bundle-requirements.txt` and remains subject to its own license terms.

The bundle does not include SoftEther VPN Client or `vpncmd`. Before making system changes, the installer checks for Python 3.10 or newer, `python3-venv`, `sudo`, `pkexec`, systemd, APT, and executable SoftEther Client tools at `/usr/local/vpnclient/vpnclient` and `/usr/local/vpnclient/vpncmd`. If something is missing, it prints the required package or files and where to obtain them, opens the official SoftEther download page when the Client is missing, and waits for the user to install the prerequisite before checking again. Install SoftEther VPN Client from the [official SoftEther Project downloads](https://www.softether.org/Download). The installer creates a Python virtual environment and downloads the pinned PySide6 dependency, so installation needs internet access. This is a source-based install prototype, not a signed package or production release.

Extract the tarball and run `./install.sh` as the desktop user. The installer uses `sudo` for system changes, adds the desktop account to the `softether-sentry` group, installs Sentry under `/usr/lib/softether-gui`, and installs the GUI under `/opt/softether-gui`. Sign out and back in after install so the new group membership is active. The first GUI launch starts Sentry through a system authorization prompt when the service is inactive. The GUI shutdown action cleans up VPN/network/firewall state and asks Sentry to exit without a second password prompt.

Run `./uninstall.sh` as the desktop user to remove the GUI and managed Sentry files. It preserves per-user settings and favorites, SoftEther VPN Client files, and the Sentry group. It does not remove user data or independently alter unrelated firewall tables.

The prototype installer may stop an active Sentry service during an update. It does not flush nftables rules. Test install, upgrade, uninstall, and recovery in a disposable VM before using it on a daily system.
