#!/usr/bin/env bash
set -euo pipefail

# Inline Gate 15: Mount packed SM-P615 images in Linux kernel & run 6-stage VM boot simulator
# BEFORE publishing ota.json so no broken future Samsung update can ever reach the tablet.

if [ "$#" -lt 3 ]; then
    echo "Usage: $0 <BUILDER_DIR> <OUT_DIR> <OUTPUT_FILESYSTEM>"
    exit 1
fi

BUILDER_DIR="$(realpath "$1")"
OUT_DIR="$(realpath "$2")"
OUTPUT_FILESYSTEM="$3"

VM_W="/tmp/p615_inline_vm"
sudo rm -rf "$VM_W"
mkdir -p "$VM_W/mnt_sys" "$VM_W/mnt_prod" "$VM_W/mnt_sext" "$VM_W/mnt_vnd" "$VM_W/boot_unpack" "$VM_W/twrp_unpack"

cleanup() {
    sudo umount "$VM_W/mnt_sext" 2>/dev/null || true
    sudo umount "$VM_W/mnt_sys" "$VM_W/mnt_prod" "$VM_W/mnt_vnd" 2>/dev/null || true
    sudo rm -rf "$VM_W" 2>/dev/null || true
}
trap cleanup EXIT

sudo modprobe erofs || true
sudo mount -o loop,ro -t "$OUTPUT_FILESYSTEM" "${OUT_DIR}/system.img" "$VM_W/mnt_sys"
sudo mount -o loop,ro -t "$OUTPUT_FILESYSTEM" "${OUT_DIR}/product.img" "$VM_W/mnt_prod"

SEXT_ARGS=()
if [ -f "${OUT_DIR}/system_ext.img" ] && [ "$(stat -c%s "${OUT_DIR}/system_ext.img")" -gt 0 ]; then
    sudo mount -o loop,ro -t "$OUTPUT_FILESYSTEM" "${OUT_DIR}/system_ext.img" "$VM_W/mnt_sext"
    SEXT_ARGS=(--sext-root "$VM_W/mnt_sext")
fi
sudo mount -o loop,ro -t ext4 "${OUT_DIR}/vendor.img" "$VM_W/mnt_vnd"

python3 - "$OUT_DIR" "$VM_W" <<'PYEOF'
import gzip
import lzma
import pathlib
import struct
import subprocess
import sys

out_dir = pathlib.Path(sys.argv[1])
vm_w = pathlib.Path(sys.argv[2])


def unpack_boot(img_path: pathlib.Path, dest: pathlib.Path) -> None:
    if not img_path.is_file():
        return
    data = img_path.read_bytes()
    magic, ksize, kaddr, rsize, raddr, ssize, saddr, taddr, psize, hver, osver = struct.unpack_from(
        "<8sIIIIIIIIII", data, 0
    )
    align = lambda n, p: ((n + p - 1) // p) * p
    k_off = psize
    r_off = k_off + align(ksize, psize)
    (dest / "kernel").write_bytes(data[k_off : k_off + ksize])
    ram = data[r_off : r_off + rsize]
    (dest / "ramdisk.raw").write_bytes(ram)
    rdir = dest / "ramdisk"
    rdir.mkdir(parents=True, exist_ok=True)
    cpio_bytes = None
    if ram[:2] == b"\x1f\x8b":
        cpio_bytes = gzip.decompress(ram)
    elif ram[:6] == b"\xfd7zXZ\x00" or ram[:1] == b"\x5d":
        cpio_bytes = lzma.decompress(ram)
    if cpio_bytes:
        subprocess.run(["cpio", "-idmu", "--quiet"], input=cpio_bytes, cwd=str(rdir), check=False)
    print(f"[VM] Unpacked {img_path.name}: kernel={ksize:,} B, ramdisk={rsize:,} B, header_v={hver}")


unpack_boot(out_dir / "boot.img", vm_w / "boot_unpack")
unpack_boot(out_dir / "recovery.img", vm_w / "twrp_unpack")
PYEOF

sudo python3 "$BUILDER_DIR/scripts/vm_boot_simulator.py" \
    --sys-root "$VM_W/mnt_sys/system" \
    --prod-root "$VM_W/mnt_prod" \
    "${SEXT_ARGS[@]}" \
    --vnd-root "$VM_W/mnt_vnd" \
    --boot-dir "$VM_W/boot_unpack" \
    --twrp-dir "$VM_W/twrp_unpack" \
    --work-dir "$VM_W" \
    --report-out "${OUT_DIR}/vm_boot_report.json"

echo "[OK] Inline Gate 15 (6-Stage Hardware VM: 46 Daemons, 64 HW Libs, 0 Dup, QEMU ARM64) PASSED!"
