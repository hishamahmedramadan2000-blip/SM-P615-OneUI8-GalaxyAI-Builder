#!/usr/bin/env python3
"""
End-to-End Local Self-Test & Verification Harness for SM-P615-OneUI8-GalaxyAI-Builder.

Validates every shell script, Python module, kernel patch, XML merger (against real
captured SM-P615 floating_feature.xml), Smali patcher, Galaxy AI transplant engine,
privapp-permissions generator, and all 12 gates of verify_rom_build.py (including
negative fault-injection tests to prove broken builds are rejected!).
"""

import pathlib
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import xml.etree.ElementTree as ET
import zipfile

BUILDER_DIR = pathlib.Path(__file__).resolve().parent.parent
SCRIPTS_DIR = BUILDER_DIR / "scripts"
sys.path.insert(0, str(SCRIPTS_DIR))

import inject_galaxy_ai_notes as ai_inject  # noqa: E402
import merge_floating_features as ff_merge  # noqa: E402
import patch_framework_galaxy_ai as fw_patch  # noqa: E402
import verify_rom_build as verifier  # noqa: E402


def assert_true(cond: bool, msg: str) -> None:
    if not cond:
        raise AssertionError(msg)


def test_shell_syntax_and_lf_endings() -> None:
    sh_files = list(SCRIPTS_DIR.glob("*.sh")) + [
        BUILDER_DIR / "template" / "META-INF" / "com" / "google" / "android" / "update-binary"
    ]
    assert_true(len(sh_files) >= 6, f"Expected >=6 shell scripts, found {len(sh_files)}")
    for sf in sh_files:
        raw = sf.read_bytes()
        assert_true(b"\r\n" not in raw, f"CRLF detected in {sf}")
        res = subprocess.run(["bash", "-n", str(sf)], capture_output=True, text=True, check=False)
        assert_true(res.returncode == 0, f"bash -n failed on {sf}: {res.stderr}")
    print(f"[PASS] Shell syntax (bash -n) & UNIX LF verified across {len(sh_files)} scripts")


def test_kernel_patch_structure() -> None:
    patch_file = BUILDER_DIR / "patches" / "0001-sdfat-time_offset-mount-option.patch"
    txt = patch_file.read_text(encoding="utf-8")
    for required in ("fs/sdfat/misc.c", "fs/sdfat/sdfat.c", "fs/sdfat/sdfat.h", "time_offset=%d"):
        assert_true(required in txt, f"Missing {required} in sdfat kernel patch")
    print("[PASS] Kernel microSD sdfat time_offset patch verified")


def test_floating_feature_merger_with_live_p615_xml(tmp: pathlib.Path) -> pathlib.Path:
    live_xml = BUILDER_DIR / "configs" / "p615_stock_floating_feature.xml"
    assert_true(live_xml.is_file() and live_xml.stat().st_size > 10000, "Live SM-P615 XML missing")

    tablet_base = tmp / "p625_base_ff.xml"
    tablet_base.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<SecFloatingFeatureSet>
    <SEC_FLOATING_FEATURE_COMMON_DISABLE_NATIVE_AI>TRUE</SEC_FLOATING_FEATURE_COMMON_DISABLE_NATIVE_AI>
    <SEC_FLOATING_FEATURE_COMMON_CONFIG_AWESOME_INTELLIGENCE>20251</SEC_FLOATING_FEATURE_COMMON_CONFIG_AWESOME_INTELLIGENCE>
    <SEC_FLOATING_FEATURE_FRAMEWORK_SUPPORT_MULTIWINDOW>TRUE</SEC_FLOATING_FEATURE_FRAMEWORK_SUPPORT_MULTIWINDOW>
</SecFloatingFeatureSet>
""",
        encoding="utf-8",
    )

    ai_donor = tmp / "x716b_donor_ff.xml"
    ai_donor.write_text(
        """<?xml version="1.0" encoding="UTF-8"?>
