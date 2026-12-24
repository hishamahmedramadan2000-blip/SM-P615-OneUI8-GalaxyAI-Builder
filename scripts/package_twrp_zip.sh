#!/usr/bin/env bash
set -euo pipefail

# Patch SM-P615 vendor.img & odm.img (synchronized fstab.exynos9611 including system_ext parity,
# Audio HAL 5.0->6.0 upgrade, secilc precompiled_sepolicy compile gate),
# assemble SM-P615 super.img (<= 6,585,057,280 bytes), and package TWRP/OrangeFox flashable ZIP.

if [ "$#" -lt 3 ]; then
    echo "Usage: $0 <QUANTUM_DIR> <BUILDER_DIR> <OUT_DIR> [OUTPUT_FILESYSTEM]"
    exit 1
fi

QUANTUM_DIR="$(realpath "$1")"
BUILDER_DIR="$(realpath "$2")"
OUT_DIR="$(realpath "$3")"
OUTPUT_FILESYSTEM="${4:-${OUTPUT_FILESYSTEM:-erofs}}"

ASSETS_DIR="${QUANTUM_DIR}/P615_ASSETS"
STAGE_DIR="${QUANTUM_DIR}/STAGE_P615"
CIL_STAGE="${OUT_DIR}/p615_cil_stage"
LPMAKE="${QUANTUM_DIR}/bin/lp/lpmake"
[ -f "$LPMAKE" ] && chmod +x "$LPMAKE" || true

rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR"

HAS_SEPARATE_SYSTEM_EXT="0"
if [ -f "${OUT_DIR}/system_ext.img" ] && [ "$(stat -c%s "${OUT_DIR}/system_ext.img")" -gt 0 ]; then
    HAS_SEPARATE_SYSTEM_EXT="1"
fi

for part in vendor odm; do
    if [ -f "${ASSETS_DIR}/${part}.img" ] && [ ! -f "${OUT_DIR}/${part}.img" ]; then
        cp -f "${ASSETS_DIR}/${part}.img" "${OUT_DIR}/${part}.img"
    fi
done

for part in vendor odm; do
    img="${OUT_DIR}/${part}.img"
    if [ -f "$img" ] && file -b "$img" | grep -q "Android sparse image"; then
        simg2img "$img" "${img}.raw"
        mv -f "${img}.raw" "$img"
    fi
done

if [ -f "${OUT_DIR}/odm.img" ]; then
    set +e
    e2fsck -fy -E unshare_blocks "${OUT_DIR}/odm.img"
    rc=$?
    set -e
    [ "$rc" -le 2 ] || { echo "e2fsck odm.img failed with rc=$rc"; exit "$rc"; }
    MNT_ODM="${STAGE_DIR}/mnt_odm"
    mkdir -p "$MNT_ODM"
    sudo mount -o loop,rw "${OUT_DIR}/odm.img" "$MNT_ODM"
    sudo rm -f "${MNT_ODM}/etc/selinux/precompiled_sepolicy"*
    sync
    sudo umount "$MNT_ODM"
    rmdir "$MNT_ODM"
fi

if [ -f "${OUT_DIR}/vendor.img" ]; then
    set +e
    e2fsck -fy -E unshare_blocks "${OUT_DIR}/vendor.img"
    rc=$?
    set -e
    [ "$rc" -le 2 ] || { echo "e2fsck vendor.img failed with rc=$rc"; exit "$rc"; }
    VND_CUR_SZ=$(stat -c%s "${OUT_DIR}/vendor.img")
    VND_NEW_SZ=$(( ((VND_CUR_SZ + 16 * 1024 * 1024) / 4096) * 4096 ))
    truncate -s "$VND_NEW_SZ" "${OUT_DIR}/vendor.img"
    resize2fs "${OUT_DIR}/vendor.img"

    MNT_VND="${STAGE_DIR}/mnt_vnd"
    mkdir -p "$MNT_VND"
    sudo mount -o loop,rw "${OUT_DIR}/vendor.img" "$MNT_VND"

    sudo rm -f "${MNT_VND}/etc/selinux/precompiled_sepolicy"*

    VND_FSTAB="${MNT_VND}/etc/fstab.exynos9611"
    if [ -f "$VND_FSTAB" ]; then
        sudo python3 - "$VND_FSTAB" "$OUTPUT_FILESYSTEM" "$HAS_SEPARATE_SYSTEM_EXT" <<'PYEOF'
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

