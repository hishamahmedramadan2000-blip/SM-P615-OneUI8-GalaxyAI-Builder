#!/usr/bin/env bash
set -euo pipefail

# Mode 1 (--compile): Compile Settings-integrated Software Update APK (package: com.wssyncmldm)
#                     BEFORE slimhub_actions removes Android SDK.
# Mode 2 (--install): Replace deleted stock FotaAgent with our Settings-integrated OTA app,
#                     install privapp-permissions XML, and configure SM-P615 OTA props.

MODE="${1:-}"
if [ "$MODE" = "--compile" ]; then
    BUILDER_DIR="$(realpath "$2")"
    GH_REPO="$3"
    OUT_APK="$4"
    APK_VER_CODE="${5:-11}"

    APP_SRC="${BUILDER_DIR}/updater-app"
    BUILD_TMP="$(mktemp -d)"
    trap 'rm -rf "$BUILD_TMP"' EXIT

    ANDROID_SDK="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-/usr/local/lib/android/sdk}}"
    PLATFORM_JAR="$(ls -1 "${ANDROID_SDK}"/platforms/android-*/android.jar 2>/dev/null | sort -V | tail -n1 || true)"
    BT_DIR="$(ls -1d "${ANDROID_SDK}"/build-tools/* 2>/dev/null | sort -V | tail -n1 || true)"

    if [ -z "$PLATFORM_JAR" ] || [ -z "$BT_DIR" ]; then
        echo "[FATAL] Android SDK build-tools not found; cannot compile P615SoftwareUpdate.apk." >&2
        exit 1
    fi

    echo "=== Compiling Settings-integrated Auto-OTA Software Update app (com.wssyncmldm, vCode=${APK_VER_CODE}, channel: ${GH_REPO}) ==="
    cp -a "$APP_SRC" "${BUILD_TMP}/src"
    sed -i "s|__GITHUB_REPO__|${GH_REPO}|g" \
        "${BUILD_TMP}/src/src/com/wssyncmldm/MainActivity.java" \
        "${BUILD_TMP}/src/src/com/wssyncmldm/UpdateCheckService.java"
    # Stamp monotonically increasing versionCode so dirty-flash OTA upgrades always succeed cleanly
    sed -i "s|android:versionCode=\"[0-9]*\"|android:versionCode=\"${APK_VER_CODE}\"|g" \
        "${BUILD_TMP}/src/AndroidManifest.xml"
    sed -i "s|android:versionName=\"[^\"]*\"|android:versionName=\"9.0.${APK_VER_CODE}\"|g" \
        "${BUILD_TMP}/src/AndroidManifest.xml"

    mkdir -p "${BUILD_TMP}/res_flat" "${BUILD_TMP}/gen" "${BUILD_TMP}/classes" "${BUILD_TMP}/dex"
    "${BT_DIR}/aapt2" compile --dir "${BUILD_TMP}/src/res" -o "${BUILD_TMP}/res_flat/res.zip"
    "${BT_DIR}/aapt2" link \
        -o "${BUILD_TMP}/unsigned.apk" \
        -I "$PLATFORM_JAR" \
        --manifest "${BUILD_TMP}/src/AndroidManifest.xml" \
        --java "${BUILD_TMP}/gen" \
        "${BUILD_TMP}/res_flat/res.zip"

    javac -source 11 -target 11 -classpath "$PLATFORM_JAR" -d "${BUILD_TMP}/classes" \
        "${BUILD_TMP}/gen/com/wssyncmldm/R.java" \
        "${BUILD_TMP}/src/src/com/wssyncmldm/MainActivity.java" \
        "${BUILD_TMP}/src/src/com/wssyncmldm/UpdateHistoryProvider.java" \
        "${BUILD_TMP}/src/src/com/wssyncmldm/UpdateCheckService.java" \
        "${BUILD_TMP}/src/src/com/wssyncmldm/UpdateBootReceiver.java"

    "${BT_DIR}/d8" --min-api 31 --lib "$PLATFORM_JAR" --output "${BUILD_TMP}/dex" \
        $(find "${BUILD_TMP}/classes" -name '*.class')

    (cd "${BUILD_TMP}/dex" && zip -q -u "${BUILD_TMP}/unsigned.apk" classes.dex)
    "${BT_DIR}/zipalign" -f 4 "${BUILD_TMP}/unsigned.apk" "${BUILD_TMP}/aligned.apk"

    mkdir -p "$(dirname "$OUT_APK")"
    if [ -n "${OTA_SIGNING_PK8_B64:-}" ] && [ -n "${OTA_SIGNING_CERT_B64:-}" ]; then
        echo "Signing P615SoftwareUpdate.apk with persistent repository OTA signing key (guaranteed dirty-flash signature parity)..."
        printf '%s' "$OTA_SIGNING_PK8_B64" | base64 -d > "${BUILD_TMP}/p615_ota.pk8"
        printf '%s' "$OTA_SIGNING_CERT_B64" | base64 -d > "${BUILD_TMP}/p615_ota.x509.pem"
        chmod 600 "${BUILD_TMP}/p615_ota.pk8"
        "${BT_DIR}/apksigner" sign \
            --key "${BUILD_TMP}/p615_ota.pk8" \
            --cert "${BUILD_TMP}/p615_ota.x509.pem" \
            --out "$OUT_APK" \
            "${BUILD_TMP}/aligned.apk"
    elif [ "${REQUIRE_PERSISTENT_SIGNING:-false}" = "true" ]; then
        echo "[FATAL] REQUIRE_PERSISTENT_SIGNING=true but OTA_SIGNING_PK8_B64 / OTA_SIGNING_CERT_B64 secrets are missing!" >&2
        exit 1
    else
        echo "[WARN] Using ephemeral local dev signing key (OTA_SIGNING_PK8_B64 not set)."
        keytool -genkeypair -noprompt \
            -keystore "${BUILD_TMP}/ota_key.jks" -storepass p615ota123 -keypass p615ota123 \
            -alias p615ota -keyalg RSA -keysize 2048 -validity 10000 \
            -dname "CN=SM-P615 Software Update,O=Unofficial OneUI,C=EG" >/dev/null 2>&1
        "${BT_DIR}/apksigner" sign \
            --ks "${BUILD_TMP}/ota_key.jks" \
            --ks-pass pass:p615ota123 \
            --key-pass pass:p615ota123 \
            --out "$OUT_APK" \
            "${BUILD_TMP}/aligned.apk"
    fi

    "${BT_DIR}/apksigner" verify --print-certs "$OUT_APK"
    echo "[OK] Compiled signed Settings-integrated P615SoftwareUpdate.apk -> ${OUT_APK} ($(stat -c%s "$OUT_APK") bytes)"

