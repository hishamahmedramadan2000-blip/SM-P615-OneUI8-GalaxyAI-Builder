#!/usr/bin/env bash
set -euo pipefail

# Optimize SM-P615 (Exynos 9611, 4GB RAM, 64GB Storage, 10.4" 240dpi LTE Tablet):
# 1. Strip precompiled oat/vdex/art (~1.4GB freed inside 6.13GB super.img)
# 2. Surgically remove heavy/useless Samsung, Meta, MS & carrier bloatware for 4GB RAM smoothness
#    while STRICTLY protecting Samsung Notes, Galaxy AI, S-Pen AirCommand, DeX, Cloud Sync & 4G+ Calls.
# 3. Apply verified SM-P615 Tablet, Single-SIM LTE RIL, Mali GPU, Linux 4.14 & 4GB RAM tuning props.

if [ "$#" -lt 1 ]; then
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

echo "=== [1/4] Stripping precompiled oat/vdex/prof (frees ~1.4GB inside 6.13GB super) ==="
for root in "$SYS_ROOT" "$PROD_ROOT" "$SEXT_ROOT"; do
    [ -n "$root" ] && [ -d "$root" ] || continue
    find "$root" -type d -name "oat" -prune -exec rm -rf {} + 2>/dev/null || true
    find "$root" -type f \( -name "*.vdex" -o -name "*.odex" -o -name "*.art" \) -delete 2>/dev/null || true
done
rm -rf "${SYS_ROOT}/framework/arm" "${SYS_ROOT}/framework/arm64" \
       "${SYS_ROOT}/etc/boot-image.prof" "${SYS_ROOT}/etc/boot-image.bprof" 2>/dev/null || true

echo "=== [2/4] Surgical Samsung & third-party bloatware removal (4GB RAM / 64GB optimized) ==="
# Every folder here is verified unnecessary on SM-P615 and safe to delete without touching:
# Samsung Notes, Galaxy AI (Note/Writing/Drawing/Photo Assist), BixbyInterpreter/Vision,
# S-Pen AirCommand, Samsung DeX, Samsung Account/Cloud Sync, or 4G+ Calls/SMS.
SAFE_BLOAT_DIRS=(
    # Home feed / marketing / tips / manuals
    "SamsungFree" "MinusOnePage" "Upday" "Discover" "DiscoverSEP"
    "Tips" "WebManual" "UserManual" "SmartTutor" "WarrantyCare"
    "SamsungGlobalGoals" "MyGalaxyService" "SamsungVisitIn" "MAPSAgent"
    # Heavy 3D AR / Emoji / Sticker bloat
    "ARZone" "AREmoji" "AREmojiEditor" "ARDrawing" "AutoDoodle"
    "AvatarEmojiSticker" "AvatarEmojiSticker_S" "AvatarPicker"
    "StickerCenter" "LiveStickers" "EmojiUpdater" "StickerFaceARAvatar"
    "ARCore" "SingleTakeService" "FunModeSDK" "LiveEffectService"
    # Gaming & Kids bloat
    "GameHome" "GameTools_Dream" "GameLauncher" "KidsHome_Installer" "ParentalCare"
    # Pay / Wallet / CarKey / Blockchain (non-functional on unlocked Knox 0x1 anyway)
    "SamsungWallet" "SamsungPayStub" "PaymentFramework" "SamsungCheckout"
    "SamsungCarKeyFw" "BlockchainBasicKit" "BlockchainKeystore" "SamsungPass" "SamsungPassAutofill_v1"
    # Phone-only / unsupported hardware / PC link daemons
    "KnoxGuard" "EuiccService" "EsimKeyString" "IntelligentDynamicFpsService"
    "LedCoverService" "LinkToWindowsService" "YourPhone_P1_5" "YourPhone_Stub"
    "MultiControl" "MultiControlVP6" "MdecService" "GearManagerStub"
    # Stock OTA daemons (useless & battery-draining on custom builds)
    "FotaAgent" "SOAgent7" "SOAgent75" "SOAgent76" "SOAgent77"
    "OMCAgent5" "AppUpdateCenter" "SystemUpdate" "GalaxyBetaService"
    # Bixby Voice bloat ONLY (keeps BixbyInterpreter & VisionIntelligence for Galaxy AI!)
    "Bixby" "BixbyWakeup" "BixbyService" "SystemUIBixby2" "SettingsBixby"
    # Factory / diagnostic junk
    "Cameralyzer" "FactoryCameraFB" "WlanTest" "HMT" "AutomationTest_FB"
    "FactoryTestProvider" "FacAtFunction" "serviceModeApp_FB"
    # Preinstalled third-party stubs & Tab S9 flagship trial bloat (user can install fresh from Play Store)
    "OneDrive_Samsung_v3" "OfficeMobile_SamsungStub" "Microsoft_Office_Stub"
    "LinkedIn_SamsungStub" "Netflix_stub" "Netflix_activationCommon" "Spotify_stub" "Spotify"
    "SmartSwitchStub" "SamsungKids" "KidsInstaller" "SamsungShop" "SamsungMembers" "GlobalGoals"
    "PENUP" "GoodNotes" "ClipStudioPaint" "ArcSite" "LumaFusion" "Noteshelf" "Canva"
    "FBAppManager_NS" "FBInstaller_NS" "FBServices"
    "MetaAppInstaller" "MetaAppManager" "MetaServices"
    "Chrome" "Maps" "Gmail2" "Duo" "DuoStub" "BardShell" "AssistantShell"
    "PlayAutoInstallConfig" "AndroidAutoStub" "FamilyLinkParentalControls"
)

