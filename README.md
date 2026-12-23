# Verified One UI 8.0 + Galaxy AI (`Note Assist`) Builder for Samsung Galaxy Tab S6 Lite LTE (`SM-P615` / `gta4xl`)

Production-hardened, self-verifying GitHub Actions ROM & kernel builder engineered specifically for the **Samsung Galaxy Tab S6 Lite 2020 LTE (`SM-P615`, Exynos 9611, `P615XXSAFYD1` / `EGY`)** to deliver **One UI 8.0 (Android 16)** with **Galaxy AI integrated inside Samsung Notes (`Note Assist`, `Writing Assist`, `Drawing Assist`, `Photo Assist`)**, **S-Pen Air Command**, **Samsung DeX**, **microSD card mounting**, and **Single-SIM 4G+ LTE**.

---

## Why This Architecture Avoids Typical Port Bugs

1. **Native Tablet LTE Base (`SM-P625` Tab S6 Lite 2024 LTE, `P625XXS7CYK1`):**
   - Keeps native **10.4" `240 dpi` Tablet UI**, Multi-Window, Taskbar, `AirCommand`, `Samsung DeX`, Single-SIM LTE `TeleService`, and `zygote64_32` (`arm64-v8a` + `armeabi-v7a`) without phone-to-tablet layout crashes.
2. **Surgical Flagship Galaxy AI & `Note Assist` Transplant (`SM-X716B` Galaxy Tab S9 5G One UI 8.0):**
   - Automatically downloads official Flagship Tablet One UI 8.0 firmware (`SM-X716B/EUX`, with automatic fallback to `SM-X710/EUX` and `SM-S901B/EUX`) and transplants `Samsung Notes`, `IntelligenceService`, `AiCore`, `SmartCore`, `PersonalDataCore`, `WritingToolkit`, `DrawingAssist`, `HoneyBoard`, `Interpreter`, `BixbyVision`, `OCR`, and `PhotoEditor_AIFull`.
   - Filters out incompatible Snapdragon/Exynos2200 hardware-NPU-only HAL `.so` files (`*qnn*`, `*snpe*`, `*htp*`, `*hexagon*`, `*enn*`) so Cloud/CPU AI runs cleanly on `Exynos 9611`.
   - Auto-generates `/system/etc/permissions/privapp-permissions-p615-galaxyai.xml` for every `priv-app` APK to prevent `PackageManagerService` privileged-permission bootloops.
3. **Per-App Flagship Tablet Identity (`GalaxyAiPropsHook`) + `KnoxPatch`:**
   - Injects `io.p615.galaxyai.GalaxyAiPropsHook` into `framework.jar`: `Samsung Notes` and Galaxy AI cloud packages see **`SM-X716B`** (passing Samsung's Galaxy AI whitelist), while Camera, RIL/Phone, IMS, and regular apps continue to see **`SM-P615` (`gta4xl`)**.
   - Patches `samsungkeystoreutils.jar` (`AttestParameterSpec`) and `services.jar` (`DarManagerService`) so **Samsung Account, Samsung Notes Cloud Sync, Secure Folder, and Cloud Galaxy AI** authenticate despite `Knox 0x1`.
4. **3 Critical Boot/Hardware Fixes Over Previous Builders:**
   - **`system_ext` `fstab.exynos9611` Synchronization:** Dynamically matches both ramdisk and vendor `fstab.exynos9611` against built partitions so `/system_ext` (and `com.android.vndk.v33.apex`) always mounts in first-stage `init`.
   - **Android 16 microSD Fix:** Applies `patches/0001-sdfat-time_offset-mount-option.patch` to `LineageOS/android_kernel_samsung_gta4xl` (`lineage-23.2`, Linux `4.14.356+`) so external microSD cards mount without `-EINVAL`.
   - **`6.13 GB` Super Budget + 4GB RAM Comfort Tuning:** Strips precompiled `oat`/`vdex` (~1.4 GB saved), compresses read-only partitions with `EROFS`, and tunes LMKD/Dalvik heap for smooth `Samsung Notes` + PDF split-screen on 4GB RAM.
5. **12-Point Hard Verification Gate (`scripts/verify_rom_build.py`):**
   - Validates XML syntax, Galaxy AI `floating_feature.xml` keys, DEX bytecode headers, `privapp-permissions`, `VNDK v33`, `secilc` SELinux policy compilation, `libsec-ril.so`, `fstab` parity, `boot`/`dtbo`/`vbmeta` binary headers, `super.img` ceiling (`<= 6,585,057,280` B), and TWRP ZIP model guards. If any check fails, CI aborts instead of uploading a broken build.

---

## Step-by-Step Build Instructions (Zero Local Linux Needed)

1. Create a new repository on your GitHub account (public, so GitHub Actions minutes are completely free) and push all files in this folder (`SM-P615-OneUI8-GalaxyAI-Builder`).
2. Open your GitHub repository → **Actions** tab → **Build Verified One UI 8 + Galaxy AI ROM for SM-P615** → click **Run workflow**.
3. Keep the pre-configured defaults (already matched to your tablet: `STOCK_CSC=EGY`, `TARGET_DEVICE=SM-P625`, `AI_DONOR_MODEL=SM-X716B`, `OUTPUT_FILESYSTEM=erofs`, `SIM_SLOTS_COUNT=1`) and start the run (~30–45 minutes).
4. Once green, download the **`OneUI8-GalaxyAI-SM-P615-Verified`** artifact and inspect `VERIFICATION_REPORT.txt` (`12/12 checks passed`) and `SHA256SUMS.txt`.

---

## Safe Flashing Checklist on `SM-P615` (`P615XXSAFYD1`)

1. **PC Safety Net First:** Download **Odin3 v3.14.4** + official **`SM-P615` Android 13 (`P615XXSAFYD1` / `EGY`)** stock firmware onto your PC before unlocking anything.
2. **Unlock Bootloader:** Enable **OEM Unlocking** in Developer Options → power off → hold **Vol Up + Vol Down** while plugging USB into PC → long-press **Vol Up** to unlock bootloader *(wipes all data and permanently sets `Knox 0x1`)*.
3. **Flash Custom Recovery (`TWRP` / `OrangeFox` for `gta4xl`):** Flash `recovery.tar` + `vbmeta_disabled.img` in Odin `AP` / `USERDATA` with Auto-Reboot unticked, then boot straight into Recovery (**Power + Vol Up**).
4. **Mandatory `EFS` Backup:** In TWRP/OrangeFox → **Backup** → select **`EFS`** (and `Modem`) → copy that backup onto your PC or microSD card (protects your `IMEI` and 4G+ permanently).
5. **Flash the Verified ROM:**
   - Flash `OneUI8-GalaxyAI-SM-P615-TWRP.zip`.
   - Go to **Wipe → Format Data → type `yes`** (mandatory when coming from encrypted stock).
   - Reboot to System *(first boot takes ~5–8 minutes while Android 16 ART compiles apps)*.
6. **Activate Galaxy AI in Samsung Notes:**
   - Connect to Wi-Fi / 4G+, sign in to your **Samsung Account**, update **Samsung Notes** if prompted in Galaxy Store, and enable **Settings → Galaxy AI → Note Assist**.
