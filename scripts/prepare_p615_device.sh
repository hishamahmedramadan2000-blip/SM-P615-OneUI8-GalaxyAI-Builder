#!/usr/bin/env bash
set -euo pipefail

# Prepare SM-P615 (gta4xl, EGY/DBT) device profile, stock vendor/odm/boot/modem assets,
# and protect S-Pen / Samsung Notes / DeX / Galaxy AI apps from debloat.

if [ "$#" -lt 3 ]; then
    echo "Usage: $0 <QUANTUM_DIR> <BUILDER_DIR> <STOCK_CSC> [SIM_SLOTS_COUNT] [KEEP_SPEN_AIRCOMMAND]"
    exit 1
fi

QUANTUM_DIR="$(realpath "$1")"
BUILDER_DIR="$(realpath "$2")"
STOCK_CSC="$3"
SIM_SLOTS_COUNT="${4:-1}"
KEEP_SPEN_AIRCOMMAND="${5:-True}"

STOCK_FW_DIR="${QUANTUM_DIR}/FW/SM-P615_STOCK"
DEVICE_DIR="${QUANTUM_DIR}/QuantumROM/Devices/SM-P615"
ASSETS_DIR="${QUANTUM_DIR}/P615_ASSETS"

mkdir -p "$STOCK_FW_DIR" "$DEVICE_DIR/Stock/product/overlay" \
         "$DEVICE_DIR/Stock/system/system" "$ASSETS_DIR"

pushd "$QUANTUM_DIR" >/dev/null
source "${QUANTUM_DIR}/scripts/QuantumRom.sh"

echo "=== [1/5] Resolving SM-P615 stock firmware (preferred CSC: ${STOCK_CSC}) ==="
RESOLVED_CSC=""
for candidate_csc in "$STOCK_CSC" EGY XSG DBT XEF BTU INS; do
    [ -n "$candidate_csc" ] || continue
    if "$samloader" check-update --model "SM-P615" --region "$candidate_csc" >/dev/null 2>&1; then
        RESOLVED_CSC="$candidate_csc"
        break
    fi
    echo "CSC '${candidate_csc}' unavailable on FUS, trying next fallback..."
done

if [ -z "$RESOLVED_CSC" ]; then
    echo "Error: Could not find valid SM-P615 firmware on Samsung FUS."
    exit 1
fi

echo "Downloading official SM-P615 stock firmware (CSC: ${RESOLVED_CSC})..."
DOWNLOAD_FIRMWARE "SM-P615" "$RESOLVED_CSC" "$STOCK_FW_DIR"

