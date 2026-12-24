#!/usr/bin/env python3
"""
12-Point Pre-Release Verification Suite for SM-P615 One UI 8.0 + Galaxy AI (Note Assist).

Runs in two stages during CI:
  --stage tree  : Validates extracted & patched system/product/system_ext tree BEFORE image packing.
  --stage final : Validates compiled images, SELinux policy, fstab parity, super.img budget,
                  boot/dtbo/vbmeta binary headers, and flashable TWRP ZIP integrity.

Exits non-zero immediately if ANY check fails so a broken/experimental ZIP can never be produced.
"""

import argparse
import hashlib
import os
import pathlib
import re
import struct
import subprocess
import sys
import tarfile
import xml.etree.ElementTree as ET
import zipfile

SUPER_MAX_BYTES = 6585057280
GROUP_MAX_BYTES = 6580862976
EROFS_MAGIC = 0xE0F5E1E2
EXT4_MAGIC = 0xEF53
DTBO_MAGIC = 0xD7B7AB1E


class VerificationSuite:
    def __init__(self) -> None:
        self.results: list[tuple[str, bool, str]] = []

    def check(self, name: str, passed: bool, detail: str) -> None:
        self.results.append((name, bool(passed), detail))
        tag = "PASS" if passed else "FAIL"
        print(f"[{tag}] {name}: {detail}")

    @property
    def all_passed(self) -> bool:
        return all(ok for _, ok, _ in self.results)

    def render_report(self, stage: str) -> str:
        lines = [
            "========================================================================",
            f"  SM-P615 One UI + Galaxy AI 14-Gate Verification Report (stage: {stage})",
            "========================================================================",
        ]
        for idx, (name, ok, detail) in enumerate(self.results, 1):
            status = "PASS" if ok else "FAIL"
            lines.append(f"  {idx:02d}. [{status}] {name}")
            lines.append(f"      -> {detail}")
        lines.append("------------------------------------------------------------------------")
        passed_n = sum(1 for _, ok, _ in self.results if ok)
        lines.append(f"  TOTAL: {passed_n}/{len(self.results)} checks passed.")
        lines.append("========================================================================")
        return "\n".join(lines) + "\n"


def parse_prop_file(path: pathlib.Path) -> dict[str, str]:
    props: dict[str, str] = {}
    if not path.is_file():
        return props
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, v = s.split("=", 1)
        props[k.strip()] = v.strip()
    return props


def verify_dex_jar(jar_path: pathlib.Path) -> tuple[bool, str]:
    if not jar_path.is_file():
        return False, f"Missing {jar_path}"
    try:
        with zipfile.ZipFile(jar_path, "r") as zf:
            dex_files = [n for n in zf.namelist() if re.match(r"^classes\d*\.dex$", n)]
            if not dex_files:
                return False, f"No classes*.dex inside {jar_path.name}"
            for df in dex_files:
                if zf.read(df)[:4] != b"dex\n":
                    return False, f"Corrupt DEX header in {jar_path.name}:{df}"
            return True, f"{jar_path.name} valid ({len(dex_files)} DEX files)"
    except Exception as exc:
        return False, f"{jar_path.name} unreadable: {exc}"