new_txt = "\n".join(kept) + "\n"
with open(fstab_path, "r+", encoding="utf-8") as f:
    f.seek(0)
    f.write(new_txt)
    f.truncate()
PYEOF
        cp -f "$VND_FSTAB" "${OUT_DIR}/verified_vendor_fstab.exynos9611"
    fi

    # Upgrade stock SM-P615 Audio HIDL manifest 5.0 -> 6.0 for Android 16 compatibility_matrix.6.xml
    if [ -f "${MNT_VND}/etc/vintf/manifest.xml" ] && \
       { [ -f "${MNT_VND}/lib/hw/android.hardware.audio@6.0-impl.so" ] || [ -f "${MNT_VND}/lib64/hw/android.hardware.audio@6.0-impl.so" ]; } && \
       { [ -f "${MNT_VND}/lib/hw/android.hardware.audio.effect@6.0-impl.so" ] || [ -f "${MNT_VND}/lib64/hw/android.hardware.audio.effect@6.0-impl.so" ]; }; then
        sudo python3 - "${MNT_VND}/etc/vintf/manifest.xml" <<'PYEOF'
import re
import sys

manifest_path = sys.argv[1]
txt = open(manifest_path, "r", encoding="utf-8", errors="replace").read()
targets = ("<name>android.hardware.audio</name>", "<name>android.hardware.audio.effect</name>")

def upgrade_audio_hal(match):
    block = match.group(0)
    if any(t in block for t in targets):
        block = block.replace("<version>5.0</version>", "<version>6.0</version>")
        block = block.replace("@5.0::", "@6.0::")
    return block

new_txt = re.sub(r"<hal\b[\s\S]*?</hal>", upgrade_audio_hal, txt)
if new_txt != txt:
    with open(manifest_path, "r+", encoding="utf-8") as f:
        f.seek(0)
        f.write(new_txt)
        f.truncate()
    print("[OK] Upgraded /vendor/etc/vintf/manifest.xml audio HALs 5.0 -> 6.0")
