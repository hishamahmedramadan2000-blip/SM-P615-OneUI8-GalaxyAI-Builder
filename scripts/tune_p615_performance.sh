#!/usr/bin/env bash
set -euo pipefail

# Optimize SM-P615 (Exynos 9611, 4GB RAM, 10.4" 240dpi LTE Tablet) daily comfort,
# strip precompiled oat/vdex to save ~1.4GB in super.img, remove phone-only daemons,
# and set verified Exynos 9611 / Linux 4.14 / Mali-G72 / Single-SIM LTE properties.

if [ "$#" -lt 2 ]; then
    echo "Usage: $0 <FIRM_DIR> [SIM_SLOTS_COUNT]"
    exit 1
fi

FIRM_DIR="$(realpath "$1")"
SIM_SLOTS_COUNT="${2:-1}"

SYS_ROOT="${FIRM_DIR}/system/system"
PROD_ROOT="${FIRM_DIR}/product"
SEXT_ROOT=""
for cand in "${FIRM_DIR}/system_ext" "${FIRM_DIR}/system/system_ext" "${SYS_ROOT}/system_ext"; do
    if [ ! -L "$cand" ] && [ -d "$cand" ]; then
        SEXT_ROOT="$cand"
        break
    fi
done

echo "=== [1/4] Stripping precompiled oat/vdex/prof (frees ~1.4GB for Galaxy AI inside 6.13GB super) ==="
for root in "$SYS_ROOT" "$PROD_ROOT" "$SEXT_ROOT"; do
    [ -d "$root" ] || continue
    find "$root" -type d -name "oat" -prune -exec rm -rf {} + 2>/dev/null || true
    find "$root" -type f \( -name "*.vdex" -o -name "*.odex" -o -name "*.art" \) -delete 2>/dev/null || true
done
rm -rf "${SYS_ROOT}/framework/arm" "${SYS_ROOT}/framework/arm64" \
       "${SYS_ROOT}/etc/boot-image.prof" "${SYS_ROOT}/etc/boot-image.bprof" 2>/dev/null || true

echo "=== [2/4] Removing phone-only / 120Hz / eSIM / KnoxGuard background bloat ==="
for junk in \
    "${SYS_ROOT}/priv-app/KnoxGuard" \
    "${SYS_ROOT}/priv-app/EuiccService" \
    "${SYS_ROOT}/priv-app/EsimKeyString" \
    "${SYS_ROOT}/priv-app/IntelligentDynamicFpsService" \
    "${SYS_ROOT}/priv-app/GameHome" \
    "${SYS_ROOT}/app/Cameralyzer" \
    "${SYS_ROOT}/app/FactoryCameraFB" \
    "${SYS_ROOT}/app/WlanTest" \
    "${PROD_ROOT}/app/Chrome" \
    "${PROD_ROOT}/app/Maps" \
    "${PROD_ROOT}/app/Gmail2" \
    "${PROD_ROOT}/app/DuoStub"; do
    rm -rf "$junk" 2>/dev/null || true
done

echo "=== [3/4] Writing verified SM-P615 Tablet, LTE RIL, Mali GPU, Linux 4.14 & 4GB RAM props ==="
python3 - "${SYS_ROOT}/build.prop" "${PROD_ROOT}/etc/build.prop" "$SIM_SLOTS_COUNT" <<'PYEOF'
import pathlib
import re
import sys

sys_prop_path = pathlib.Path(sys.argv[1])
prod_prop_path = pathlib.Path(sys.argv[2])
sim_slots = sys.argv[3]

def upsert_props(path: pathlib.Path, updates: dict[str, str]) -> None:
    if not path.is_file():
        return
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    seen = set()
    out = []
    for line in lines:
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            out.append(line)
            continue
        k = s.split("=", 1)[0].strip()
        if k in updates:
            if k not in seen:
                out.append(f"{k}={updates[k]}")
                seen.add(k)
        else:
            out.append(line)
    out.append("")
    out.append("# === SM-P615 (gta4xl) One UI 8 + Galaxy AI Verified Props ===")
    for k, v in updates.items():
        if k not in seen:
            out.append(f"{k}={v}")
    path.write_text("\n".join(out) + "\n", encoding="utf-8")

sys_updates = {
    # Tablet geometry & S-Pen comfort (matches live SM-P615 P615XXSAFYD1)
    "ro.build.characteristics": "tablet",
    "ro.sf.lcd_density": "240",
    # Single-SIM LTE RIL (matches live SM-P615 EGY)
    "ro.radio.noril": "no",
    "ro.telephony.sim_slots.count": sim_slots,
    "ro.telephony.default_network": "9",
    "persist.radio.multisim.config": "ss",
    # KnoxPatch ICCC & WFD HDCP fix
    "ro.config.iccc_version": "",
    "wlan.wfd.hdcp": "disable",
    # Exynos 9611 Mali-G72 MP3 & SurfaceFlinger stability on One UI 8
    "ro.hardware.egl": "mali",
    "debug.sf.disable_client_composition_cache": "1",
    "debug.sf.enable_hwc_vds": "0",
    "ro.surface_flinger.force_hwc_copy_for_virtual_displays": "false",
    "debug.sf.latch_unsignaled": "1",
    # Linux 4.14 kernel eBPF & Bluetooth A2DP compatibility
    "persist.net.ebpf.disabled": "1",
    "ro.kernel.ebpf.supported": "false",
    "bpf.progs_loaded": "1",
    "persist.bluetooth.a2dp_offload.disabled": "true",
    # 4GB RAM multitasking tuning for Samsung Notes + PDF + Cloud Galaxy AI
    "dalvik.vm.heapstartsize": "8m",
    "dalvik.vm.heapgrowthlimit": "256m",
    "dalvik.vm.heapsize": "512m",
    "dalvik.vm.heaptargetutilization": "0.75",
    "dalvik.vm.heapminfree": "2m",
    "dalvik.vm.heapmaxfree": "8m",
    "persist.sys.fw.bg_apps_limit": "24",
    "ro.lmk.psi_partial_stall_ms": "70",
    "ro.lmk.swap_free_low_percentage": "10",
}

prod_updates = {
    "ro.product.cpu.pagesize.max": "4096",
    "ro.product.page_size": "4096",
    "ro.build.characteristics": "tablet",
}

upsert_props(sys_prop_path, sys_updates)
upsert_props(prod_prop_path, prod_updates)
print(f"[OK] Updated {sys_prop_path} and {prod_prop_path}")
PYEOF

echo "=== [4/4] Ensuring S-Pen USP feature permission XML exists ==="
PERM_DIR="${SYS_ROOT}/etc/permissions"
mkdir -p "$PERM_DIR"
if ! ls "${PERM_DIR}"/com.sec.feature.spen_usp*.xml >/dev/null 2>&1; then
    cat <<'XMLEOF' > "${PERM_DIR}/com.sec.feature.spen_usp_level4.xml"
<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <feature name="com.sec.feature.spen_usp" level="4"/>
</permissions>
XMLEOF
    echo "Created com.sec.feature.spen_usp_level4.xml"
fi

echo "[OK] SM-P615 4GB-RAM & Tablet LTE tuning applied."
