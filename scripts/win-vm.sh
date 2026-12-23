#!/bin/bash
# Run a bash script inside the Windows runner VM (QEMU on Bob).
#
# The VM is reached through Bob over SSH, so the Linux host needs Bob
# reachable and the VM running. Paths can be overridden for another machine.
#
#   WIN_VM_HOST=justadreamer@100.104.151.41
#   WIN_VM_DIR=~/.hermes/vms/windows-runner
#   WIN_VM_PORT=2222
#
# Usage: scripts/win-vm.sh path/to/script.sh [--copy local-file ...]
set -euo pipefail

host=${WIN_VM_HOST:-justadreamer@100.104.151.41}
vm_dir=${WIN_VM_DIR:-.hermes/vms/windows-runner}
port=${WIN_VM_PORT:-2222}

script=$1
shift || true
if [ ! -f "$script" ]; then
    echo "win-vm: $script not found" >&2
    exit 1
fi
base=$(basename "$script")
copies=()
while [ $# -gt 0 ]; do
    case "$1" in
        --copy)
            copies+=("$2")
            shift 2
            ;;
        *)
            echo "win-vm: unknown argument $1" >&2
            exit 1
            ;;
    esac
done

scp -q "$script" "$host:/tmp/"
for extra in "${copies[@]}"; do
    scp -q "$extra" "$host:/tmp/"
done

ssh -o BatchMode=yes "$host" bash -s <<EOF
set -e
key="\$HOME/$vm_dir/id_ed25519"
[ -f "\$key" ] || key="$vm_dir/id_ed25519"
scp -q -P $port -i "\$key" /tmp/$base Administrator@127.0.0.1:C:/Users/Administrator/
$(for extra in "${copies[@]}"; do echo "scp -q -P $port -i \"\$key\" /tmp/$(basename "$extra") Administrator@127.0.0.1:C:/Users/Administrator/"; done)
ssh -o StrictHostKeyChecking=no -i "\$key" -p $port Administrator@127.0.0.1 'C:\\msys64\\usr\\bin\\bash.exe -l /c/Users/Administrator/$base'
EOF