def run_tree_checks(suite: VerificationSuite, firm_dir: pathlib.Path) -> None:
    sys_root = firm_dir / "system" / "system"
    prod_root = firm_dir / "product"
    sext_root = sys_root / "system_ext"
    for cand in (firm_dir / "system_ext", firm_dir / "system" / "system_ext", sys_root / "system_ext"):
        if not cand.is_symlink() and cand.is_dir():
            sext_root = cand
            break

    # Gate 1: floating_feature.xml XML validity + Galaxy AI & SM-P615 hardware keys
    ff_path = sys_root / "etc" / "floating_feature.xml"
    if not ff_path.is_file():
        suite.check("Gate 01: floating_feature.xml", False, f"Missing {ff_path}")
    else:
        try:
            root = ET.parse(ff_path).getroot()
            fmap = {c.tag: (c.text or "").strip() for c in root}
            ai_ver = fmap.get("SEC_FLOATING_FEATURE_COMMON_CONFIG_AI_VERSION", "")
            ai_agent = fmap.get("SEC_FLOATING_FEATURE_COMMON_SUPPORT_AI_AGENT", "")
            dis_ai = "SEC_FLOATING_FEATURE_COMMON_DISABLE_NATIVE_AI" in fmap
            awesome_ai = "SEC_FLOATING_FEATURE_COMMON_CONFIG_AWESOME_INTELLIGENCE" in fmap
            dex_mode = fmap.get("SEC_FLOATING_FEATURE_COMMON_CONFIG_DEX_MODE", "")
            hfr_mode = fmap.get("SEC_FLOATING_FEATURE_LCD_CONFIG_HFR_MODE", "")
            ok = (
                bool(ai_ver)
                and ai_agent == "TRUE"
                and not dis_ai
                and not awesome_ai
                and dex_mode == "standalone"
                and hfr_mode == "0"
            )
            suite.check(
                "Gate 01: floating_feature.xml & Galaxy AI flags",
                ok,
                f"XML valid ({len(fmap)} keys), AI_VERSION={ai_ver}, AI_AGENT={ai_agent}, "
                f"DISABLE_NATIVE_AI_absent={not dis_ai}, AWESOME_AI_absent={not awesome_ai}, DEX={dex_mode}",
            )
        except Exception as exc:
            suite.check("Gate 01: floating_feature.xml & Galaxy AI flags", False, f"XML parse error: {exc}")

    # Gate 2: Patched framework.jar & services.jar DEX integrity
    fw_ok, fw_msg = verify_dex_jar(sys_root / "framework" / "framework.jar")
    sv_ok, sv_msg = verify_dex_jar(sys_root / "framework" / "services.jar")
    suite.check("Gate 02: framework.jar & services.jar DEX bytecode", fw_ok and sv_ok, f"{fw_msg}; {sv_msg}")

    # Gate 3: Tablet geometry, Single-SIM LTE RIL, Mali GPU, Linux 4.14 eBPF & 4GB RAM props
    sprops = parse_prop_file(sys_root / "build.prop")
    pprops = parse_prop_file(prod_root / "etc" / "build.prop")
    req_sys = {
        "ro.build.characteristics": "tablet",
        "ro.sf.lcd_density": "240",
        "ro.radio.noril": "no",
        "ro.hardware.egl": "mali",
        "persist.net.ebpf.disabled": "1",
        "ro.kernel.ebpf.supported": "false",
        "persist.bluetooth.a2dp_offload.disabled": "true",
    }
    mismatches = [f"{k}={sprops.get(k)!r} (expected {v!r})" for k, v in req_sys.items() if sprops.get(k) != v]
    if pprops and pprops.get("ro.product.page_size") != "4096":
        mismatches.append(f"product ro.product.page_size={pprops.get('ro.product.page_size')!r}")
    suite.check(
        "Gate 03: Tablet, LTE RIL, Mali & Linux 4.14 build.prop",
        len(mismatches) == 0,
        "All mandatory SM-P615 properties verified" if not mismatches else "; ".join(mismatches),
    )

    # Gate 4: Exynos 9611 VNDK v33 APEX present & incompatible v31 stub absent
    v33 = sext_root / "apex" / "com.android.vndk.v33.apex"
    v31 = sext_root / "apex" / "com.android.vndk.v31.apex"
    v33_ok = v33.is_file() and v33.stat().st_size > 1_000_000 and not v31.exists()
    suite.check(
        "Gate 04: Exynos 9611 VNDK v33 APEX",
        v33_ok,
        f"vndk.v33={v33.stat().st_size if v33.is_file() else 0} bytes, v31_removed={not v31.exists()}",
    )

    # Gate 5: S-Pen USP feature XML & AirCommand presence
    perm_dir = sys_root / "etc" / "permissions"
    spen_xmls = list(perm_dir.glob("com.sec.feature.spen_usp*.xml")) if perm_dir.is_dir() else []
    aircmd_dirs = [
        p
        for root in (sys_root, prod_root, sext_root)
        if root.is_dir()
        for p in root.rglob("AirCommand*")
        if p.is_dir()
    ]
    suite.check(
        "Gate 05: S-Pen USP feature & AirCommand",
        bool(spen_xmls) and bool(aircmd_dirs),
        f"spen_usp_xml={len(spen_xmls)}, AirCommand_dirs={len(aircmd_dirs)}",
    )

    # Gate 6: Priv-app permissions whitelist, bloatware hygiene & forbidden NPU HAL libs absent
    priv_xml = perm_dir / "privapp-permissions-p615-galaxyai.xml"
    bad_npu = [
        p.name
        for root in (sys_root, prod_root, sext_root)
        if root.is_dir()
        for p in root.rglob("*.so")
        if any(tok in p.name.lower() for tok in ("libqnn", "libsnpe", "libenn_", "hexagon"))
    ]
    leftover_bloat = [
        p.name
        for root in (sys_root, prod_root, sext_root)
        if root.is_dir()
        for tier in ("app", "priv-app")
        if (root / tier).is_dir()
        for p in (root / tier).iterdir()
        if p.is_dir() and p.name in ("ARZone", "SamsungFree", "GameHome", "KnoxGuard", "FotaAgent", "FBServices")
    ]
    xml_ok = False
    if priv_xml.is_file():
        try:
            ET.parse(priv_xml)
            xml_ok = True
        except Exception:
            xml_ok = False
    suite.check(
        "Gate 06: Priv-app whitelist, debloat hygiene & NPU lib filter",
        xml_ok and not bad_npu and not leftover_bloat,
        f"privapp_xml_valid={xml_ok}, leftover_bloat={leftover_bloat or 'NONE'}, incompatible_hw_npu_libs={bad_npu or 'NONE'}",
    )

    # Gate 7 (Tree): Settings-integrated Software Update APK (com.wssyncmldm), default-permissions & OTA signing parity
    ota_apk = sys_root / "priv-app" / "P615SoftwareUpdate" / "P615SoftwareUpdate.apk"
    ota_apk_ok, ota_apk_msg = verify_dex_jar(ota_apk)
    ota_perm_xml = perm_dir / "privapp-permissions-com.wssyncmldm-p615.xml"
    ota_perm_ok = False
    if ota_perm_xml.is_file():
        try:
            ET.parse(ota_perm_xml)
            ota_perm_ok = True
        except Exception:
            ota_perm_ok = False
    def_perm_xml = sys_root / "etc" / "default-permissions" / "default-permissions-com.wssyncmldm.xml"
    def_perm_ok = False
    if def_perm_xml.is_file():
        try:
            txt = def_perm_xml.read_text(encoding="utf-8", errors="replace")
            ET.fromstring(txt)
            def_perm_ok = "POST_NOTIFICATIONS" in txt
        except Exception:
            def_perm_ok = False
    expected_cert_sha = os.environ.get("P615_EXPECTED_OTA_CERT_SHA256", "").strip().lower()
    cert_ok = True
    cert_msg = "unchecked"
    if expected_cert_sha and ota_apk.is_file():
        cert_ok = False
        try:
            # Verify signing certificate SHA-256 via apksigner or META-INF/*.RSA PKCS7 cert extraction
            actual_sha = ""
            for bt_root in ("/usr/local/lib/android/sdk/build-tools",):
                if pathlib.Path(bt_root).is_dir():
                    cands = sorted(pathlib.Path(bt_root).glob("*/apksigner"))
                    if cands:
                        r = subprocess.run([str(cands[-1]), "verify", "--print-certs", str(ota_apk)], capture_output=True, text=True, timeout=20)
                        m = re.search(r"certificate SHA-256 digest:\s*([0-9a-fA-F]{64})", r.stdout)
                        if m:
                            actual_sha = m.group(1).lower()
                            break
            if not actual_sha:
                # Fallback: extract X.509 cert via openssl pkcs7 from META-INF/*.RSA
                with zipfile.ZipFile(ota_apk, "r") as zf:
                    rsa_entries = [n for n in zf.namelist() if n.startswith("META-INF/") and n.endswith((".RSA", ".EC", ".DSA"))]
                    if rsa_entries:
                        p7 = zf.read(rsa_entries[0])
                        r1 = subprocess.run(["openssl", "pkcs7", "-inform", "DER", "-print_certs"], input=p7, capture_output=True, timeout=15)
                        if r1.returncode == 0 and b"BEGIN CERTIFICATE" in r1.stdout:
                            r2 = subprocess.run(["openssl", "x509", "-outform", "DER"], input=r1.stdout, capture_output=True, timeout=15)
                            if r2.returncode == 0 and r2.stdout:
                                actual_sha = hashlib.sha256(r2.stdout).hexdigest().lower()
            cert_ok = actual_sha == expected_cert_sha
            cert_msg = f"match={cert_ok} ({actual_sha[:12] or 'missing'})"
        except Exception as exc:
            cert_msg = f"err={exc}"
    ota_url_prop = sprops.get("ro.p615.ota.url", "")
    stock_fota_absent = not (sys_root / "priv-app" / "FotaAgent").exists()
    suite.check(
        "Gate 07: Settings-integrated Software Update APK (com.wssyncmldm), notif pre-grant & persistent cert",
        ota_apk_ok and ota_perm_ok and def_perm_ok and cert_ok and ota_url_prop.startswith("https://") and stock_fota_absent,
        f"apk={ota_apk_msg}, perm_xml={ota_perm_ok}, notif_default_grant={def_perm_ok}, cert={cert_msg}, ota_url={ota_url_prop or 'MISSING'}, stock_fota_replaced={stock_fota_absent}",
    )