PYEOF
    fi

    # Compile & install precompiled_sepolicy in CI (hard gate: aborts build if any SELinux CIL error exists!)
    if ! command -v secilc >/dev/null 2>&1; then
        echo "Error: secilc not found on host; cannot validate/precompile SELinux CILs!"
        exit 1
    fi
    if [ -d "$CIL_STAGE" ]; then
        CIL_INPUTS=()
        for cf in "${CIL_STAGE}"/*.cil; do
            [ -f "$cf" ] && CIL_INPUTS+=("$cf")
        done
        for vf in "${MNT_VND}/etc/selinux/plat_pub_versioned.cil" "${MNT_VND}/etc/selinux/vendor_sepolicy.cil"; do
            [ -f "$vf" ] && CIL_INPUTS+=("$vf")
        done
        echo "Compiling & verifying SELinux CIL policy (${#CIL_INPUTS[@]} files)..."
        secilc -m -M true -G -N -c 31 -o "${STAGE_DIR}/precompiled_sepolicy" -f /dev/null "${CIL_INPUTS[@]}"
        cp -f "${STAGE_DIR}/precompiled_sepolicy" "${OUT_DIR}/verified_precompiled_sepolicy"
        sudo cp -f "${STAGE_DIR}/precompiled_sepolicy" "${MNT_VND}/etc/selinux/precompiled_sepolicy"
        sudo chmod 0644 "${MNT_VND}/etc/selinux/precompiled_sepolicy"
        if command -v setfattr >/dev/null 2>&1; then
            sudo setfattr -n security.selinux -v "u:object_r:vendor_configs_file:s0" "${MNT_VND}/etc/selinux/precompiled_sepolicy"
        fi
        for sha_name in plat_sepolicy_and_mapping.sha256 system_ext_sepolicy_and_mapping.sha256 product_sepolicy_and_mapping.sha256; do
            if [ -f "${CIL_STAGE}/${sha_name}" ]; then
                dst="${MNT_VND}/etc/selinux/precompiled_sepolicy.${sha_name}"
                sudo cp -f "${CIL_STAGE}/${sha_name}" "$dst"
                sudo chmod 0644 "$dst"
                if command -v setfattr >/dev/null 2>&1; then
                    sudo setfattr -n security.selinux -v "u:object_r:vendor_configs_file:s0" "$dst"
                fi
            fi
        done
        rm -f "${STAGE_DIR}/precompiled_sepolicy"
    fi

    # Record presence of SM-P615 vendor RIL library (needs sudo because /vendor/lib64/libsec-ril.so is root-restricted!)
    if sudo find "${MNT_VND}" -maxdepth 4 -iname '*ril*.so' 2>/dev/null | grep -q .; then
        echo "PRESENT" > "${OUT_DIR}/verified_vendor_ril.txt"
        echo "[OK] Verified SM-P615 LTE RIL libraries inside vendor.img"
    fi

    sync
    sudo umount "$MNT_VND"
    rmdir "$MNT_VND"
fi

PARTITIONS=""
IMAGES=""
TOTAL_USED=0

for part in system system_ext product vendor odm; do
    img="${OUT_DIR}/${part}.img"
    [ -f "$img" ] || continue

    if file -b "$img" | grep -q "Android sparse image"; then
        simg2img "$img" "${img}.raw"
        mv -f "${img}.raw" "$img"
    fi

    size=$(stat -c%s "$img")
    [ "$size" -gt 0 ] || continue

    echo "Super partition slot: ${part} -> ${size} bytes"
    PARTITIONS+=" --partition ${part}:readonly:${size}:samsung_dynamic_partitions"
    IMAGES+=" --image ${part}=${img}"
    TOTAL_USED=$((TOTAL_USED + size))
done

SUPER_SIZE=6585057280
GROUP_SIZE=6580862976

if [ "$TOTAL_USED" -gt "$GROUP_SIZE" ]; then
    echo "Error: Combined partition size (${TOTAL_USED}) exceeds SM-P615 super group size (${GROUP_SIZE})!"
    exit 1
fi

echo "=== Building SM-P615 super.img (${TOTAL_USED} / ${GROUP_SIZE} bytes used) ==="
LPMAKE_ARGS=(
    --device "super:${SUPER_SIZE}"
    --metadata-size 65536
    --metadata-slots 2
    --group "samsung_dynamic_partitions:${GROUP_SIZE}"
    --block-size 4096
    $PARTITIONS
    $IMAGES
    --output "${STAGE_DIR}/super.img"
)

if [ -x "$LPMAKE" ] && "$LPMAKE" --help >/dev/null 2>&1; then
    "$LPMAKE" "${LPMAKE_ARGS[@]}"
elif command -v docker >/dev/null 2>&1; then
    docker run --rm \
        -v "${QUANTUM_DIR}/bin/lp:/lp:ro" \
        -v "${OUT_DIR}:${OUT_DIR}:ro" \
        -v "${STAGE_DIR}:${STAGE_DIR}" \
        ubuntu:24.04 \
        /lp/lpmake "${LPMAKE_ARGS[@]}"
else
    LP_SRC="${QUANTUM_DIR}/lp_tools_src"
    rm -rf "$LP_SRC"
    git clone --depth=1 https://github.com/LonelyFool/lpunpack_and_lpmake.git "$LP_SRC"
    find "$LP_SRC" -name utility.cpp -exec sed -i '1i #include <algorithm>' {} + || true
    (cd "$LP_SRC" && bash make.sh)
    BUILT_LPMAKE="${LP_SRC}/bin/lpmake"
    [ -x "$BUILT_LPMAKE" ] || BUILT_LPMAKE="${LP_SRC}/lpmake"
    "$BUILT_LPMAKE" "${LPMAKE_ARGS[@]}"
fi

stat -c%s "${STAGE_DIR}/super.img" > "${OUT_DIR}/verified_super_raw_size.txt"

echo "=== Fetching Verified TWRP 3.7.0 for gta4xl (SM-P615) — Enables 1-Tap Zero-PC Auto-OTA ==="
RECOVERY_RAW="${STAGE_DIR}/recovery.img"
TWRP_EXPECTED_SHA256="ad82d5b9d2bf461bc4a615f1d60f87b65788ae4587a2b53c22ad2f8dfe07ec2f"
TWRP_MIRROR_URL="https://github.com/${GITHUB_REPOSITORY:-hishamahmedramadan2000-blip/SM-P615-OneUI8-GalaxyAI-Builder}/releases/download/p615-pinned-deps/twrp_3.7.0-12-0-gta4xl.img"
TWRP_UPSTREAM_URL="https://github.com/DragonFox-Project/twrp_device_samsung_universal9611/releases/download/3.7.0-12-0/twrp_3.7.0-12-0-gta4xl.img"

for TWRP_URL in "$TWRP_MIRROR_URL" "$TWRP_UPSTREAM_URL"; do
    echo "Downloading TWRP 3.7.0 (gta4xl / SM-P615) from ${TWRP_URL}..."
    if curl -fL --retry 3 --max-time 90 "$TWRP_URL" -o "$RECOVERY_RAW"; then
        REC_SZ="$(stat -c%s "$RECOVERY_RAW")"
        REC_HDR="$(head -c 8 "$RECOVERY_RAW" | tr -cd 'A-Z!')"
        REC_SHA="$(sha256sum "$RECOVERY_RAW" | awk '{print $1}')"
        if [ "$REC_HDR" = "ANDROID!" ] && [ "$REC_SZ" -gt 30000000 ] && [ "$REC_SZ" -le 67108864 ] && [ "$REC_SHA" = "$TWRP_EXPECTED_SHA256" ]; then
            echo "[OK] Verified TWRP 3.7.0 gta4xl recovery (${REC_SZ} bytes, SHA-256 verified, OpenRecoveryScript ready)"
            break
        else
            echo "[WARN] Downloaded TWRP failed verification (hdr=${REC_HDR}, sz=${REC_SZ}, sha=${REC_SHA}); trying next source..."
            rm -f "$RECOVERY_RAW"
        fi
    else
        rm -f "$RECOVERY_RAW"
    fi
done

if [ ! -f "$RECOVERY_RAW" ]; then
    echo "Fallback: Fetching official LineageOS gta4xl recovery.img..."
    LOS_BUILDS_JSON="$(curl -fsSL --max-time 15 "https://download.lineageos.org/api/v2/devices/gta4xl/builds" || true)"
    LOS_REC_URL="$(python3 -c '
import json, sys
try:
    data = json.loads(sys.argv[1])
    for b in data:
        for f in b.get("files", []):
            if f.get("filename") == "recovery.img" and f.get("url"):
                print(f["url"])
                sys.exit(0)
except Exception:
    pass
' "$LOS_BUILDS_JSON")"
    if [ -n "$LOS_REC_URL" ]; then
        curl -fL --retry 3 "$LOS_REC_URL" -o "$RECOVERY_RAW" || rm -f "$RECOVERY_RAW"
    fi
fi

if [ -f "$RECOVERY_RAW" ] && [ "$(stat -c%s "$RECOVERY_RAW")" -gt 10000000 ]; then
    if ! tail -c 16 "$RECOVERY_RAW" | grep -q "SEANDROIDENFORCE"; then
        printf 'SEANDROIDENFORCE' >> "$RECOVERY_RAW"
    fi
    cp -f "$RECOVERY_RAW" "${OUT_DIR}/recovery.img"
fi

echo "=== Building 1-Click Odin AP Package (AP_OneUI_GalaxyAI_SM-P615_Odin.tar) ==="
ODIN_STAGE="${STAGE_DIR}/odin_ap"
mkdir -p "$ODIN_STAGE"

img2simg "${STAGE_DIR}/super.img" "${ODIN_STAGE}/super.sparse.img"
lz4 -B6 --content-size -f "${ODIN_STAGE}/super.sparse.img" "${ODIN_STAGE}/super.img.lz4"
rm -f "${ODIN_STAGE}/super.sparse.img"

lz4 -B6 --content-size -f "${OUT_DIR}/boot.img" "${ODIN_STAGE}/boot.img.lz4"
lz4 -B6 --content-size -f "${OUT_DIR}/dtbo.img" "${ODIN_STAGE}/dtbo.img.lz4"
lz4 -B6 --content-size -f "${OUT_DIR}/vbmeta_disabled.img" "${ODIN_STAGE}/vbmeta.img.lz4"

ODIN_ENTRIES=(boot.img.lz4 dtbo.img.lz4 vbmeta.img.lz4 super.img.lz4)
if [ -f "${OUT_DIR}/recovery.img" ]; then
    lz4 -B6 --content-size -f "${OUT_DIR}/recovery.img" "${ODIN_STAGE}/recovery.img.lz4"
    ODIN_ENTRIES=(boot.img.lz4 dtbo.img.lz4 vbmeta.img.lz4 recovery.img.lz4 super.img.lz4)

    # Also build standalone Odin Recovery + vbmeta kit tar for EFS backup / custom recovery users
    pushd "$ODIN_STAGE" >/dev/null
    tar -H ustar -cf "${OUT_DIR}/SM-P615-Odin-Recovery-Kit.tar" recovery.img.lz4 vbmeta.img.lz4
    popd >/dev/null
fi

ODIN_AP_TAR="${OUT_DIR}/AP_OneUI_GalaxyAI_SM-P615_Odin.tar"
pushd "$ODIN_STAGE" >/dev/null
tar -H ustar -cf "$ODIN_AP_TAR" "${ODIN_ENTRIES[@]}"
popd >/dev/null
rm -rf "$ODIN_STAGE"
echo "[OK] Created 1-Click Odin AP tar: $ODIN_AP_TAR ($(stat -c%s "$ODIN_AP_TAR") bytes)"

echo "=== Compressing super.img with universal gzip (works in LineageOS Recovery & TWRP) ==="
if command -v pigz >/dev/null 2>&1; then
    pigz -1 "${STAGE_DIR}/super.img"
else
    gzip -1 "${STAGE_DIR}/super.img"
fi
gzip -t "${STAGE_DIR}/super.img.gz"

cp -a "${BUILDER_DIR}/template/META-INF" "${STAGE_DIR}/"
sed -i 's/\r$//' "${STAGE_DIR}/META-INF/com/google/android/update-binary" \
                 "${STAGE_DIR}/META-INF/com/google/android/updater-script"
chmod +x "${STAGE_DIR}/META-INF/com/google/android/update-binary"

for img in boot.img dtbo.img vbmeta_disabled.img; do
    if [ -f "${OUT_DIR}/${img}" ]; then
        cp -f "${OUT_DIR}/${img}" "${STAGE_DIR}/${img}"
    fi
done

ZIP_OUT="${OUT_DIR}/OneUI-GalaxyAI-SM-P615-OTA.zip"
rm -f "$ZIP_OUT"
pushd "$STAGE_DIR" >/dev/null
7z a -tzip "$ZIP_OUT" META-INF super.img.gz boot.img dtbo.img vbmeta_disabled.img -mx=0
popd >/dev/null

sha256sum "$ODIN_AP_TAR" "$ZIP_OUT" "${OUT_DIR}/boot.img" "${OUT_DIR}/dtbo.img" "${OUT_DIR}/vbmeta_disabled.img" \
    > "${OUT_DIR}/SHA256SUMS.txt"

echo "[OK] Created Odin AP tar & Universal Recovery OTA zip in ${OUT_DIR}"
