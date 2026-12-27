#!/usr/bin/env bash
set -Eeuo pipefail

PROJECT_ROOT="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")/.." && pwd)"
SHARE_NAME="SoftEtherGUI"
GUEST_MOUNT="/mnt/softether-gui"

usage() {
  cat <<'USAGE'
Add the SoftEtherVPN checkout as a read-only VirtualBox shared folder.

Usage:
  share_project.sh add VM_NAME

Run on the VirtualBox host. The target VM must be powered off so the share
persists across VM restarts. The guest needs VirtualBox Guest Additions.
USAGE
}

fail() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

add_project_share() {
  local vm_name="$1" details state
  command -v VBoxManage >/dev/null 2>&1 || fail 'VBoxManage is not installed or not on PATH.'
  details="$(VBoxManage showvminfo "$vm_name" --machinereadable 2>/dev/null)" \
    || fail "VirtualBox VM '$vm_name' is not registered or is unavailable."
  state="$(sed -n 's/^VMState="\([^"]*\)"$/\1/p' <<<"$details")"
  [[ "$state" == poweroff ]] || fail "VM '$vm_name' must be powered off to add a persistent share (state: ${state:-unknown})."
  if grep -q '^SharedFolderNameMachineMapping[0-9]*="SoftEtherGUI"$' <<<"$details"; then
    fail "The '$SHARE_NAME' share already exists on '$vm_name'. Inspect it with VBoxManage showvminfo '$vm_name' --details."
  fi

  VBoxManage sharedfolder add "$vm_name" \
    --name "$SHARE_NAME" \
    --hostpath "$PROJECT_ROOT" \
    --readonly \
    --automount \
    --auto-mount-point "$GUEST_MOUNT"
  printf 'Added read-only share %s to %s.\nHost folder: %s\nGuest mount: %s\n' \
    "$SHARE_NAME" "$vm_name" "$PROJECT_ROOT" "$GUEST_MOUNT"
  printf 'Start the VM, then check the guest mount. The guest user may need vboxsf group membership.\n'
}

main() {
  [[ $# -eq 2 ]] || { usage >&2; exit 2; }
  case "$1" in
    add) add_project_share "$2" ;;
    help|-h|--help) usage ;;
    *) usage >&2; exit 2 ;;
  esac
}

main "$@"