def inspect_fs_magic(img_path: pathlib.Path) -> str:
    if not img_path.is_file() or img_path.stat().st_size < 4096:
        return "invalid"
    with open(img_path, "rb") as f:
        f.seek(1024)
        buf = f.read(128)
    (erofs_m,) = struct.unpack_from("<I", buf, 0)
    if erofs_m == EROFS_MAGIC:
        return "erofs"
    (ext4_m,) = struct.unpack_from("<H", buf, 0x38)
    if ext4_m == EXT4_MAGIC:
        return "ext4"
    return "unknown"


def parse_fstab_mounts(fstab_path: pathlib.Path) -> dict[str, str]:
    mounts: dict[str, str] = {}
    if not fstab_path.is_file():
        return mounts
    for line in fstab_path.read_text(encoding="utf-8", errors="replace").splitlines():
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        parts = s.split()
        if len(parts) >= 3:
            mounts[parts[1]] = parts[2]
    return mounts


def run_final_checks(suite: VerificationSuite, out_dir: pathlib.Path, expected_fs: str) -> None:
    # Gate 7: Partition image filesystem headers & system_ext parity
    has_sext_img = (out_dir / "system_ext.img").is_file() and (out_dir / "system_ext.img").stat().st_size > 0
    expected_parts = {
        "system": expected_fs,
        "product": expected_fs,
        "vendor": "ext4",
        "odm": "ext4",
    }
    if has_sext_img:
        expected_parts["system_ext"] = expected_fs

    part_errors = []
    total_img_bytes = 0
    for part, exp_magic in expected_parts.items():
        ip = out_dir / f"{part}.img"
        actual = inspect_fs_magic(ip)
        if actual != exp_magic:
            part_errors.append(f"{part}.img={actual} (expected {exp_magic})")
        elif ip.is_file():
            total_img_bytes += ip.stat().st_size

    suite.check(
        "Gate 08: Partition filesystem headers & total budget",
        not part_errors and total_img_bytes <= GROUP_MAX_BYTES,
        f"used={total_img_bytes:,}/{GROUP_MAX_BYTES:,} bytes ({total_img_bytes / (1024**3):.2f} GiB)"
        + ("" if not part_errors else f"; errors={part_errors}"),
    )

    # Gate 9: Ramdisk & Vendor fstab.exynos9611 parity (including /system_ext!)
    rfstab = parse_fstab_mounts(out_dir / "verified_ramdisk_fstab.exynos9611")
    vfstab = parse_fstab_mounts(out_dir / "verified_vendor_fstab.exynos9611")
    fstab_ok = (
        rfstab.get("/system") == expected_fs
        and vfstab.get("/system") == expected_fs
        and rfstab.get("/product") == expected_fs
        and vfstab.get("/product") == expected_fs
        and rfstab.get("/vendor") == "ext4"
        and vfstab.get("/vendor") == "ext4"
        and rfstab.get("/data") == "ext4"
        and vfstab.get("/data") == "ext4"
        and (("/system_ext" in rfstab) == has_sext_img)
        and (("/system_ext" in vfstab) == has_sext_img)
    )
    suite.check(
        "Gate 09: Ramdisk & Vendor fstab.exynos9611 synchronization",
        fstab_ok,
        f"separate_system_ext={has_sext_img}, ramdisk={rfstab}, vendor={vfstab}",
    )

    # Gate 10: Precompiled SELinux policy & Vendor LTE RIL library
    sepol = out_dir / "verified_precompiled_sepolicy"
    ril_marker = out_dir / "verified_vendor_ril.txt"
    sepol_ok = sepol.is_file() and sepol.stat().st_size > 100_000
    ril_ok = ril_marker.is_file() and "PRESENT" in ril_marker.read_text(encoding="utf-8")
    suite.check(
        "Gate 10: SELinux precompiled_sepolicy & SM-P615 libsec-ril",
        sepol_ok and ril_ok,
        f"sepolicy_bytes={sepol.stat().st_size if sepol.is_file() else 0}, libsec_ril={ril_ok}",
    )

    # Gate 11: boot.img, dtbo.img & vbmeta_disabled.img binary headers
    boot_p = out_dir / "boot.img"
    dtbo_p = out_dir / "dtbo.img"
    vbm_p = out_dir / "vbmeta_disabled.img"

    boot_ok = (
        boot_p.is_file()
        and boot_p.stat().st_size <= 67108864
        and boot_p.read_bytes()[:8] == b"ANDROID!"
        and boot_p.read_bytes()[-16:] == b"SEANDROIDENFORCE"
    )
    dtbo_ok = (
        dtbo_p.is_file()
        and dtbo_p.stat().st_size >= 4096
        and struct.unpack_from(">I", dtbo_p.read_bytes(), 0)[0] == DTBO_MAGIC
    )
    vbm_bytes = vbm_p.read_bytes() if vbm_p.is_file() else b""
    vbm_ok = len(vbm_bytes) == 65536 and vbm_bytes[:4] == b"AVB0" and struct.unpack_from(">I", vbm_bytes, 120)[0] == 0
    suite.check(
        "Gate 11: boot.img, dtbo.img & AVB0 vbmeta binary headers",
        boot_ok and dtbo_ok and vbm_ok,
        f"boot_ok={boot_ok}, dtbo_ok={dtbo_ok}, vbmeta_avb0_ok={vbm_ok}",
    )

    # Gate 12: Raw super.img size gate
    super_sz_file = out_dir / "verified_super_raw_size.txt"
    super_sz = int(super_sz_file.read_text().strip()) if super_sz_file.is_file() else 0
    suite.check(
        "Gate 12: SM-P615 super.img physical ceiling (<= 6,585,057,280 B)",
        0 < super_sz <= SUPER_MAX_BYTES,
        f"super_raw_bytes={super_sz:,} / {SUPER_MAX_BYTES:,}",
    )

    # Gate 13: Universal Recovery OTA ZIP structure, gzip/xz magic & UNIX LF update-binary
    zip_p = out_dir / "OneUI-GalaxyAI-SM-P615-OTA.zip"
    if not zip_p.is_file():
        zip_p = out_dir / "OneUI8-GalaxyAI-SM-P615-TWRP.zip"
    zip_ok = False
    zip_detail = "Missing OneUI-GalaxyAI-SM-P615-OTA.zip"
    if zip_p.is_file():
        try:
            with zipfile.ZipFile(zip_p, "r") as zf:
                names = set(zf.namelist())
                req_entries = {
                    "META-INF/com/google/android/update-binary",
                    "META-INF/com/google/android/updater-script",
                    "boot.img",
                    "dtbo.img",
                    "vbmeta_disabled.img",
                }
                missing = req_entries - names
                super_entry = "super.img.gz" if "super.img.gz" in names else ("super.img.xz" if "super.img.xz" in names else "")
                if not super_entry:
                    missing.add("super.img.gz")
                super_magic_ok = False
                if super_entry == "super.img.gz":
                    with zf.open(super_entry) as sf:
                        super_magic_ok = sf.read(2) == b"\x1f\x8b"
                elif super_entry == "super.img.xz":
                    with zf.open(super_entry) as sf:
                        super_magic_ok = sf.read(6) == b"\xfd7zXZ\x00"
                ub_bytes = zf.read("META-INF/com/google/android/update-binary") if not missing else b"\r\n"
                has_crlf = b"\r\n" in ub_bytes
                has_model_guard = b"gta4xl" in ub_bytes and b"P615*" in ub_bytes
                zip_ok = not missing and super_magic_ok and not has_crlf and has_model_guard
                zip_detail = (
                    f"file={zip_p.name}, size={zip_p.stat().st_size:,} B, payload={super_entry} (magic={super_magic_ok}), "
                    f"missing={sorted(missing) or 'NONE'}, unix_lf={not has_crlf}, p615_guard={has_model_guard}"
                )
        except Exception as exc:
            zip_detail = f"ZIP corrupt: {exc}"
    suite.check("Gate 13: Universal Recovery OTA ZIP & SM-P615 model guard", zip_ok, zip_detail)

    # Gate 14: 1-Click Odin AP .tar structure & LZ4 stream entries
    odin_p = out_dir / "AP_OneUI_GalaxyAI_SM-P615_Odin.tar"
    if not odin_p.is_file():
        odin_p = out_dir / "AP_OneUI8_GalaxyAI_SM-P615_Odin.tar"
    odin_ok = False
    odin_detail = "Missing AP_OneUI_GalaxyAI_SM-P615_Odin.tar"
    if odin_p.is_file():
        try:
            with tarfile.open(odin_p, "r") as tf:
                tnames = set(tf.getnames())
                req_tar = {"boot.img.lz4", "dtbo.img.lz4", "vbmeta.img.lz4", "super.img.lz4"}
                missing_tar = req_tar - tnames
                lz4_ok = True
                for en in req_tar & tnames:
                    ef = tf.extractfile(en)
                    magic_bytes = ef.read(4) if ef else b""
                    if magic_bytes != b"\x04\x22\x4d\x18":
                        lz4_ok = False
                odin_ok = not missing_tar and lz4_ok
                odin_detail = (
                    f"file={odin_p.name}, size={odin_p.stat().st_size:,} B, entries={sorted(tnames)}, "
                    f"missing={sorted(missing_tar) or 'NONE'}, lz4_frame_magic={lz4_ok}"
                )
        except Exception as exc:
            odin_detail = f"TAR corrupt: {exc}"
    suite.check("Gate 14: 1-Click Odin AP .tar & LZ4 frame headers", odin_ok, odin_detail)


