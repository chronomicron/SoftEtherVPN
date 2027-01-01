# Experimental Linux install bundle

This is an early install prototype for Debian, Ubuntu, and Linux Mint systems that use systemd and APT. It installs the GUI and managed Sentry, provides a desktop launcher, and includes an uninstaller. It is intended for a disposable test VM. The GUI still includes developer-facing VM Lab Debug controls, so this is not a public release build.

The bundle includes the repository's Apache License 2.0 text. PySide6 is installed separately at the pinned version shown in `app/bundle-requirements.txt` and remains subject to its own license terms.

The bundle does not include SoftEther VPN Client or `vpncmd`. Before making system changes, the installer checks for Python 3.10 or newer, `python3-venv`, `sudo`, `pkexec`, systemd, APT, and executable SoftEther Client tools at `/usr/local/vpnclient/vpnclient` and `/usr/local/vpnclient/vpncmd`. If something is missing, it prints the required package or files and where to obtain them, opens the official SoftEther download page when the Client is missing, and waits for the user to install the prerequisite before checking again. Install SoftEther VPN Client from the [official SoftEther Project downloads](https://www.softether.org/Download). The installer creates a Python virtual environment and downloads the pinned PySide6 dependency, so installation needs internet access. If PySide6 cannot be installed, it prints the exact venv command to retry. It also starts a Qt smoke test and, if the X11 platform plugin reports missing libraries, prints the corresponding APT packages when known. PySide6's wheel includes Qt, so a separate Qt SDK install is not required. See Qt's [getting-started requirements](https://doc.qt.io/qtforpython-6/gettingstarted.html) and [Linux platform requirements](https://doc.qt.io/qtforpython-6/overviews/qtdoc-linux-requirements.html). This is a source-based install prototype, not a signed package or production release.

## Download and install

Download `linux-client-gui/dist/softether-gui-prototype-linux-amd64.tar.gz` from the repository branch containing this prototype. Save it in `~/Downloads`, open a terminal, and run:

```bash
cd ~/Downloads
tar -xzf softether-gui-prototype-linux-amd64.tar.gz
cd softether-gui-prototype
chmod +x install.sh uninstall.sh
./install.sh
```

The archive already marks both scripts executable. The `chmod` command is a safe fallback if the download or extraction tool did not preserve those bits. Run the installer as the desktop user, not with `sudo` in front. It uses `sudo` for system changes, adds the desktop account to the `softether-sentry` group, installs Sentry under `/usr/lib/softether-gui`, and installs the GUI under `/opt/softether-gui`. Sign out and back in after install so the new group membership is active. The first GUI launch starts Sentry through a system authorization prompt when the service is inactive. The GUI shutdown action cleans up VPN/network/firewall state and asks Sentry to exit without a second password prompt.

To remove the GUI and managed Sentry files, return to the extracted directory and run `./uninstall.sh` as the desktop user. It preserves per-user settings and favorites, SoftEther VPN Client files, and the Sentry group. It does not remove user data or independently alter unrelated firewall tables.

The prototype installer may stop an active Sentry service during an update. It does not flush nftables rules. Test install, upgrade, uninstall, and recovery in a disposable VM before using it on a daily system.
