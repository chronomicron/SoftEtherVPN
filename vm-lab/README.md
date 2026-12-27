# Two-VM SoftEther lab setup

This helper creates VirtualBox VM hardware one machine at a time. It does not
install an operating system, SoftEther, Sentry, or firewall rules. It never
deletes existing VMs. Run it from the host's normal desktop terminal, not from
the restricted Codex command environment.

## Before creating the VMs

The helper expects the verified Linux Mint 22.3 Cinnamon ISO at
`vm-downloads/linuxmint-22.3-cinnamon-64bit.iso`. Its SHA-256 is checked before
creating either VM. Override the location with `MINT_ISO=/path/to/file.iso` if
needed.

The default hardware is 4 GiB RAM and a 30 GiB dynamic disk for the client, and
2 GiB RAM and a 25 GiB dynamic disk for the server. Both use two virtual CPUs.
The VM disks grow as guest data is written.

## Create one VM at a time

From the SoftEtherVPN repository folder, run:

```bash
bash vm-lab/create_vm.sh create client
bash vm-lab/create_vm.sh create server
```

Both guests attach to the isolated VirtualBox Internal Network `SoftEtherLab`.
Their second network adapter is disabled by default, so the lab does not
silently gain a NAT path. Both VMs receive a host shared-folder definition at
`vm-lab/shared`. Install VirtualBox Guest Additions in the guests before relying
on its automatic mount.

## Share the working source with the client VM

The source share is separate from `vm-lab/shared`, which is for reports and
test output. From the host's repository folder, power off the client VM and
run:

```bash
bash vm-lab/share_project.sh add se-lab-client
```

Replace `se-lab-client` with the exact VirtualBox VM name if yours differs.
The script exposes the repository root as a persistent, read-only share named
`SoftEtherGUI`, mounted at `/mnt/softether-gui` in the guest. It never shares
the project with the server VM unless you explicitly run it for that VM.

After starting the client VM, check the mount:

```bash
ls /mnt/softether-gui/linux-client-gui
```

If permission is denied, add the guest login to the VirtualBox shared-folder
group and log out and back in:

```bash
sudo usermod -aG vboxsf "$USER"
```

Copy the source into a writable guest directory before installing or testing
it. The host share itself is read-only:

```bash
mkdir -p "$HOME/SoftEtherVPN-GUI"
cp -a /mnt/softether-gui/linux-client-gui "$HOME/SoftEtherVPN-GUI/"
```

The managed Sentry service has a lab-only switch for testing without its IPv4
route and VPN-link DNS stage. After installing the updated
`sentry/system_service.py` into `/usr/lib/softether-gui/sentry/`, enable the
switch only in the client VM with a temporary systemd drop-in:

```ini
[Service]
Environment=SOFTETHER_SENTRY_DISABLE_ROUTE_DNS=1
```

Apply it with `sudo systemctl edit softether-sentry.service`, save the file,
then restart Sentry. The DHCP lease and address still apply, while Sentry-owned
routes and VPN DNS do not. Confirm the behavior in the VM before using this
mode in other tests. To restore normal routing, remove that `Environment=` line
from the drop-in and restart Sentry. The default is enabled, and this setting
does not enable or disable any firewall policy.

Start each installer from the host terminal:

```bash
bash vm-lab/create_vm.sh start client
bash vm-lab/create_vm.sh start server
```

Install Mint in both VMs for the first controlled test. A lightweight Debian or
Ubuntu server guest can be substituted later by changing the server VM's ISO
through VirtualBox settings.

## Temporary package-download access

If a guest needs internet for package installation, power it off first, enable
NAT, start it, then disable NAT again before traffic or firewall tests:

```bash
bash vm-lab/create_vm.sh nat-on client
bash vm-lab/create_vm.sh start client
```

After package setup, shut down the guest from its desktop and run:

```bash
bash vm-lab/create_vm.sh nat-off client
```

Repeat for `server` if needed. The `nat-on` command clearly warns that NAT can
reach networks through the host. Never leave it enabled during leak or lockdown
tests. Do not bridge either VM to the home LAN.

## Limits and safety

- This creates VM definitions and attaches the installer ISO. Mint installation
  and the SoftEther Client/Server and Sentry setup still happen inside the
  guests.
- No firewall policy is enabled by this helper.
- Take a VirtualBox snapshot after each clean OS install and before destructive
  firewall experiments.
- Use the guest console for lockdown recovery. Do not depend on guest SSH while
  testing a policy intended to block network traffic.
- The host-side `vm-lab/shared` directory is intended for test logs and small
  reports. Packet captures may be large and should be stored there only when
  there is enough disk space.