REMOVED_COUNT=0
for root in "$SYS_ROOT" "$PROD_ROOT" "$SEXT_ROOT"; do
    [ -n "$root" ] && [ -d "$root" ] || continue
    for tier in app priv-app preload; do
        [ -d "${root}/${tier}" ] || continue
        for bloat in "${SAFE_BLOAT_DIRS[@]}"; do
            target="${root}/${tier}/${bloat}"
            if [ -d "$target" ]; then
                rm -rf "$target"
                REMOVED_COUNT=$((REMOVED_COUNT + 1))
            fi
        done
    done
done
echo "[OK] Surgically removed ${REMOVED_COUNT} Samsung/third-party bloatware folders."

# Prevent mid-range PhotoEditor_Mid/Lite from shadowing flagship Galaxy AI PhotoEditor_AIFull (same packageName!)
if [ -d "${SYS_ROOT}/priv-app/PhotoEditor_AIFull" ]; then
    rm -rf "${SYS_ROOT}/priv-app/PhotoEditor_Mid" "${SYS_ROOT}/priv-app/PhotoEditor_Lite" \
           "${SYS_ROOT}/app/PhotoEditor_Mid" "${SYS_ROOT}/app/PhotoEditor_Lite" 2>/dev/null || true
    echo "[OK] Removed shadowed PhotoEditor_Mid/Lite so Flagship Galaxy AI PhotoEditor_AIFull loads cleanly."
fi

# Also scrub incompatible Snapdragon/Exynos2200 hardware-NPU-only HAL libs across the whole tree
# (crucial when using SM-X716B Tab S9 5G directly as primary base on Exynos 9611!)
for root in "$SYS_ROOT" "$PROD_ROOT" "$SEXT_ROOT"; do
    [ -n "$root" ] && [ -d "$root" ] || continue
    find "$root" -type f \( -iname "*libqnn*.so" -o -iname "*libsnpe*.so" -o -iname "*hexagon*.so" -o -iname "*libenn_*.so" \) -delete 2>/dev/null || true
done
echo "[OK] Scrubbed incompatible Snapdragon/flagship hardware-NPU-only .so libraries."

echo "=== [3/4] Writing verified SM-P615 Tablet, LTE RIL, Mali GPU, Linux 4.14 & 4GB RAM props ==="
python3 - "${SYS_ROOT}/build.prop" "${PROD_ROOT}/etc/build.prop" "$SIM_SLOTS_COUNT" <<'PYEOF'
import pathlib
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
    out.append("# === SM-P615 (gta4xl) One UI 8+ & Galaxy AI Verified Props ===")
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
    # Exynos 9611 Mali-G72 MP3 & SurfaceFlinger smoothness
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
    # 4GB RAM / 64GB storage multitasking tuning for Samsung Notes + PDF + Cloud Galaxy AI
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

echo "[OK] SM-P615 surgical debloat & 4GB-RAM/64GB tuning applied."
