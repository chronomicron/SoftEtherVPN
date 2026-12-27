#!/usr/bin/env bash
set -Eeuo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_ROOT="$(cd -- "$SCRIPT_DIR/.." && pwd)"
ISO_PATH="${MINT_ISO:-$PROJECT_ROOT/vm-downloads/linuxmint-22.3-cinnamon-64bit.iso}"
ISO_SHA256="a081ab202cfda17f6924128dbd2de8b63518ac0531bcfe3f1a1b88097c459bd4"
LAB_NETWORK="${SOFTETHER_LAB_NETWORK:-SoftEtherLab}"
VM_ROOT="${VBOX_VM_ROOT:-$HOME/VirtualBox VMs}"
SHARED_DIR="${SOFTETHER_LAB_SHARE:-$SCRIPT_DIR/shared}"

usage() {
  cat <<'USAGE'
Create and manage the two VirtualBox VMs used by the SoftEther lab.

Usage:
  create_vm.sh create client|server
  create_vm.sh start client|server
  create_vm.sh nat-on client|server
  create_vm.sh nat-off client|server
  create_vm.sh status client|server
  create_vm.sh help

VMs use one isolated Internal Network named SoftEtherLab. The second NIC is
disabled unless nat-on is explicitly requested for package downloads. Turn it
off again before traffic-leak or lockdown tests.
USAGE
}

fail() {
  printf 'Error: %s\n' "$*" >&2
  exit 1
}

require_vboxmanage() {
  command -v VBoxManage >/dev/null 2>&1 || fail 'VBoxManage is not installed or not on PATH.'
}

vm_name_for_role() {
  case "$1" in
    client) printf '%s' 'SoftEther-Lab-Client' ;;
    server) printf '%s' 'SoftEther-Lab-Server' ;;
    *) fail "Unknown VM role '$1'. Use client or server." ;;
  esac
}

vm_size_for_role() {
  case "$1" in
    client) printf '%s %s' 4096 30720 ;;
    server) printf '%s %s' 2048 25600 ;;
    *) fail "Unknown VM role '$1'. Use client or server." ;;
  esac
}

require_known_vm() {
  local vm_name="$1"
  VBoxManage showvminfo "$vm_name" >/dev/null 2>&1 \
    || fail "VM '$vm_name' is not registered. Create it first."
}