echo "=== [2/5] Extracting stock archives and preserving boot/dtbo/modem/vbmeta ==="
for zf in "$STOCK_FW_DIR"/*.zip; do
    [ -e "$zf" ] || continue
    7z x -y -bd -o"$STOCK_FW_DIR" "$zf"
    rm -f "$zf"
done

for md5f in "$STOCK_FW_DIR"/*.md5; do
    [ -e "$md5f" ] || continue
    mv -- "$md5f" "${md5f%.md5}"
done

for tf in "$STOCK_FW_DIR"/AP_*.tar "$STOCK_FW_DIR"/CP_*.tar; do
    [ -e "$tf" ] || continue
    tar -xf "$tf" -C "$STOCK_FW_DIR"
done
rm -f "$STOCK_FW_DIR"/AP_*.tar "$STOCK_FW_DIR"/BL_*.tar "$STOCK_FW_DIR"/CP_*.tar \
      "$STOCK_FW_DIR"/CSC_*.tar "$STOCK_FW_DIR"/HOME_CSC_*.tar "$STOCK_FW_DIR"/USERDATA_*.tar

for lzimg in boot.img.lz4 dtbo.img.lz4 vbmeta.img.lz4 modem.bin.lz4; do
    if [ -f "${STOCK_FW_DIR}/${lzimg}" ]; then
        lz4 -d -f "${STOCK_FW_DIR}/${lzimg}" "${ASSETS_DIR}/${lzimg%.lz4}"
    fi
done

for rawimg in boot.img dtbo.img vbmeta.img modem.bin; do
    if [ -f "${STOCK_FW_DIR}/${rawimg}" ] && [ ! -f "${ASSETS_DIR}/${rawimg}" ]; then
        cp -f "${STOCK_FW_DIR}/${rawimg}" "${ASSETS_DIR}/${rawimg}"
    fi
done

if [ -f "${STOCK_FW_DIR}/super.img.lz4" ]; then
    lz4 -d -f "${STOCK_FW_DIR}/super.img.lz4" "${STOCK_FW_DIR}/super.img"
    rm -f "${STOCK_FW_DIR}/super.img.lz4"
fi

echo "=== [3/5] Unpacking SM-P615 super.img ==="
EXTRACT_SUPER_IMG "$STOCK_FW_DIR"
PREPARE_PARTITIONS "$STOCK_FW_DIR" || true

for part in vendor odm; do
    if [ -f "${STOCK_FW_DIR}/${part}.img" ]; then
        if [ "$(DETECT_FILESYSTEM "${STOCK_FW_DIR}/${part}.img")" = "sparse" ]; then
            simg2img "${STOCK_FW_DIR}/${part}.img" "${ASSETS_DIR}/${part}.img"
        else
            cp -f "${STOCK_FW_DIR}/${part}.img" "${ASSETS_DIR}/${part}.img"
        fi
        echo "Preserved SM-P615 ${part}.img -> ${ASSETS_DIR}/${part}.img"
    fi
done

find "$STOCK_FW_DIR" -maxdepth 1 -type f \
    ! -name 'system.img' \
    ! -name 'product.img' \
    ! -name 'system_ext.img' \
    -delete

sudo bash -c 'source "'"${QUANTUM_DIR}"'/scripts/QuantumRom.sh"; EXTRACT_FIRMWARE_IMG "'"${STOCK_FW_DIR}"'" "all"'
sudo chown -R "$(id -u):$(id -g)" "$STOCK_FW_DIR"
chmod -R u+rwX "$STOCK_FW_DIR"

echo "=== [4/5] Building QuantumROM/Devices/SM-P615 profile ==="
cp -f "${BUILDER_DIR}/configs/p615_config" "${DEVICE_DIR}/config"

# Prefer authentic live-captured SM-P615 floating_feature.xml, fallback to extracted stock
if [ -f "${BUILDER_DIR}/configs/p615_stock_floating_feature.xml" ]; then
    cp -f "${BUILDER_DIR}/configs/p615_stock_floating_feature.xml" "${DEVICE_DIR}/floating_feature.xml"
elif [ -f "${STOCK_FW_DIR}/system/system/etc/floating_feature.xml" ]; then
    cp -f "${STOCK_FW_DIR}/system/system/etc/floating_feature.xml" "${DEVICE_DIR}/floating_feature.xml"
elif [ -f "${STOCK_FW_DIR}/vendor/etc/floating_feature.xml" ]; then
    cp -f "${STOCK_FW_DIR}/vendor/etc/floating_feature.xml" "${DEVICE_DIR}/floating_feature.xml"
else
    echo "Error: SM-P615 floating_feature.xml not found!"
    exit 1
fi

# Preserve stock VNDK v33 APEX for Exynos 9611 Android 13 vendor HALs
STOCK_VNDK_APEX="$(find "$STOCK_FW_DIR" -name 'com.android.vndk.v33.apex' | head -n1 || true)"
if [ -n "$STOCK_VNDK_APEX" ] && [ -f "$STOCK_VNDK_APEX" ]; then
    cp -f "$STOCK_VNDK_APEX" "${ASSETS_DIR}/com.android.vndk.v33.apex"
    echo "Extracted stock com.android.vndk.v33.apex ($(stat -c%s "${ASSETS_DIR}/com.android.vndk.v33.apex") bytes)"
else
    echo "Fetching verified Exynos 9611 com.android.vndk.v33.apex release asset..."
    VNDK_URL="https://github.com/Rishabh980-cr/SM-P615-OneUI8-Builder/releases/download/vndk-v33/com.android.vndk.v33.apex"
    VNDK_SHA256="4a5fcea314af053296c8c18905efc985e482898eee4703a69a1e2df9a498a97e"
    curl -fL --retry 3 "$VNDK_URL" -o "${ASSETS_DIR}/com.android.vndk.v33.apex"
    echo "${VNDK_SHA256}  ${ASSETS_DIR}/com.android.vndk.v33.apex" | sha256sum -c -
fi

# Copy SM-P615 camera data, overlays, sensorhub, audio libs, and charging media
if [ -d "${STOCK_FW_DIR}/system/system/cameradata" ]; then
    cp -a "${STOCK_FW_DIR}/system/system/cameradata" "${DEVICE_DIR}/Stock/system/system/"
fi

if [ -d "${STOCK_FW_DIR}/product/overlay" ]; then
    for ov in "${STOCK_FW_DIR}/product/overlay"/*; do
        [ -e "$ov" ] || continue
        cp -a "$ov" "${DEVICE_DIR}/Stock/product/overlay/"
    done
fi

for sub in etc/sensorhub media lib lib64; do
    mkdir -p "${DEVICE_DIR}/Stock/system/system/${sub}"
done

if [ -d "${STOCK_FW_DIR}/system/system/etc/sensorhub" ]; then
    cp -a "${STOCK_FW_DIR}/system/system/etc/sensorhub/." "${DEVICE_DIR}/Stock/system/system/etc/sensorhub/"
fi

for sb_lib in "${STOCK_FW_DIR}/system/system/lib/"*SoundBooster*.so "${STOCK_FW_DIR}/system/system/lib/"*aud*.so; do
    [ -f "$sb_lib" ] && cp -a "$sb_lib" "${DEVICE_DIR}/Stock/system/system/lib/" || true
done
for sb_lib64 in "${STOCK_FW_DIR}/system/system/lib64/"*SoundBooster*.so; do
    [ -f "$sb_lib64" ] && cp -a "$sb_lib64" "${DEVICE_DIR}/Stock/system/system/lib64/" || true
done

rm -rf "$STOCK_FW_DIR"

echo "=== [5/5] Protecting S-Pen, Samsung Notes, Galaxy AI, and Single-SIM RIL in QuantumROM ==="
if [ -f "${QUANTUM_DIR}/scripts/QuantumRom.sh" ]; then
    sed -i "s|BUILD_PROP \"\$EXTRACTED_FIRM_DIR\" \"system\" \"ro.telephony.sim_slots.count\" \"2\"|BUILD_PROP \"\$EXTRACTED_FIRM_DIR\" \"system\" \"ro.telephony.sim_slots.count\" \"${SIM_SLOTS_COUNT}\"|g" \
        "${QUANTUM_DIR}/scripts/QuantumRom.sh" || true
fi

if [ -f "${QUANTUM_DIR}/scripts/debloat.sh" ]; then
    # Never allow debloat.sh to strip S-Pen, Samsung Notes, Galaxy AI, Vision, or Samsung Account services
    for keep_pkg in \
        AirCommand AirGlance AirReadingGlass LiveDrawing SmartCapture \
        SamsungNotes Notes40 Handwriting SamsungMessages \
        IntelligenceService AiCore AICore SmartCore PersonalDataCore \
        SamsungCoreServices Moneta LiveTranscribe SmartEye SketchBook UnifiedWFC \
        SmartSuggestions SamsungSmartSuggestions WritingToolkit DrawingAssist \
        Interpreter BixbyInterpreter VisionIntelligence3.7 BixbyVisionFramework3.5 \
        SumeNNService vexfwk_service AuthFramework SPPPushClient \
        SamsungTTS AndroidSystemIntelligence HoneyBoard BixbyVision OCR; do
        if [ "$KEEP_SPEN_AIRCOMMAND" = "True" ] || [[ "$keep_pkg" != Air* && "$keep_pkg" != LiveDrawing ]]; then
            sed -i "s/\"${keep_pkg}\"//g" "${QUANTUM_DIR}/scripts/debloat.sh" || true
        fi
    done
fi

popd >/dev/null
echo "[OK] SM-P615 device profile & stock assets ready."
