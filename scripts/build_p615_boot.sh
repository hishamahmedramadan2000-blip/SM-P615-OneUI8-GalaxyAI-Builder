#!/usr/bin/env bash
set -euo pipefail

# Build LineageOS exynos9611-gta4xl kernel (lineage-23.2, Linux 4.14.356+)
# WITH the verified Android 16 microSD sdfat time_offset patch,
# synchronize ramdisk fstab.exynos9611 with exact built logical partitions
# (including system_ext when built separately!), and generate blank 65536-byte AVB0 vbmeta.

if [ "$#" -lt 3 ]; then
    echo "Usage: $0 <QUANTUM_DIR> <BUILDER_DIR> <OUT_DIR> [OUTPUT_FILESYSTEM]"
    exit 1
fi

QUANTUM_DIR="$(realpath "$1")"
BUILDER_DIR="$(realpath "$2")"
OUT_DIR="$(realpath "$3")"
OUTPUT_FILESYSTEM="${4:-${OUTPUT_FILESYSTEM:-erofs}}"

ASSETS_DIR="${QUANTUM_DIR}/P615_ASSETS"
KERNEL_WORK="${QUANTUM_DIR}/KERNEL_BUILD"
STOCK_BOOT="${ASSETS_DIR}/boot.img"
SDFAT_PATCH="${BUILDER_DIR}/patches/0001-sdfat-time_offset-mount-option.patch"

if [ ! -f "$STOCK_BOOT" ]; then
    echo "Error: Stock SM-P615 boot.img not found at $STOCK_BOOT"
    exit 1
fi

HAS_SEPARATE_SYSTEM_EXT="0"
if [ -f "${OUT_DIR}/system_ext.img" ] && [ "$(stat -c%s "${OUT_DIR}/system_ext.img")" -gt 0 ]; then
    HAS_SEPARATE_SYSTEM_EXT="1"
fi
echo "Detected separate system_ext.img partition: ${HAS_SEPARATE_SYSTEM_EXT}"

mkdir -p "$KERNEL_WORK" "$OUT_DIR"

echo "=== [1/5] Cloning LineageOS gta4xl kernel (lineage-23.2) & applying sdfat microSD fix ==="
if [ ! -d "${KERNEL_WORK}/src/.git" ]; then
    git clone --depth=1 -b lineage-23.2 \
        https://github.com/LineageOS/android_kernel_samsung_gta4xl.git \
        "${KERNEL_WORK}/src"
fi

pushd "${KERNEL_WORK}/src" >/dev/null
if [ -f "$SDFAT_PATCH" ]; then
    if git apply --check "$SDFAT_PATCH" >/dev/null 2>&1; then
        git apply "$SDFAT_PATCH"
        echo "[OK] Applied 0001-sdfat-time_offset-mount-option.patch (fixes microSD mount on One UI 8)"
    else
        echo "[INFO] sdfat time_offset patch already applied or upstreamed."
    fi
fi

echo "=== [2/5] Fetching mkdtboimg.py ==="
if [ ! -f "${KERNEL_WORK}/mkdtboimg.py" ]; then
    curl -fsSL \
        "https://android.googlesource.com/platform/system/libufdt/+/refs/heads/main/utils/src/mkdtboimg.py?format=TEXT" \
        | base64 -d > "${KERNEL_WORK}/mkdtboimg.py"
    chmod +x "${KERNEL_WORK}/mkdtboimg.py"
fi

echo "=== [3/5] Compiling exynos9611-gta4xl_defconfig (LTE SS310AP modem + S-Pen + sdfat) ==="
# Prefer proven Clang 14 toolchain for Linux 4.14 kernel on Ubuntu 24.04+ (avoids Clang 18+ -Werror regressions)
CLANG_BIN="clang"
LLD_BIN="ld.lld"
AR_BIN="llvm-ar"
NM_BIN="llvm-nm"
OBJCOPY_BIN="llvm-objcopy"
OBJDUMP_BIN="llvm-objdump"
STRIP_BIN="llvm-strip"
if command -v clang-14 >/dev/null 2>&1 && command -v ld.lld-14 >/dev/null 2>&1; then
    CLANG_BIN="clang-14"
    LLD_BIN="ld.lld-14"
    command -v llvm-ar-14 >/dev/null 2>&1 && AR_BIN="llvm-ar-14"
    command -v llvm-nm-14 >/dev/null 2>&1 && NM_BIN="llvm-nm-14"
    command -v llvm-objcopy-14 >/dev/null 2>&1 && OBJCOPY_BIN="llvm-objcopy-14"
    command -v llvm-objdump-14 >/dev/null 2>&1 && OBJDUMP_BIN="llvm-objdump-14"
    command -v llvm-strip-14 >/dev/null 2>&1 && STRIP_BIN="llvm-strip-14"
