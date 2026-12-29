# SoftEther VPN Server Web Management UI

## Purpose

This document records an exploratory direction for a future server-management
interface. It is a separate workstream from the Linux VPN Client GUI and does
not describe an implemented product. The goal is one approachable browser UI
for an administrator who manages several SoftEther VPN Servers from a daily
workstation.

## Proposed user experience

The administrator opens the management UI in a browser on their own computer,
chooses a saved server such as **Osaka**, and presses **Connect**. The profile
can show a friendly location or role label alongside the actual host name or
IP address, SSH user, and connection state. The UI then presents information
for that verified server and makes it clear which server is active.

The first version should manage one active server at a time. Switching servers
must close the previous management session, clear old server data, and show the
new verified identity before enabling controls. The location label is for
convenience and must never be treated as proof of server identity.

## Candidate architecture

```text
Administrator's browser
        │ localhost web application
        ▼
Local management companion on administrator's computer
   ├── saved server profiles and session state
   ├── OpenSSH client and local ssh-agent integration
   ├── SSH host-key verification and tunnel lifecycle
   └── fixed, validated SoftEther management operations
        │ authenticated SSH tunnel
        ▼
Remote SoftEther VPN Server management interface
```

The browser provides the complete user-facing experience. A small local
companion provides its backend, owns SSH connections, and talks to the remote
SoftEther management interface through an SSH tunnel. This lets the user
manage servers from one UI without asking them to open a separate interactive
SSH application. The browser should communicate with a backend bound to
localhost by default.

Use the workstation's OpenSSH installation and `ssh-agent` where practical.
The user can unlock or add a key through their existing local workflow, then
choose a saved server and connect in the GUI. Private key contents should stay
on the workstation and should never be uploaded through the browser. If a key
file must be selected, that should be a deliberate local enrollment flow with
clear passphrase handling and storage rules, not the default connection path.

The companion should verify the SSH host key using the user's known-hosts
database or an explicit first-use fingerprint confirmation. It must never
silently accept a changed host key. SSH authentication and SoftEther
management authorization are separate checks. A successful SSH connection
does not by itself prove that the user has permission to administer the VPN
Server.

Before implementation, inspect the supported SoftEther server-management
interfaces and choose how to reach one through the tunnel. Prefer existing
SoftEther management APIs or fixed `vpncmd` operations. The web UI must not
offer arbitrary shell commands or let a browser request arbitrary SSH command
execution. Keep the client-side VPN Gate workflow, server-management
credentials, and SSH credentials as separate concerns.

## Reachability and deployment boundaries

Server profiles may use a public IP, DNS name, or private address. The chosen
endpoint is reachable only when routing, firewall rules, and SSH access allow
the workstation to reach it. A public address alone grants no management
rights. Private addresses require the administrator to have a route through
their organization network or VPN.

The web backend should be local-only by default. Do not expose the local
management UI or a SoftEther management port broadly to the internet. Remote
access to the UI itself, multi-user browser access, reverse proxies, and
centralized hosting need a separate threat model and are outside this initial
proposal.

## Scope to investigate

Start with real administration workflows in the existing two-VM lab and
review the Server Manager and management API behavior before fixing the first
feature set. A useful read-only prototype could show:

- connection state and the verified host identity
- server health and basic service information
- virtual hubs and connected sessions
- recent server events or logs, where a supported interface exposes them

After that is reliable, consider narrowly scoped administrative actions such
as disconnecting a selected session. Confirm sensitive actions with the
server identity and target in view, report results clearly, and keep an audit
record. Use least-privileged remote accounts where SoftEther supports them.

## Open design questions

- Which server-management interface can be safely and reliably carried over
  the SSH tunnel?
- Should profiles store only host, SSH user, and labels, or allow explicit
  references to identities already managed by OpenSSH?
- What SoftEther account or role model provides least-privileged management?
- Which status fields and logs are stable across supported SoftEther versions?
- How should a local companion start, stop, update, and recover without
  requiring the GUI to run with elevated privileges?
- Is localhost-only access sufficient for the first release, with remote UI
  access evaluated later?

## Related work

The two-VM lab history and roadmap entry are in
[`docs/linux-client-gui/ROADMAP.md`](../linux-client-gui/ROADMAP.md). The
existing client GUI's product goals and Sentry boundary are in
[`docs/linux-client-gui/README.md`](../linux-client-gui/README.md).
