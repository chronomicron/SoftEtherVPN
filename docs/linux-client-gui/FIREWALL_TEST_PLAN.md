# Connected firewall test plan

Updated 2026-12-31

This plan separates completed client-VM checks from tests that need a different
network or an additional firewall manager. It covers the opt-in connected-state
Sentry firewall only. Boot lockdown and IPv6 VPN routing are not implemented.

## Latest client-VM inventory

An earlier read-only inventory on `enp0s8` found Sentry active, VPN Gate
disconnected, and the Sentry table absent. At that time UFW was active and
enabled, while firewalld and Docker were inactive. The later successful
coexistence test below passed its manager preflight, so UFW was inactive during
that run. Firewalld was subsequently installed for its active-manager refusal check,
then stopped and disabled. UFW's current state has not been re-inventoried. A
public IPv6 route existed in the earlier inventory, but numeric IPv6 HTTPS
failed, so this VM still has no usable public IPv6 baseline. The inventories
changed no state.

## Results already recorded

| Check | Result | Scope |
| --- | --- | --- |
| Source policy, preflight, ownership, release, crash recovery | Passed automated tests | Fake runner and policy tests |
| Enable/release and tunnel egress | Passed | Client VM, initially empty firewall baseline |
| Disconnect and Stop while firewall active | Passed | Client VM; block remained until Release |
| Sentry restart and exact-table recovery | Passed | Client VM |
| Automatic five-minute rollback | Passed | Temporary client-VM table |
| Forwarded traffic | Passed | Disposable routed namespaces through client VM |
| Empty unrelated nftables table coexistence | Passed | Client VM; Sentry Enable and Release preserved the empty probe table, then the test removed only that table and stopped its rollback timer |
| Active UFW refusal | Passed | UFW enabled under rollback; GUI Enable refused; UFW then restored to its prior inactive state |
| Firewall-on VPN backup reconnect | Passed in final run | Backup tunnel egress, direct-backup block, primary-route restore, Release, timer cleanup; one earlier route-restoration attempt failed |
| Tunnel-loss IPv4 check and capture | Passed for one target/window | Underlay-bound `1.1.1.1:443` timed out and was absent from the captured NIC |
| DHCP T1, T2/rebind, expiry | Passed in manual lifecycle probe | Isolated lab; did not exercise Sentry event loop or firewall |
| Installed Sentry T1 renewal with firewall active | Passed | Client VM; lease renewed while DHCP/address, routes, DNS, and firewall remained active |
| Shutdown & Clean Up with an active VPN and inactive Sentry firewall | Passed | Client VM; GUI closed, Sentry stopped, no `vpnclient` process or Sentry table remained, and ordinary underlay default routes remained |

Do not repeat those checks unless a source change affects their behavior or a
specific repeatability result is needed.

The installed-Sentry renewal script started at 17:50 EST and observed the
lease-renewal event at 18:05 EST. The lease was already partway through its
3600-second lifetime when the script began, so this run took about 15 minutes.
The script reported DHCP, routes, DNS, and firewall active after renewal.

## Remaining live checks

### 1. Environment inventory

The inventory has now run in the client VM. Run it again only after the VM's
firewall-manager or underlay configuration changes:

```bash
cd ~/SoftEtherVPN-GUI/linux-client-gui
sudo bash ./test_firewall_environment_preflight.sh enp0s8
```

This reports Sentry/VPN/firewall state, active manager services, nftables
tables, IPv6 routes, and whether the underlay has a working numeric-IP IPv6
HTTPS path. It changes no system state.

### 2. Active firewalld and Docker manager behavior

**Active firewalld refusal passed in the client VM.** The test installed
firewalld 2.1.1, armed a five-minute stop timer, and started the manager. The
nftables inventory showed `table inet firewalld`. With the VPN connected and
Sentry firewall inactive, GUI Enable was refused with `firewalld is active or
its state is unrecognized; coexistence is not validated`. The Sentry table was
absent. The terminal then stopped firewalld and its rollback timer. Because
package installation enabled the systemd unit, verify it is disabled before a
reboot if the test setup should not persist. This validates safe refusal, not
coexistence with active firewalld rules.

Docker behavior remains open. The empty-table test confirms Sentry can add
and release its own table while preserving an unrelated empty table. It does
not validate coexistence with active rule chains. Never disable or flush a
pre-existing policy to make this test pass. With VPN, DHCP, routes, and DNS
active and Sentry firewall inactive, verify Docker's rules stay unchanged
through Sentry Enable and Release, or document the expected safe refusal.
Capture before and after `nft list ruleset`, then report the manager and VM
distro/version.

### 3. IPv6 direct-egress behavior