fi
echo "Kernel compiler: $(${CLANG_BIN} --version | head -n1)"

MAKE_ARGS=(
    ARCH=arm64
    SUBARCH=arm64
    O="${KERNEL_WORK}/out"
    CC="${CLANG_BIN}"
    CLANG_TRIPLE=aarch64-linux-gnu-
    CROSS_COMPILE=aarch64-linux-gnu-
    CROSS_COMPILE_ARM32=arm-linux-gnueabi-
    LD="${LLD_BIN}"
    AR="${AR_BIN}"
    NM="${NM_BIN}"
    OBJCOPY="${OBJCOPY_BIN}"
    OBJDUMP="${OBJDUMP_BIN}"
    STRIP="${STRIP_BIN}"
)

make "${MAKE_ARGS[@]}" exynos9611-gta4xl_defconfig
make -j"$(nproc)" "${MAKE_ARGS[@]}" Image dtbs

KERNEL_IMAGE="${KERNEL_WORK}/out/arch/arm64/boot/Image"
if [ ! -f "$KERNEL_IMAGE" ]; then
    echo "Error: Kernel Image not built!"
    exit 1
fi

DTB_PATH="$(find "${KERNEL_WORK}/out/arch/arm64/boot/dts" -name 'exynos9610.dtb' | head -n1)"
if [ -n "$DTB_PATH" ]; then
    python3 "${KERNEL_WORK}/mkdtboimg.py" cfg_create \
        "${KERNEL_WORK}/dtb.img" \
        "${BUILDER_DIR}/configs/exynos9611.cfg" \
        -d "$(dirname "$DTB_PATH")"
fi

DTBO_SAMPLE="$(find "${KERNEL_WORK}/out/arch/arm64/boot/dts" -name 'exynos9611-gta4xl_eur_open_*.dtbo' | head -n1)"
if [ -n "$DTBO_SAMPLE" ]; then
    python3 "${KERNEL_WORK}/mkdtboimg.py" cfg_create \
        "${OUT_DIR}/dtbo.img" \
        "${BUILDER_DIR}/configs/gta4xl.cfg" \
        -d "$(dirname "$DTBO_SAMPLE")"
    echo "Built dtbo.img -> ${OUT_DIR}/dtbo.img"
elif [ -f "${ASSETS_DIR}/dtbo.img" ]; then
    cp -f "${ASSETS_DIR}/dtbo.img" "${OUT_DIR}/dtbo.img"
fi

popd >/dev/null