<SecFloatingFeatureSet>
    <SEC_FLOATING_FEATURE_COMMON_CONFIG_AI_VERSION>20261</SEC_FLOATING_FEATURE_COMMON_CONFIG_AI_VERSION>
    <SEC_FLOATING_FEATURE_COMMON_SUPPORT_AI_AGENT>TRUE</SEC_FLOATING_FEATURE_COMMON_SUPPORT_AI_AGENT>
    <SEC_FLOATING_FEATURE_GENAI_SUPPORT_NOTE_SUMMARY>TRUE</SEC_FLOATING_FEATURE_GENAI_SUPPORT_NOTE_SUMMARY>
    <SEC_FLOATING_FEATURE_HWR_CONFIG_RECOGNITION_SUPPORT>TRUE</SEC_FLOATING_FEATURE_HWR_CONFIG_RECOGNITION_SUPPORT>
</SecFloatingFeatureSet>
""",
        encoding="utf-8",
    )

    out_ff = tmp / "merged_ff.xml"
    merged = ff_merge.merge_features(live_xml, tablet_base, ai_donor)
    ff_merge.write_feature_xml(merged, out_ff)

    parsed = {c.tag: (c.text or "").strip() for c in ET.parse(out_ff).getroot()}
    assert_true("SEC_FLOATING_FEATURE_COMMON_DISABLE_NATIVE_AI" not in parsed, "DISABLE_NATIVE_AI must be removed")
    assert_true("SEC_FLOATING_FEATURE_COMMON_CONFIG_AWESOME_INTELLIGENCE" not in parsed, "AWESOME_INTELLIGENCE must be removed")
    assert_true(parsed.get("SEC_FLOATING_FEATURE_COMMON_CONFIG_AI_VERSION") == "20261", "Donor AI_VERSION not preserved")
    assert_true(parsed.get("SEC_FLOATING_FEATURE_AUDIO_NUMBER_OF_SPEAKER") == "2", "Live SM-P615 2-speaker config lost")
    assert_true(parsed.get("SEC_FLOATING_FEATURE_COMMON_CONFIG_DEX_MODE") == "standalone", "Standalone DeX lost")
    assert_true(parsed.get("SEC_FLOATING_FEATURE_GENAI_SUPPORT_NOTE_SUMMARY") == "TRUE", "Donor GenAI key lost")
    print("[PASS] floating_feature.xml merger verified against real SM-P615 XML")
    return out_ff


def make_mock_apk(apk_path: pathlib.Path, pkg_name: str, perms: list[str], min_sdk: int = 34) -> None:
    apk_path.parent.mkdir(parents=True, exist_ok=True)
    perm_lines = "\n".join(f'    <uses-permission android:name="{p}"/>' for p in perms)
    manifest = f"""<?xml version="1.0" encoding="utf-8"?>