require_powered_off() {
  local vm_name="$1"
  local vm_state
  vm_state="$(VBoxManage showvminfo "$vm_name" --machinereadable \
    | sed -n 's/^VMState="\([^"]*\)"$/\1/p')"
  [[ "$vm_state" == 'poweroff' ]] \
    || fail "VM '$vm_name' must be powered off before changing its adapters (current state: ${vm_state:-unknown})."
}

create_vm() {
  local role="$1"
  local vm_name memory_mb disk_mb vm_dir actual_sha256
  local -a vm_settings

  vm_name="$(vm_name_for_role "$role")"
  read -r memory_mb disk_mb <<<"$(vm_size_for_role "$role")"
  require_vboxmanage

  [[ -f "$ISO_PATH" ]] || fail "Linux Mint ISO not found at '$ISO_PATH'. Set MINT_ISO to its path."
  command -v sha256sum >/dev/null 2>&1 || fail 'sha256sum is required to verify the Mint ISO.'
  actual_sha256="$(sha256sum -- "$ISO_PATH" | awk '{print $1}')"
  [[ "$actual_sha256" == "$ISO_SHA256" ]] \
    || fail "Mint ISO checksum mismatch. Expected $ISO_SHA256, got $actual_sha256."

  if VBoxManage showvminfo "$vm_name" >/dev/null 2>&1; then
    fail "VM '$vm_name' already exists. Nothing was changed. This helper will not delete or overwrite VMs."
  fi

  mkdir -p "$VM_ROOT" "$SHARED_DIR"
  vm_dir="$VM_ROOT/$vm_name"
  printf 'Creating %s with %s MiB RAM and a %s MiB dynamically allocated disk.\n' \
    "$vm_name" "$memory_mb" "$disk_mb"
  printf 'Network 1 will use isolated Internal Network %s. Network 2 will be disabled.\n' "$LAB_NETWORK"

  VBoxManage createvm --name "$vm_name" --ostype Ubuntu_64 \
    --basefolder "$VM_ROOT" --register
  VBoxManage modifyvm "$vm_name" \
    --memory "$memory_mb" \
    --cpus 2 \
    --vram 128 \
    --graphicscontroller vmsvga \
    --boot1 dvd \
    --boot2 disk \
    --nic1 intnet \
    --intnet1 "$LAB_NETWORK" \
    --nic2 none \
    --clipboard disabled \
    --draganddrop disabled

  VBoxManage createhd --filename "$vm_dir/$vm_name.vdi" \
    --size "$disk_mb" --format VDI
  VBoxManage storagectl "$vm_name" --name SATA \
    --add sata --controller IntelAhci --portcount 2 --bootable on
  VBoxManage storageattach "$vm_name" --storagectl SATA \
    --port 0 --device 0 --type hdd --medium "$vm_dir/$vm_name.vdi"
  VBoxManage storageattach "$vm_name" --storagectl SATA \
    --port 1 --device 0 --type dvddrive --medium "$ISO_PATH"
  VBoxManage sharedfolder add "$vm_name" --name SoftEtherLabShare \
    --hostpath "$SHARED_DIR" --automount --auto-mount-point /mnt/softether-lab-share

  printf '\nCreated %s. Start it with:\n  %q start %s\n' "$vm_name" "$0" "$role"
  printf 'Install Linux Mint from the attached ISO. The shared folder may require Guest Additions inside the guest.\n'
}

start_vm() {
  local vm_name
  vm_name="$(vm_name_for_role "$1")"
  require_vboxmanage
  require_known_vm "$vm_name"
  VBoxManage startvm "$vm_name" --type gui
}

set_nat() {
  local role="$1" state="$2" vm_name
  vm_name="$(vm_name_for_role "$role")"
  require_vboxmanage
  require_known_vm "$vm_name"
  require_powered_off "$vm_name"

  if [[ "$state" == on ]]; then
    printf '%s\n' 'Enabling a temporary NAT adapter. It can reach networks through the host.' \
      'Use this only for setup/downloads, then run nat-off before leak or lockdown tests.'
    VBoxManage modifyvm "$vm_name" --nic2 nat
  else
    VBoxManage modifyvm "$vm_name" --nic2 none
    printf '%s\n' 'The NAT adapter is disabled. Only the isolated Internal Network remains enabled.'
  fi
}

show_status() {
  local vm_name
  vm_name="$(vm_name_for_role "$1")"
  require_vboxmanage
  require_known_vm "$vm_name"
  VBoxManage showvminfo "$vm_name" --machinereadable \
    | grep -E '^(name|VMState|memory|cpus|nic1|intnet1|nic2|SATA-0-0|SATA-1-0)='
}

main() {
  local action="${1:-help}"
  case "$action" in
    create)
      [[ $# -eq 2 ]] || { usage >&2; exit 2; }
      create_vm "$2"
      ;;
    start)
      [[ $# -eq 2 ]] || { usage >&2; exit 2; }
      start_vm "$2"
      ;;
    nat-on)
      [[ $# -eq 2 ]] || { usage >&2; exit 2; }
      set_nat "$2" on
      ;;
    nat-off)
      [[ $# -eq 2 ]] || { usage >&2; exit 2; }
      set_nat "$2" off
      ;;
    status)
      [[ $# -eq 2 ]] || { usage >&2; exit 2; }
      show_status "$2"
      ;;
    help|-h|--help)
      usage
      ;;
    *)
      usage >&2
      exit 2
      ;;
  esac
}

main "$@"