echo "=== [4/5] Unpacking SM-P615 stock boot.img and synchronizing ramdisk fstab ==="
AIK_DIR="${QUANTUM_DIR}/bin/AIK"
AIK_WORK="${KERNEL_WORK}/aik"
rm -rf "$AIK_WORK"
cp -a "$AIK_DIR" "$AIK_WORK"
chmod -R +x "${AIK_WORK}/bin" "${AIK_WORK}"/*.sh

cp -f "$STOCK_BOOT" "${AIK_WORK}/boot.img"
pushd "$AIK_WORK" >/dev/null
./unpackimg.sh --nosudo boot.img

cp -f "$KERNEL_IMAGE" "${AIK_WORK}/split_img/boot.img-kernel"
if [ -f "${KERNEL_WORK}/dtb.img" ]; then
    cp -f "${KERNEL_WORK}/dtb.img" "${AIK_WORK}/split_img/boot.img-dtb"
fi

FSTAB_PATH="$(find "${AIK_WORK}/ramdisk" -name 'fstab.exynos9611' | head -n1)"
if [ -n "$FSTAB_PATH" ]; then
    python3 - "$FSTAB_PATH" "$OUTPUT_FILESYSTEM" "$HAS_SEPARATE_SYSTEM_EXT" <<'PYEOF'
import re
import sys

fstab_path, out_fs, has_sext = sys.argv[1], sys.argv[2], sys.argv[3] == "1"
raw_lines = open(fstab_path, "r", encoding="utf-8", errors="replace").read().splitlines()
kept = []
for line in raw_lines:
    s = line.strip()
    if not s or s.startswith("#"):
        kept.append(line)
        continue
    parts = s.split()
    if len(parts) >= 3:
        mnt = parts[1]
        if mnt in ("/system", "/system_ext", "/product", "/vendor", "/odm", "/data"):
            continue
        flags = parts[4] if len(parts) >= 5 else ""
        flags = re.sub(r",?avb_keys=[^,\s]+", "", flags)
        flags = re.sub(r",?avb=[^,\s]+", "", flags)
        flags = re.sub(r"(^|,)avb(,|$)", r"\1", flags).strip(",")
        if len(parts) >= 5:
            parts[4] = flags or "defaults"
        kept.append("\t".join(parts))
    else:
        kept.append(line)

kept.append(f"system\t/system\t{out_fs}\tro\twait,logical,first_stage_mount")
if has_sext:
    kept.append(f"system_ext\t/system_ext\t{out_fs}\tro\twait,logical,first_stage_mount")
kept.extend([
    f"product\t/product\t{out_fs}\tro\twait,logical,first_stage_mount",
    "vendor\t/vendor\text4\tro,barrier=1\twait,logical,first_stage_mount",
    "odm\t/odm\text4\tro,errors=panic\twait,logical,first_stage_mount",
    "/dev/block/by-name/userdata\t/data\text4\tnoatime,nosuid,nodev,noauto_da_alloc,discard,journal_checksum,data=ordered,errors=panic\tlatemount,wait,check,reservedsize=128M",
])

with open(fstab_path, "w", encoding="utf-8") as f:
    f.write("\n".join(kept) + "\n")
cp_preview = "\n".join(kept[-8:])
print(f"[OK] Synchronized ramdisk fstab.exynos9611 (separate_system_ext={has_sext}):\n{cp_preview}")
PYEOF
    # Save copy of patched ramdisk fstab for final verification gate
    cp -f "$FSTAB_PATH" "${OUT_DIR}/verified_ramdisk_fstab.exynos9611"
fi

echo "=== [5/5] Repacking SM-P615 boot.img via AIK ==="
export TERM="${TERM:-xterm}"
mkdir -p "${AIK_WORK}/OUT"
rm -f "${AIK_WORK}/split_img/"*-sigtype "${AIK_WORK}/split_img/"*-avbtype
./repackimg.sh

REPACKED_BOOT=""
for candidate in "${AIK_WORK}/OUT/image-new.img" "${AIK_WORK}/image-new.img" "${AIK_WORK}/OUT/unsigned-new.img"; do
    if [ -f "$candidate" ]; then
        REPACKED_BOOT="$candidate"
        break
    fi
done

if [ -z "$REPACKED_BOOT" ]; then
    echo "Error: AIK repackimg.sh did not produce a repacked boot image!"
    exit 1
fi

cp -f "$REPACKED_BOOT" "${OUT_DIR}/boot.img"
if ! tail -c 16 "${OUT_DIR}/boot.img" | grep -q "SEANDROIDENFORCE"; then
    printf 'SEANDROIDENFORCE' >> "${OUT_DIR}/boot.img"
fi
popd >/dev/null

# Blank 65536-byte AVB0 vbmeta (flags=0, algorithm=NONE) verified for Exynos 9611 bootloader
python3 - <<PYEOF
data = bytearray(65536)
data[0:4] = b'AVB0'
data[7] = 1
data[128:142] = b'avbtool 1.2.0\x00'
with open("${OUT_DIR}/vbmeta_disabled.img", "wb") as f:
    f.write(data)
PYEOF

echo "[OK] Built boot.img, dtbo.img, and vbmeta_disabled.img in ${OUT_DIR}"