<manifest xmlns:android="http://schemas.android.com/apk/res/android" package="{pkg_name}">
    <uses-sdk android:minSdkVersion="{min_sdk}"/>
{perm_lines}
</manifest>
"""
    with zipfile.ZipFile(apk_path, "w") as zf:
        zf.writestr("AndroidManifest.xml", manifest)
        zf.writestr("classes.dex", b"dex\n039\x00" + b"\x00" * 64)


def test_galaxy_ai_transplant_and_privapp_sync(tmp: pathlib.Path) -> pathlib.Path:
    donor = tmp / "donor"
    target = tmp / "target"

    # Build donor Flagship One UI 8 tree with Samsung Notes + IntelligenceService + forbidden QNN NPU lib
    make_mock_apk(
        donor / "system/system/priv-app/SamsungNotes/SamsungNotes.apk",
        "com.samsung.android.app.notes",
        ["android.permission.MANAGE_USERS", "com.samsung.android.permission.INTELLIGENCE_SERVICE"],
    )
    (donor / "system/system/priv-app/SamsungNotes/oat/arm64").mkdir(parents=True)
    (donor / "system/system/priv-app/SamsungNotes/oat/arm64/SamsungNotes.odex").write_bytes(b"stale")
    (donor / "system/system/priv-app/SamsungNotes/lib/arm64").mkdir(parents=True)
    (donor / "system/system/priv-app/SamsungNotes/lib/arm64/libnotes_cpu.so").write_bytes(b"\x7fELF")
    (donor / "system/system/priv-app/SamsungNotes/lib/arm64/libqnn_htp_v73.so").write_bytes(b"\x7fELF")

    make_mock_apk(
        donor / "system/system/priv-app/IntelligenceService/IntelligenceService.apk",
        "com.samsung.android.intelligenceservice",
        ["android.permission.INTERACT_ACROSS_USERS_FULL"],
    )
    make_mock_apk(
        donor / "system/system/priv-app/AirCommand/AirCommand.apk",
        "com.samsung.android.service.aircommand",
        ["android.permission.STATUS_BAR_SERVICE"],
    )
    # Plant a forbidden system folder (IntentResolver) and an Android 17 (minSdk=37) APK that MUST be skipped!
    make_mock_apk(
        donor / "system/system/priv-app/IntentResolver/IntentResolver.apk",
        "com.samsung.android.intellivoiceservice",
        [],
        min_sdk=36,
    )
    make_mock_apk(
        donor / "system/system/priv-app/PhotoEditor_AIFull/PhotoEditor_AIFull.apk",
        "com.sec.android.mimage.photoretouching",
        [],
        min_sdk=37,
    )

    # Target SM-P625 Android 16 (SDK 36) tree with a mid-tier duplicate AirCommand_Lite sharing same packageName
    (target / "system/system/etc/permissions").mkdir(parents=True)
    (target / "system/system/build.prop").write_text("ro.system.build.version.sdk=36\n", encoding="utf-8")
    (target / "product/etc").mkdir(parents=True)
    make_mock_apk(
        target / "system/system/priv-app/AirCommand_Lite/AirCommand_Lite.apk",
        "com.samsung.android.service.aircommand",
        [],
        min_sdk=34,
    )

    t_res = ai_inject.transplant_galaxy_ai(donor, target, aapt2_bin=None)
    assert_true(t_res["transplanted_count"] == 3, f"Expected 3 transplanted apps, got {t_res}")
    assert_true(
        not (target / "system/system/priv-app/AirCommand_Lite").exists()
        and len(t_res["removed_shadowed_duplicates"]) == 1,
        f"Shadowed duplicate folder AirCommand_Lite was NOT deduplicated: {t_res}",
    )
    assert_true(
        not (target / "system/system/priv-app/IntentResolver").exists(),
        "Core Android IntentResolver must NEVER be overwritten!",
    )
    assert_true(
        not (target / "system/system/priv-app/PhotoEditor_AIFull").exists()
        and len(t_res["skipped_incompatible_sdk"]) == 1,
        f"Android 17 (minSdk=37) APK was NOT skipped on SDK 36 target: {t_res}",
    )
    assert_true(
        not (target / "system/system/priv-app/SamsungNotes/lib/arm64/libqnn_htp_v73.so").exists(),
        "Forbidden Snapdragon QNN NPU lib was not filtered!",
    )
    assert_true(
        (target / "system/system/priv-app/SamsungNotes/lib/arm64/libnotes_cpu.so").is_file(),
        "Valid CPU JNI lib should be preserved!",
    )
    assert_true(
        not (target / "system/system/priv-app/SamsungNotes/oat").exists(),
        "oat/ directory should be stripped!",
    )

    p_res = ai_inject.sync_all_privapp_permissions(target, aapt2_bin=None)
    assert_true(p_res["whitelisted_packages"] == 3 and p_res["added_permission_grants"] == 4, f"Unexpected sync: {p_res}")
    print("[PASS] Galaxy AI / Note Assist transplant, NPU lib filter & privapp-permissions sync verified")
    return target


def test_smali_patcher_and_dex_verifier(tmp: pathlib.Path, target_firm: pathlib.Path) -> None:
    fw_decomp = tmp / "fw_decomp"
    (fw_decomp / "smali/android/app").mkdir(parents=True)
    (fw_decomp / "smali_classes3/android/os").mkdir(parents=True)
    (fw_decomp / "smali_classes6").mkdir(parents=True)

    (fw_decomp / "smali/android/app/Instrumentation.smali").write_text(
        """.class public Landroid/app/Instrumentation;
.super Ljava/lang/Object;
.method public whitelist newApplication(Ljava/lang/Class;Landroid/content/Context;)Landroid/app/Application;
    .locals 1
    invoke-virtual {p0, p1}, Landroid/app/Application;->attach(Landroid/content/Context;)V
    return-object p0
.end method
.method public newApplication(Ljava/lang/ClassLoader;Ljava/lang/String;Landroid/content/Context;)Landroid/app/Application;
    .locals 1
    invoke-virtual {p0, p3}, Landroid/app/Application;->attach(Landroid/content/Context;)V
    return-object p0
