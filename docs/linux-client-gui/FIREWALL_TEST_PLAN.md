# Connected firewall test plan

Updated 2026-12-30

This plan separates completed client-VM checks from tests that need a different
network or an additional firewall manager. It covers the opt-in connected-state
Sentry firewall only. Boot lockdown and IPv6 VPN routing are not implemented.

## Latest client-VM inventory

The read-only inventory on `enp0s8` found Sentry service active, VPN Gate
disconnected, and the Sentry table absent. UFW was active and enabled, with
UFW chains present in the nftables-backed iptables rules. Firewalld and Docker
were inactive. A public IPv6 route lookup existed, but the numeric IPv6 HTTPS
probe failed immediately, so this VM still has no usable public IPv6 baseline.
The VPN status command returned SoftEther error code 1 while disconnected.
This inventory changed no state. Keep the currently active UFW policy untouched.

## Results already recorded

| Check | Result | Scope |
| --- | --- | --- |
| Source policy, preflight, ownership, release, crash recovery | Passed automated tests | Fake runner and policy tests |
| Enable/release and tunnel egress | Passed | Client VM, initially empty firewall baseline |
| Disconnect and Stop while firewall active | Passed | Client VM; block remained until Release |
| Sentry restart and exact-table recovery | Passed | Client VM |
| Automatic five-minute rollback | Passed | Temporary client-VM table |
| Forwarded traffic | Passed | Disposable routed namespaces through client VM |
| Empty unrelated nftables table refusal | Passed | GUI Enable refused, left probe table untouched |
| Active UFW refusal | Passed | UFW enabled under rollback; GUI Enable refused; UFW then restored to its prior inactive state |
| Firewall-on VPN backup reconnect | Passed in final run | Backup tunnel egress, direct-backup block, primary-route restore, Release, timer cleanup; one earlier route-restoration attempt failed |
| Tunnel-loss IPv4 check and capture | Passed for one target/window | Underlay-bound `1.1.1.1:443` timed out and was absent from the captured NIC |
| DHCP T1, T2/rebind, expiry | Passed in manual lifecycle probe | Isolated lab; did not exercise Sentry event loop or firewall |

Do not repeat those checks unless a source change affects their behavior or a
specific repeatability result is needed.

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

### 2. Active firewalld and Docker coexistence refusal

The current client VM has neither firewalld nor Docker active. The Sentry
preflight already rejects unrelated nftables tables, and source tests cover
known manager states. A live manager test needs a disposable VM with the manager
already configured. Never disable or flush a pre-existing policy to make this
test pass. With VPN, DHCP, routes, and DNS active and Sentry firewall inactive,
confirm that enabling Sentry is refused and that the manager's rules remain
unchanged. Capture before/after `nft list ruleset`, then report the exact
manager and VM distro/version. Existing system firewall state should remain in
place after the check.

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

## Safe stopping conditions

- If any preflight state is unexpected, stop before applying a table or taking
  an interface down.
- Keep each rollback timer armed until the script or GUI verifies cleanup.
- If VPN loss leaves Sentry in guarded state, use GUI Disconnect/Clear Guard
  before trying to connect again.
- Release the Sentry firewall only through the GUI unless a test script's
  rollback timer is explicitly removing its own table.
- Record exact script output and GUI activity-log lines. Host captures can
  contain private traffic and should be kept local.

## Current completion boundary

The original connected-firewall behavior and common recovery scenarios have
client-VM evidence. The only planned live firewall coverage that cannot be
completed in the present environment is active firewalld/Docker policy and
direct public IPv6 behavior. Those require a disposable manager-enabled VM and
an underlay with working public IPv6. Do not hold ordinary source work or
documentation cleanup for an environment that is unavailable.