The current VM has an IPv6 default route but the no-firewall public IPv6 HTTPS
baseline failed. This cannot validate Sentry's IPv6 behavior. Use an underlay
where the baseline probe in the inventory script succeeds. Then connect the
VPN, confirm Sentry IPv4 routes/DNS are active, and enable the Sentry firewall
with its five-minute rollback. Repeat the exact same numeric IPv6 HTTPS probe
bound to the underlay. Expected result for the current policy is blocked direct
IPv6. Check a packet capture for that destination during the probe. Finally
release the firewall in the GUI and verify the table is absent. Do not infer
IPv6 tunneling from an IPv4 VPN session.

### 4. Optional repeatability check

The final firewall-on backup reconnect passed all checks, while one prior run
did not observe the primary relay route returning within the test window. This
is a repeatability follow-up, not a blocker to repeat the entire matrix. Run
`test_firewall_backup_reconnect.sh` only when the client VM is back to a clean
baseline, the GUI VPN is disconnected, the firewall table is absent, and both
underlays are up. The script prints when host capture may stop.

### 5. Relay TCP/UDP UID allowance

**Passed in the client VM on 2026-12-31.** The generated TCP and UDP relay
rules include `meta skuid 0`. `vpnclient` was running as UID 0. The installed
table and the read-only rendered-policy/`nft --check` script both showed the
UID match. With relay `219.100.37.118:443` and the firewall Active, the HTTPS
egress probe succeeded and returned `219.100.37.240`. A regular-user direct
HTTPS attempt to the relay timed out. An in-guest capture on `enp0s8` showed
the established TCP relay on port 443 and bidirectional UDP acceleration on
port 40003, with no captured direct-user probe flow. The host capture helper
reported the VM as powered off despite the active guest, so the capture was
made inside the guest instead. The capture process ended on its planned
40-second timeout (143 packets captured, zero dropped).

The UID match limits the exception to UID 0, not specifically to the
`vpnclient` process. This is focused validation of one connected relay and
one VM run. Keep the test in the disposable client VM.

The original procedure was:

1. Confirm `vpnclient` is running as UID 0 with `ps -C vpnclient -o pid=,uid=,comm=`.
2. Run `test_firewall_relay_interface_scope.sh <underlay> <relay-ip> <tcp-port>`
   to check the rendered rules and `nft --check`. This script does not load a
   firewall table.
3. With the VPN connected and the managed firewall Active, capture the relay
   on the selected underlay while generating a small HTTPS request through the
   VPN. Confirm the SoftEther session stays established and the tunnel request
   succeeds. If the session negotiated UDP acceleration, confirm relay UDP
   packets continue as well as the TCP connection traffic. UDP need not be
   present if that particular session did not negotiate acceleration.
4. As the ordinary desktop user, attempt a short direct TCP connection to the
   same relay endpoint. It should be blocked by the local output policy. The
   test relies on the successful SoftEther session to establish relay
   reachability and does not treat a capture alone as proof of rule ownership.
5. Stop the capture and release the Sentry firewall in the GUI. Confirm the
   table is inactive and no rollback is left armed.


## Safe stopping conditions

- If any preflight state is unexpected, stop before applying a table or taking
  an interface down.
- Keep each rollback timer armed until the script or GUI verifies cleanup.
- If VPN loss leaves Sentry in guarded state, use GUI Disconnect/Clear Guard
  before trying to connect again.
- Release the Sentry firewall only through the GUI unless a test script's
  rollback timer is explicitly removing its own table.
- Repair may remove only `inet` tables carrying the exact
  `owner=SoftEtherVPN-GUI; component=Sentry; instance=<32 hex digits>` label,
  plus the recognized legacy Sentry label. Every unrelated table must remain.
- Record exact script output and GUI activity-log lines. Host captures can
  contain private traffic and should be kept local.

## Current completion boundary

The original connected-firewall behavior and common recovery scenarios have
client-VM evidence. Active UFW and firewalld refusal are validated. Docker
manager behavior remains optional compatibility evidence. Direct public IPv6
still needs an underlay with working IPv6 egress. Do not disable pre-existing
manager policy to make a coexistence test pass.

## Broader product validation, not a repeat of this test round

- Test a real DHCP packet-loss sequence and the installed Sentry renewal loop
  with the firewall active. The manual T2/expiry checks used injected
  lifecycle timeouts. The fixed `VM Lab Debug` profile skips managed DHCP,
  routing, DNS, and firewall setup, so it cannot exercise this full path.
- Exercise `nft flush ruleset` and the GUI Repair/recovery path only in a
  disposable VM with no unrelated rules. This can remove all rules in that
  guest's network namespace, so it is not an operation for the current VM.
- Add JSON-structural live-rule checks and fixtures from target nft versions.
  The current ownership lookup is JSON-based, while the rule fingerprint is
  derived from normalized text output.
- Investigate underlay migration and primary-route restoration in a focused
  run. The final firewall-on reconnect passed, but one earlier restoration
  check failed. Captured relay resets are not yet causally explained.
- Before packaging, decide how absent firewall inspection tools should be
  handled. They currently cause an explicit fail-closed refusal. Keep
  inspection failures fail-closed.