def main() -> int:
    ap = argparse.ArgumentParser(description="Verify SM-P615 One UI 8 + Galaxy AI build integrity")
    ap.add_argument("--stage", choices=("tree", "final"), required=True)
    ap.add_argument("--firm-dir", type=pathlib.Path, default=None)
    ap.add_argument("--out-dir", type=pathlib.Path, required=True)
    ap.add_argument("--expected-fs", default="erofs")
    args = ap.parse_args()

    suite = VerificationSuite()
    if args.stage == "tree":
        if not args.firm_dir:
            print("--firm-dir is required for --stage tree", file=sys.stderr)
            return 2
        run_tree_checks(suite, args.firm_dir)
    else:
        run_final_checks(suite, args.out_dir, args.expected_fs)

    report = suite.render_report(args.stage)
    args.out_dir.mkdir(parents=True, exist_ok=True)
    report_path = args.out_dir / "VERIFICATION_REPORT.txt"
    mode = "a" if args.stage == "final" and report_path.is_file() else "w"
    with open(report_path, mode, encoding="utf-8") as f:
        f.write(report)

    if not suite.all_passed:
        print(f"\n[ABORT] Verification failed at stage '{args.stage}'. Inspect {report_path}", file=sys.stderr)
        return 1

    print(f"\n[VERIFIED] All '{args.stage}' verification gates passed -> {report_path}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