elif [ "$MODE" = "--install" ]; then
    APK_PATH="$2"
    FIRM_DIR="$(realpath "$3")"
    GH_REPO="$4"
    OTA_VERSION_CODE="${5:-1}"
    BASE_LABEL="${6:-SM-X716B + Galaxy AI}"

    SYS_ROOT="${FIRM_DIR}/system/system"
    # Ensure stock FotaAgent and its old privapp XML are replaced cleanly with zero duplicate collision
    rm -rf "${SYS_ROOT}/priv-app/FotaAgent" "${SYS_ROOT}/app/FotaAgent"
    rm -f "${SYS_ROOT}/etc/permissions/privapp-permissions-com.wssyncmldm.xml"

    DEST_DIR="${SYS_ROOT}/priv-app/P615SoftwareUpdate"
    mkdir -p "$DEST_DIR" "${SYS_ROOT}/etc/permissions"

    if [ -f "$APK_PATH" ]; then
        cp -f "$APK_PATH" "${DEST_DIR}/P615SoftwareUpdate.apk"
        chmod 0644 "${DEST_DIR}/P615SoftwareUpdate.apk"
        echo "[OK] Installed Settings-integrated P615SoftwareUpdate.apk (com.wssyncmldm) into /system/priv-app/P615SoftwareUpdate/"
    else
        echo "[FATAL] Precompiled P615SoftwareUpdate.apk not found at $APK_PATH" >&2
        exit 1
    fi

    cat <<'XMLEOF' > "${SYS_ROOT}/etc/permissions/privapp-permissions-com.wssyncmldm-p615.xml"
<?xml version="1.0" encoding="utf-8"?>
<permissions>
    <privapp-permissions package="com.wssyncmldm">
        <permission name="android.permission.REBOOT"/>
        <permission name="android.permission.RECOVERY"/>
        <permission name="android.permission.ACCESS_CACHE_FILESYSTEM"/>
    </privapp-permissions>
</permissions>
XMLEOF

    # Pre-grant dangerous runtime POST_NOTIFICATIONS so Android 17 never silently drops update alerts
    mkdir -p "${SYS_ROOT}/etc/default-permissions"
    cat <<'XMLEOF' > "${SYS_ROOT}/etc/default-permissions/default-permissions-com.wssyncmldm.xml"
<?xml version="1.0" encoding="utf-8"?>
<exceptions>
    <exception package="com.wssyncmldm">
        <permission name="android.permission.POST_NOTIFICATIONS" fixed="false"/>
    </exception>
</exceptions>
XMLEOF
    chmod 0644 "${SYS_ROOT}/etc/default-permissions/default-permissions-com.wssyncmldm.xml"

    python3 - "${SYS_ROOT}/build.prop" "$GH_REPO" "$OTA_VERSION_CODE" "$BASE_LABEL" <<'PYEOF'
import pathlib, sys
p = pathlib.Path(sys.argv[1])
if not p.is_file():
    sys.exit(0)
repo, code, base = sys.argv[2], sys.argv[3], sys.argv[4]
updates = {
    "ro.p615.ota.url": f"https://raw.githubusercontent.com/{repo}/main/ota.json",
    "ro.p615.ota.version_code": code,
    "ro.p615.ota.base_device": base,
}
lines = [l for l in p.read_text(encoding="utf-8", errors="replace").splitlines() if not any(l.startswith(k + "=") for k in updates)]
lines.append("# === SM-P615 Dedicated Software Update Channel ===")
for k, v in updates.items():
    lines.append(f"{k}={v}")
p.write_text("\n".join(lines) + "\n", encoding="utf-8")
PYEOF
    echo "[OK] Configured dedicated SM-P615 Software Update props (code=${OTA_VERSION_CODE})"
else
    echo "Usage: $0 --compile <BUILDER_DIR> <GH_REPO> <OUT_APK> | --install <APK_PATH> <FIRM_DIR> <GH_REPO> [VER_CODE] [BASE_LABEL]"
    exit 1
fi
