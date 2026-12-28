#!/usr/bin/env bash
set -euo pipefail

ACTION="${1:-}"
VM_NAME="${2:-SoftEther-Lab-Client}"
STATE_FILE="${XDG_RUNTIME_DIR:-/tmp}/softether-vm-nictrace-${USER:-user}.state"

usage() {
    printf 'Usage: %s start|stop [VM-name]\n' "$0" >&2
    exit 2
}
[[ "$ACTION" == "start" || "$ACTION" == "stop" ]] || usage
command -v VBoxManage >/dev/null 2>&1 || {
    printf 'VBoxManage was not found on the host.\n' >&2
    exit 2
}

vm_state="$(VBoxManage showvminfo "$VM_NAME" --machinereadable | sed -n 's/^VMState="\([^"]*\)"$/\1/p')"
if [[ "$vm_state" != "running" ]]; then
    printf 'VM %s is not running (state: %s).\n' "$VM_NAME" "${vm_state:-unknown}" >&2
    exit 2
fi

if [[ "$ACTION" == "start" ]]; then
    if [[ -e "$STATE_FILE" ]]; then
        printf 'A capture state file already exists at %s. Stop that capture first.\n' "$STATE_FILE" >&2
        exit 2
    fi
    mkdir -p "$(dirname -- "$STATE_FILE")"
    : >"$STATE_FILE"
    chmod 0600 "$STATE_FILE"
    info="$(VBoxManage showvminfo "$VM_NAME" --machinereadable)"
    nic_entry_re='^nic([1-8])="([^"]+)"$'
    while IFS= read -r entry; do
        [[ "$entry" =~ $nic_entry_re ]] || continue
        nic="${BASH_REMATCH[1]}"
        kind="${BASH_REMATCH[2]}"
        [[ "$kind" != "none" ]] || continue
        capture_dir="$HOME/softether-vm-captures"
        mkdir -p "$capture_dir"
        capture_file="$capture_dir/${VM_NAME}-nic${nic}-$(date +%Y%m%d-%H%M%S).pcap"
        VBoxManage controlvm "$VM_NAME" "nictracefile${nic}" "$capture_file"
        VBoxManage controlvm "$VM_NAME" "nictrace${nic}" on
        printf '%s %s %s\n' "$nic" "$kind" "$capture_file" | tee -a "$STATE_FILE"
    done <<<"$(grep -E '^nic[1-8]="' <<<"$info")"
    if [[ ! -s "$STATE_FILE" ]]; then
        rm -f "$STATE_FILE"
        printf 'No configured VM NICs were found.\n' >&2
        exit 1
    fi
    printf '\nCapture is running. It records every configured VirtualBox NIC.\n'
    printf 'Use "%s stop %s" after the test. Captures may contain private traffic.\n' "$0" "$VM_NAME"
    exit 0
fi

if [[ ! -s "$STATE_FILE" ]]; then
    printf 'No capture state was found at %s.\n' "$STATE_FILE" >&2
    exit 2
fi
while read -r nic kind capture_file; do
    [[ -n "$nic" ]] || continue
    VBoxManage controlvm "$VM_NAME" "nictrace${nic}" off
    printf 'Stopped NIC %s (%s) capture.\nPCAP: %s\n' "$nic" "$kind" "$capture_file"
    printf 'Inspect with: tcpdump -nn -r %q\n\n' "$capture_file"
done <"$STATE_FILE"
rm -f "$STATE_FILE"