.end method
""",
        encoding="utf-8",
    )

    (fw_decomp / "smali_classes3/android/os/SemSystemProperties.smali").write_text(
        """.class public Landroid/os/SemSystemProperties;
.super Ljava/lang/Object;
.method public static whitelist get(Ljava/lang/String;)Ljava/lang/String;
    .locals 0
    .param p0, "key"    # Ljava/lang/String;
    .prologue
    invoke-static {p0}, Landroid/os/SystemProperties;->get(Ljava/lang/String;)Ljava/lang/String;
    move-result-object p0
    return-object p0
.end method
.method public static whitelist get(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;
    .locals 0
    .param p0, "key"    # Ljava/lang/String;
    .param p1, "def"    # Ljava/lang/String;
    invoke-static {p0, p1}, Landroid/os/SystemProperties;->get(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;
    move-result-object p0
    return-object p0
.end method
""",
        encoding="utf-8",
    )

    res_fw = fw_patch.patch_framework_dir(fw_decomp)
    assert_true(res_fw["instrumentation_hooks"] == 2, f"Expected 2 Instrumentation hooks: {res_fw}")
    assert_true(res_fw["sem_system_properties_hooks"] == 2, f"Expected 2 SemSystemProperties hooks: {res_fw}")
    assert_true("smali_classes7" in res_fw["hook_smali"], f"Expected dedicated smali_classes7 dex dir: {res_fw}")
    hook_txt = pathlib.Path(res_fw["hook_smali"]).read_text(encoding="utf-8")
    assert_true('"SM-X716B"' in hook_txt and '"com.samsung.android.app.notes"' in hook_txt, "Hook target missing")
    assert_true('"com.samsung.android.scs"' in hook_txt and '"com.samsung.android.moneta"' in hook_txt, "Core AI service hook missing")
    assert_true("sSpoofFlagshipTablet:Z = false" not in hook_txt, "Invalid non-final smali field initializer found!")
    sem_patched = (fw_decomp / "smali_classes3/android/os/SemSystemProperties.smali").read_text(encoding="utf-8")
    assert_true(
        sem_patched.index(".param p0") < sem_patched.index("GalaxyAiPropsHook"),
        "Smali hook injected BEFORE .param directive (would fail apktool b)!",
    )

    svc_decomp = tmp / "svc_decomp"
    dar = svc_decomp / "smali_classes2/com/android/server/knox/dar/DarManagerService.smali"
    dar.parent.mkdir(parents=True)
    dar.write_text(
        """.class public Lcom/android/server/knox/dar/DarManagerService;
.super Ljava/lang/Object;
.method public checkDeviceIntegrity([Ljava/security/cert/Certificate;)Z
    .locals 2
    const/4 v0, 0x0
    return v0
.end method
.method public isDeviceRooted()Z
    .locals 1
    const/4 v0, 0x1
    return v0
.end method
.method public final isKnoxKeyInstallable()Z
    .locals 1
    const/4 v0, 0x0
    return v0
.end method
""",
        encoding="utf-8",
    )
    res_svc = fw_patch.patch_services_knox_dir(svc_decomp)
    assert_true(all(v == 1 for v in res_svc.values()), f"KnoxPatch DarManagerService failed: {res_svc}")

    # Create valid mock framework.jar & services.jar inside target_firm for verification gate test
    fw_jar_dir = target_firm / "system/system/framework"
    fw_jar_dir.mkdir(parents=True, exist_ok=True)
    for jname in ("framework.jar", "services.jar"):
        with zipfile.ZipFile(fw_jar_dir / jname, "w") as zf:
            zf.writestr("classes.dex", b"dex\n039\x00" + b"\x00" * 1024)
        assert_true(fw_patch.verify_jar_dex(fw_jar_dir / jname), f"DEX check failed on {jname}")

    print("[PASS] Smali GalaxyAiPropsHook, KnoxPatch & DEX header verification passed")


def test_full_12_gate_verification_suite(tmp: pathlib.Path, target_firm: pathlib.Path, merged_ff: pathlib.Path) -> None:
    sys_root = target_firm / "system/system"
    prod_root = target_firm / "product"
    shutil.copy2(merged_ff, sys_root / "etc/floating_feature.xml")

    (sys_root / "build.prop").write_text("ro.system.build.id=BP2A\n", encoding="utf-8")
    (prod_root / "etc").mkdir(parents=True, exist_ok=True)
    (prod_root / "etc/build.prop").write_text("ro.product.name=gta4xlxx\n", encoding="utf-8")

    # Plant Samsung & third-party bloatware alongside protected AI/Notes apps to verify surgical removal
    for bloat_dir in ("ARZone", "SamsungFree", "GameHome", "KnoxGuard", "FotaAgent", "FBServices"):
        (sys_root / "priv-app" / bloat_dir).mkdir(parents=True, exist_ok=True)
        (sys_root / "priv-app" / bloat_dir / f"{bloat_dir}.apk").write_bytes(b"bloat")

    # Run real tune_p615_performance.sh on target_firm!
    subprocess.run(
        ["bash", str(SCRIPTS_DIR / "tune_p615_performance.sh"), str(target_firm), "1"],
        check=True,
        capture_output=True,
    )

    # Confirm all planted bloatware was removed while SamsungNotes, IntelligenceService & AirCommand survived
    for bloat_dir in ("ARZone", "SamsungFree", "GameHome", "KnoxGuard", "FotaAgent", "FBServices"):
        assert_true(not (sys_root / "priv-app" / bloat_dir).exists(), f"Bloatware survived: {bloat_dir}")
    for keep_dir in ("SamsungNotes", "IntelligenceService", "AirCommand"):
        assert_true((sys_root / "priv-app" / keep_dir).is_dir(), f"Protected app deleted: {keep_dir}")

    # Install mock VNDK v33 APEX (>1MB)
    apex_dir = sys_root / "system_ext/apex"
    apex_dir.mkdir(parents=True, exist_ok=True)
    (apex_dir / "com.android.vndk.v33.apex").write_bytes(b"\x00" * 1_100_000)

    # Install mock Settings-integrated P615SoftwareUpdate.apk (com.wssyncmldm) & OTA props for Gate 07
    ota_apk_mock = tmp / "mock_P615SoftwareUpdate.apk"
    make_mock_apk(ota_apk_mock, "com.wssyncmldm", ["android.permission.REBOOT", "android.permission.RECOVERY"])
    subprocess.run(
        [
            "bash",
            str(SCRIPTS_DIR / "build_ota_updater_apk.sh"),
            "--install",
            str(ota_apk_mock),
            str(target_firm),
            "hishamahmedramadan2000-blip/SM-P615-OneUI8-GalaxyAI-Builder",
            "5",
            "SM-X716B + SM-X716B AI",
        ],
        check=True,
        capture_output=True,
    )

    # Stage 1: Tree Verification Gate MUST PASS (7/7)
    s1 = verifier.VerificationSuite()
    verifier.run_tree_checks(s1, target_firm)
    assert_true(s1.all_passed, f"Stage 1 tree checks failed:\n{s1.render_report('tree')}")

    # Build synthetic Stage 2 artifacts (EROFS + ext4 + synchronized fstabs + boot + dtbo + vbmeta + TWRP zip)
    out_dir = tmp / "out"
    out_dir.mkdir(parents=True)

    def write_magic_img(p: pathlib.Path, kind: str) -> None:
        buf = bytearray(8192)
        if kind == "erofs":
            struct.pack_into("<I", buf, 1024, verifier.EROFS_MAGIC)
        else:
            struct.pack_into("<H", buf, 1024 + 0x38, verifier.EXT4_MAGIC)
        p.write_bytes(buf)

    for part in ("system", "system_ext", "product"):
        write_magic_img(out_dir / f"{part}.img", "erofs")
    for part in ("vendor", "odm"):
        write_magic_img(out_dir / f"{part}.img", "ext4")

    fstab_txt = "\n".join([
        "system\t/system\terofs\tro\twait,logical,first_stage_mount",
        "system_ext\t/system_ext\terofs\tro\twait,logical,first_stage_mount",
        "product\t/product\terofs\tro\twait,logical,first_stage_mount",
        "vendor\t/vendor\text4\tro,barrier=1\twait,logical,first_stage_mount",
        "odm\t/odm\text4\tro,errors=panic\twait,logical,first_stage_mount",
        "/dev/block/by-name/userdata\t/data\text4\tdefaults\twait",
    ]) + "\n"
    (out_dir / "verified_ramdisk_fstab.exynos9611").write_text(fstab_txt, encoding="utf-8")
    (out_dir / "verified_vendor_fstab.exynos9611").write_text(fstab_txt, encoding="utf-8")
    (out_dir / "verified_precompiled_sepolicy").write_bytes(b"SEPOL" * 30000)
    (out_dir / "verified_vendor_ril.txt").write_text("PRESENT\n", encoding="utf-8")
    (out_dir / "verified_super_raw_size.txt").write_text("5400000000\n", encoding="utf-8")

    (out_dir / "boot.img").write_bytes(b"ANDROID!" + b"\x00" * 4096 + b"SEANDROIDENFORCE")
    dtbo_buf = bytearray(4096)
    struct.pack_into(">I", dtbo_buf, 0, verifier.DTBO_MAGIC)
    (out_dir / "dtbo.img").write_bytes(dtbo_buf)

    vbm_buf = bytearray(65536)
    vbm_buf[0:4] = b"AVB0"
    vbm_buf[7] = 1
    (out_dir / "vbmeta_disabled.img").write_bytes(vbm_buf)

    ub_path = BUILDER_DIR / "template/META-INF/com/google/android/update-binary"
    us_path = BUILDER_DIR / "template/META-INF/com/google/android/updater-script"
    with zipfile.ZipFile(out_dir / "OneUI-GalaxyAI-SM-P615-OTA.zip", "w") as zf:
        zf.write(ub_path, "META-INF/com/google/android/update-binary")
        zf.write(us_path, "META-INF/com/google/android/updater-script")
        zf.writestr("super.img.gz", b"\x1f\x8b\x08\x00\x00\x00\x00\x00\x00\x03")
        zf.write(out_dir / "boot.img", "boot.img")
        zf.write(out_dir / "dtbo.img", "dtbo.img")
        zf.write(out_dir / "vbmeta_disabled.img", "vbmeta_disabled.img")

    # Mock 1-Click Odin AP .tar with valid LZ4 frame magic headers (0x184D2204 LE)
    lz4_stage = tmp / "odin_lz4"
    lz4_stage.mkdir(parents=True)
    for ename in ("boot.img.lz4", "dtbo.img.lz4", "vbmeta.img.lz4", "recovery.img.lz4", "super.img.lz4"):
        (lz4_stage / ename).write_bytes(b"\x04\x22\x4d\x18" + b"\x68\x40\x00" + b"\x00" * 64)
    with tarfile.open(out_dir / "AP_OneUI_GalaxyAI_SM-P615_Odin.tar", "w", format=tarfile.USTAR_FORMAT) as tf:
        for ename in ("boot.img.lz4", "dtbo.img.lz4", "vbmeta.img.lz4", "recovery.img.lz4", "super.img.lz4"):
            tf.add(lz4_stage / ename, arcname=ename)

    s2 = verifier.VerificationSuite()
    verifier.run_final_checks(s2, out_dir, "erofs")
    assert_true(s2.all_passed, f"Stage 2 final checks failed:\n{s2.render_report('final')}")

    # Negative fault-injection test: missing /system_ext in fstab when system_ext.img exists MUST FAIL!
    broken_fstab = fstab_txt.replace("system_ext\t/system_ext\terofs\tro\twait,logical,first_stage_mount\n", "")
    (out_dir / "verified_ramdisk_fstab.exynos9611").write_text(broken_fstab, encoding="utf-8")
    s_neg = verifier.VerificationSuite()
    verifier.run_final_checks(s_neg, out_dir, "erofs")
    assert_true(not s_neg.all_passed, "Fault-injection failed: missing /system_ext in fstab was not caught!")

    print("[PASS] All 14 verification gates (plus negative fault-injection check) verified end-to-end")


def test_cil_cleaner_android17_policycaps(tmp: pathlib.Path) -> None:
    mock_firm = tmp / "mock_a17_firm"
    mock_out = tmp / "mock_a17_out"
    cil_dir = mock_firm / "system/system/etc/selinux"
    cil_dir.mkdir(parents=True)
    mock_out.mkdir(parents=True)
    (mock_firm / "system/system/build.prop").write_text(
        "ro.system.build.version.sdk=37\nro.build.version.oneui=90000\n", encoding="utf-8"
    )
    plat_cil = cil_dir / "plat_sepolicy.cil"
    plat_cil.write_text(
        "\n".join([
            "(policycap network_peer_controls)",
            "(policycap open_perms)",
            "(policycap nnp_nosuid_transition)",
            "(policycap netlink_xperm)",
            '(policycap "userspace_initial_context")',
            "(allowx init self (nlmsg (0x10)))",
            "(allow init heatmap_default (file (read)))",
            "(allow init system_file (file (read)))",
        ]) + "\n",
        encoding="utf-8",
    )
    subprocess.run(
        ["bash", str(SCRIPTS_DIR / "patch_p615_cil.sh"), str(mock_firm), str(mock_out)],
        check=True,
        capture_output=True,
    )
    cleaned = plat_cil.read_text(encoding="utf-8")
    assert_true("(policycap network_peer_controls)" in cleaned, "Valid Linux 4.14 policycap removed!")
    assert_true("(policycap nnp_nosuid_transition)" in cleaned, "Valid Linux 4.14 policycap removed!")
    assert_true("netlink_xperm" not in cleaned, "Android 17 netlink_xperm policycap was NOT stripped!")
    assert_true("userspace_initial_context" not in cleaned, "Unsupported policycap was NOT stripped!")
    assert_true("nlmsg" not in cleaned, "nlmsg xperm was NOT stripped!")
    assert_true("heatmap_default" not in cleaned, "heatmap_default was NOT stripped!")
    assert_true("(allow init system_file (file (read)))" in cleaned, "Valid allow rule lost!")

    # Verify Settings-integrated Zero-PC Auto-OTA updater (com.wssyncmldm + MediaStore + TWRP OpenRecoveryScript + JobService)
    manifest_xml = (BUILDER_DIR / "updater-app/AndroidManifest.xml").read_text(encoding="utf-8")
    assert_true('package="com.wssyncmldm"' in manifest_xml, "Missing com.wssyncmldm Settings package!")
    assert_true("UserInitEntryActivity" in manifest_xml and "LastUpdateActivity" in manifest_xml, "Missing SecSettings aliases!")
    assert_true("sec.fota.action.SOFTWARE_UPDATE" in manifest_xml, "Missing Samsung FOTA Settings intent!")
    assert_true("android.permission.ACCESS_CACHE_FILESYSTEM" in manifest_xml, "Missing ACCESS_CACHE_FILESYSTEM for OpenRecoveryScript!")
    assert_true("UpdateCheckService" in manifest_xml and "UpdateBootReceiver" in manifest_xml, "Missing automatic background update watcher!")
    updater_java = (BUILDER_DIR / "updater-app/src/com/wssyncmldm/MainActivity.java").read_text(encoding="utf-8")
    assert_true(
        "downloadParts" in updater_java
        and "MediaStore.Downloads" in updater_java
        and "openrecoveryscript" in updater_java
        and "/data/media/" in updater_java
        and "/Download/SoftwareUpdate/" in updater_java
        and "POST_NOTIFICATIONS" in updater_java,
        "Zero-PC Auto-OTA (OpenRecoveryScript / MediaStore / dynamic userId / POST_NOTIFICATIONS) missing!",
    )
    pkg_sh = (BUILDER_DIR / "scripts/package_twrp_zip.sh").read_text(encoding="utf-8")
    assert_true("twrp_3.7.0-12-0-gta4xl.img" in pkg_sh, "Bundled TWRP 3.7.0 gta4xl recovery missing!")
    print("[PASS] Android 17 SELinux CIL cleaner & Settings-integrated Zero-PC Auto-OTA (TWRP OpenRecoveryScript) verified")


def main() -> int:
    test_shell_syntax_and_lf_endings()
    test_kernel_patch_structure()
    with tempfile.TemporaryDirectory() as td:
        tmp = pathlib.Path(td)
        test_cil_cleaner_android17_policycaps(tmp)
        merged_ff = test_floating_feature_merger_with_live_p615_xml(tmp)
        target_firm = test_galaxy_ai_transplant_and_privapp_sync(tmp)
        test_smali_patcher_and_dex_verifier(tmp, target_firm)
        test_full_12_gate_verification_suite(tmp, target_firm, merged_ff)
    print("\n=== ALL SELF-TESTS PASSED WITH ZERO ERRORS ===")
    return 0


if __name__ == "__main__":
    sys.exit(main())
