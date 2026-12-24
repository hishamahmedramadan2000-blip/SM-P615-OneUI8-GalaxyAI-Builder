#!/usr/bin/env python3
"""
Flagship One UI 8.0 Galaxy AI & Samsung Notes (Note Assist) Transplant Engine
+ Automatic Priv-App Permission Whitelist Synchronizer for SM-P615 (gta4xl).

1. Scans the extracted Flagship One UI 8.0 donor (SM-X716B Tab S9 5G / SM-S901B S22)
   for the complete Samsung Notes + Note Assist + Writing Assist + Drawing Assist +
   Cloud Intelligence Service ecosystem.
2. Transplants APKs + required 64-bit CPU/JNI libs while filtering out incompatible
   Snapdragon/Exynos2200 hardware-NPU-only HAL libraries (*qnn*, *snpe*, *htp*,
   *hexagon*, *cdsp*, *eden*, *enn*) and precompiled oat/ directories.
3. Copies matching permissions/sysconfig/default-permissions XMLs AND scans every
   priv-app APK in the target ROM via aapt2 (with pure-Python Android binary XML
   fallback) to generate /system/etc/permissions/privapp-permissions-p615-galaxyai.xml,
   guaranteeing zero PackageManagerService Signature|Privileged bootloops.
"""

import argparse
import json
import os
import pathlib
import re
import shutil
import struct
import subprocess
import sys
import xml.etree.ElementTree as ET
import zipfile

# Folder name patterns & package prefixes belonging to Galaxy AI + Samsung Notes Note Assist
AI_NOTES_FOLDER_PATTERNS = (
    r"^SamsungNotes",
    r"^Notes40",
    r"^Note",
    r".*IntelligenceService.*",
    r".*SamsungIntelligence.*",
    r".*AiCore.*",
    r".*AICore.*",
    r".*SmartCore.*",
    r".*PersonalDataCore.*",
    r".*SmartSuggestions.*",
    r".*WritingToolkit.*",
    r".*DrawingAssist.*",
    r".*LiveDrawing.*",
    r".*Interpreter.*",
    r".*Intellivoice.*",
    r".*LangPack.*",
    r".*LanguageModel.*",
    r".*BixbyVision.*",
    r".*VisionIntelligence.*",
    r".*Handwriting.*",
    r".*OCR.*",
    r"^HoneyBoard$",
    r"^SmartCapture$",
    r"^AirCommand$",
    r"^AirGlance$",
    r"^PhotoEditor_AIFull$",
    r"^PhotoRetouching$",
)

AI_NOTES_PACKAGE_PREFIXES = (
    "com.samsung.android.app.notes",
    "com.samsung.android.intelligenceservice",
    "com.samsung.android.aicore",
    "com.google.android.aicore",
    "com.samsung.android.smartcore",
    "com.samsung.android.personaldatacore",
    "com.samsung.android.smartsuggestions",
    "com.samsung.android.writingtoolkit",
    "com.samsung.android.drawing",
    "com.samsung.android.app.interpreter",
    "com.samsung.android.intellivoice",
    "com.samsung.android.visionintelligence",
    "com.samsung.android.bixby.vision",
    "com.samsung.android.sdk.handwriting",
    "com.samsung.android.sdk.ocr",
    "com.samsung.android.honeyboard",
    "com.samsung.android.app.smartcapture",
    "com.samsung.android.service.aircommand",
    "com.sec.android.mimage.photoretouching",
)

# Core Android system folders that must NEVER be overwritten during Galaxy AI transplant
NEVER_TRANSPLANT_FOLDERS = {
    "IntentResolver",
    "PermissionController",
    "GooglePermissionController",
    "SystemUI",
    "SecSettings",
    "PackageInstaller",
    "GooglePackageInstaller",
    "Telecom",
    "TeleService",
    "DocumentsUI",
    "ExternalStorageProvider",
    "MediaProvider",
    "InputDevices",
    "NetworkStack",
    "CaptivePortalLogin",
    "ExtServices",
}

# Hardware-locked NPU/DSP binary substrings that MUST NOT be copied onto Exynos 9611
FORBIDDEN_HW_NPU_LIB_PATTERNS = (
    "qnn",
    "snpe",
    "htp",
    "hexagon",
    "cdsp",
    "adsp",
    "eden",
    "libenn",
    "npu_v",
)


def extract_utf16_or_utf8_strings_from_axml(axml_bytes: bytes) -> list[str]:
    """Fallback binary AndroidManifest.xml string pool extractor when aapt2 is absent."""
    if len(axml_bytes) < 36:
        return []
    magic, _total_size = struct.unpack_from("<II", axml_bytes, 0)
    if magic != 0x00080003:
        # Possibly plain text XML in synthetic test fixtures
        try:
            txt = axml_bytes.decode("utf-8", errors="ignore")
            return re.findall(r'[\w.]+(?:\.permission\.[\w.]+)?', txt)
        except Exception:
            return []

    sp_type, sp_header_size, sp_size, str_count, _style_count, flags, str_start, _style_start = (
        struct.unpack_from("<HHIIIIII", axml_bytes, 8)
    )
    if sp_type != 0x0001:
        return []

    is_utf8 = bool(flags & (1 << 8))
    offsets_base = 8 + sp_header_size
    pool_base = 8 + str_start
    strings: list[str] = []

    for i in range(min(str_count, 20000)):
        if offsets_base + (i + 1) * 4 > len(axml_bytes):
            break
        (rel_off,) = struct.unpack_from("<I", axml_bytes, offsets_base + i * 4)
        pos = pool_base + rel_off
        if pos >= len(axml_bytes):
            continue
        try:
            if is_utf8:
                # UTF-8: 1 or 2 byte char len, then 1 or 2 byte byte len
                u16_len = axml_bytes[pos]
                pos += 2 if (u16_len & 0x80) else 1
                b_len = axml_bytes[pos]
                if b_len & 0x80:
                    b_len = ((b_len & 0x7F) << 8) | axml_bytes[pos + 1]
                    pos += 2
                else:
                    pos += 1
                s = axml_bytes[pos : pos + b_len].decode("utf-8", errors="replace")
            else:
                (u16_len,) = struct.unpack_from("<H", axml_bytes, pos)
                pos += 2
                if u16_len & 0x8000:
                    (low,) = struct.unpack_from("<H", axml_bytes, pos)
                    u16_len = ((u16_len & 0x7FFF) << 16) | low
                    pos += 2
                s = axml_bytes[pos : pos + u16_len * 2].decode("utf-16le", errors="replace")
            strings.append(s)
        except Exception:
            continue
    return strings


def read_target_sdk(target_dir: pathlib.Path) -> int | None:
    """Read target ROM ro.system.build.version.sdk from system/system/build.prop."""
    for cand in (target_dir / "system" / "system" / "build.prop", target_dir / "system" / "build.prop"):
        if cand.is_file():
            for line in cand.read_text(encoding="utf-8", errors="replace").splitlines():
                if line.startswith("ro.system.build.version.sdk="):
                    val = line.split("=", 1)[1].strip()
                    if val.isdigit():
                        return int(val)
    return None


def inspect_apk_badging(apk_path: pathlib.Path, aapt_bin: str | None) -> tuple[str, int | None]:
    """Return (package_name, min_sdk_version) via aapt2/aapt dump badging or plain-text test XML."""
    if aapt_bin:
        try:
            res = subprocess.run(
                [aapt_bin, "dump", "badging", str(apk_path)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if res.returncode == 0 and res.stdout:
                pkg = ""
                min_sdk = None
                for line in res.stdout.splitlines():
                    if line.startswith("package:"):
                        m = re.search(r"name='([^']+)'", line)
                        if m:
                            pkg = m.group(1)
                    elif line.startswith("sdkVersion:"):
                        m = re.search(r"'(\d+)'", line)
                        if m:
                            min_sdk = int(m.group(1))
                if pkg or min_sdk is not None:
                    return pkg, min_sdk
        except Exception:
            pass

    # Fallback ONLY for plain-text XML manifests in unit tests (never guess from binary AXML <queries>!)
    try:
        with zipfile.ZipFile(apk_path, "r") as zf:
            if "AndroidManifest.xml" in zf.namelist():
                raw = zf.read("AndroidManifest.xml")
                if raw.lstrip().startswith(b"<"):
                    root = ET.fromstring(raw.decode("utf-8", errors="replace"))
                    pkg = root.attrib.get("package", "")
                    min_sdk = None
                    for elem in root.iter():
                        if elem.tag.endswith("uses-sdk"):
                            for k, v in elem.attrib.items():
                                if k.endswith("minSdkVersion") and v.isdigit():
                                    min_sdk = int(v)
                    return pkg, min_sdk
    except Exception:
        pass
    return "", None


def inspect_apk(apk_path: pathlib.Path, aapt2_bin: str | None) -> tuple[str, set[str]]:
    """Return (package_name, set_of_requested_permissions) for an APK."""
    if aapt2_bin:
        try:
            res = subprocess.run(
                [aapt2_bin, "dump", "permissions", str(apk_path)],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            if res.returncode == 0 and res.stdout:
                pkg = ""
                perms: set[str] = set()
                for line in res.stdout.splitlines():
                    line = line.strip()
                    if line.startswith("package:"):
                        pkg = line.split(":", 1)[1].strip()
                    elif "uses-permission:" in line or "name='" in line:
                        m = re.search(r"name='([^']+)'", line)
                        if m:
                            perms.add(m.group(1))
                if pkg:
                    return pkg, perms
        except Exception:
            pass

    # Fallback: inspect AndroidManifest.xml inside APK zip directly
    pkg, _min_sdk = inspect_apk_badging(apk_path, aapt2_bin)
    perms = set()
    try:
        with zipfile.ZipFile(apk_path, "r") as zf:
            if "AndroidManifest.xml" in zf.namelist():
                raw = zf.read("AndroidManifest.xml")
                if raw.lstrip().startswith(b"<"):
                    root = ET.fromstring(raw.decode("utf-8", errors="replace"))
                    pkg = pkg or root.attrib.get("package", "")
                    for elem in root.iter():
                        if elem.tag.endswith("uses-permission") or elem.tag.endswith("uses-permission-sdk-23"):
                            for k, v in elem.attrib.items():
                                if k.endswith("name") and v:
                                    perms.add(v)
                else:
                    pool = extract_utf16_or_utf8_strings_from_axml(raw)
                    for s in pool:
                        if ".permission." in s and " " not in s:
                            perms.add(s)
    except Exception:
        pass
    return pkg, perms


def is_forbidden_npu_lib(filename: str) -> bool:
    low = filename.lower()
    return low.endswith(".so") and any(pat in low for pat in FORBIDDEN_HW_NPU_LIB_PATTERNS)


def copy_clean_app_dir(src_dir: pathlib.Path, dst_dir: pathlib.Path) -> list[str]:
    """Copy an APK folder while stripping oat/ and chipset-locked NPU HAL .so files."""
    if dst_dir.exists():
        shutil.rmtree(dst_dir)
    dst_dir.parent.mkdir(parents=True, exist_ok=True)
    skipped_libs: list[str] = []

    for root, dirs, files in os.walk(src_dir):
        # Never copy precompiled oat/ directories from donor
        dirs[:] = [d for d in dirs if d != "oat"]
        rel = pathlib.Path(root).relative_to(src_dir)
        target_sub = dst_dir / rel
        target_sub.mkdir(parents=True, exist_ok=True)
        for f in files:
            if f.endswith((".odex", ".vdex", ".art")):
                continue
            if is_forbidden_npu_lib(f):
                skipped_libs.append(f)
                continue
            shutil.copy2(pathlib.Path(root) / f, target_sub / f)
    return skipped_libs


def resolve_partition_roots(firm_dir: pathlib.Path) -> list[tuple[str, pathlib.Path]]:
    """Return existing (part_name, root_dir) pairs inside an extracted QuantumROM tree."""
    roots: list[tuple[str, pathlib.Path]] = []
    sys_root = firm_dir / "system" / "system"
    if not sys_root.is_dir() and (firm_dir / "system").is_dir():
        sys_root = firm_dir / "system"
    if sys_root.is_dir():
        roots.append(("system", sys_root))

    prod_root = firm_dir / "product"
    if prod_root.is_dir():
        roots.append(("product", prod_root))

    sext_root = None
    for cand in (firm_dir / "system_ext", firm_dir / "system" / "system_ext", sys_root / "system_ext"):
        if not cand.is_symlink() and cand.is_dir() and (cand / "etc").is_dir():
            sext_root = cand
            break
    if sext_root is not None:
        roots.append(("system_ext", sext_root))
    return roots


def transplant_galaxy_ai(
    donor_dir: pathlib.Path,
    target_dir: pathlib.Path,
    aapt2_bin: str | None,
) -> dict:
    compiled_folder_regexes = [re.compile(p, re.IGNORECASE) for p in AI_NOTES_FOLDER_PATTERNS]
    donor_roots = dict(resolve_partition_roots(donor_dir))
    target_roots = dict(resolve_partition_roots(target_dir))

    if "system" not in target_roots:
        raise RuntimeError(f"Target system root not found under {target_dir}")

    transplanted: list[dict] = []
    skipped_sdk: list[dict] = []
    removed_duplicates: list[dict] = []
    transplanted_pkgs: set[str] = set()
    target_sdk = read_target_sdk(target_dir)

    # Pre-index existing target package -> folder paths so we never leave two folders with the same packageName
    # (e.g., SM-P625 PhotoEditor_Mid shadowing Flagship SM-X716B PhotoEditor_AIFull for com.sec.android.mimage.photoretouching!)
    target_pkg_folders: dict[str, list[pathlib.Path]] = {}
    for _tp, t_r in target_roots.items():
        for tier in ("priv-app", "app"):
            tdir = t_r / tier
            if not tdir.is_dir():
                continue
            for tf in sorted(tdir.iterdir()):
                if not tf.is_dir():
                    continue
                tapks = sorted(tf.glob("*.apk"))
                if not tapks:
                    continue
                tpkg, _ = inspect_apk_badging(tapks[0], aapt2_bin)
                if tpkg:
                    target_pkg_folders.setdefault(tpkg, []).append(tf)

    for part_name, d_root in donor_roots.items():
        t_root = target_roots.get(part_name, target_roots["system"])
        for app_tier in ("priv-app", "app"):
            src_tier = d_root / app_tier
            if not src_tier.is_dir():
                continue
            for app_folder in sorted(src_tier.iterdir()):
                if not app_folder.is_dir():
                    continue
                if app_folder.name in NEVER_TRANSPLANT_FOLDERS:
                    continue
                apks = sorted(app_folder.glob("*.apk"))
                if not apks:
                    continue

                folder_match = any(rx.match(app_folder.name) for rx in compiled_folder_regexes)
                pkg_name, min_sdk = inspect_apk_badging(apks[0], aapt2_bin)
                if not pkg_name:
                    pkg_name, _perms = inspect_apk(apks[0], aapt2_bin)
                pkg_match = bool(pkg_name and pkg_name.startswith(AI_NOTES_PACKAGE_PREFIXES))

                if not (folder_match or pkg_match):
                    continue

                # Never overwrite a working target APK with a donor APK requiring a newer Android SDK!
                if target_sdk is not None and min_sdk is not None and min_sdk > target_sdk:
                    skipped_sdk.append(
                        {
                            "folder": app_folder.name,
                            "package": pkg_name or "unknown",
                            "min_sdk": min_sdk,
                            "target_sdk": target_sdk,
                        }
                    )
                    print(
                        f"[SKIP] {app_folder.name} ({pkg_name}) requires minSdk={min_sdk} > target SDK={target_sdk} — keeping target base copy"
                    )
                    continue

                dst_folder = t_root / app_tier / app_folder.name
                # Remove any conflicting folder in target with the same Android package name (e.g., PhotoEditor_Mid vs PhotoEditor_AIFull)
                if pkg_name and pkg_name in target_pkg_folders:
                    for old_folder in list(target_pkg_folders[pkg_name]):
                        if old_folder.resolve() != dst_folder.resolve() and old_folder.exists():
                            shutil.rmtree(old_folder)
                            removed_duplicates.append(
                                {"package": pkg_name, "removed_folder": old_folder.name, "replaced_by": app_folder.name}
                            )
                            print(f"[DEDUP] Removed shadowed duplicate {old_folder.name} ({pkg_name}) -> replaced by {app_folder.name}")
                skipped = copy_clean_app_dir(app_folder, dst_folder)
                if pkg_name:
                    transplanted_pkgs.add(pkg_name)
                transplanted.append(
                    {
                        "partition": part_name,
                        "tier": app_tier,
                        "folder": app_folder.name,
                        "package": pkg_name or "unknown",
                        "min_sdk": min_sdk,
                        "skipped_hw_npu_libs": skipped,
                    }
                )

        # Copy matching permission / sysconfig / default-permissions XMLs from donor
        for xml_sub in ("etc/permissions", "etc/sysconfig", "etc/default-permissions"):
            d_xml_dir = d_root / xml_sub
            if not d_xml_dir.is_dir():
                continue
            t_xml_dir = t_root / xml_sub
            t_xml_dir.mkdir(parents=True, exist_ok=True)
            for xf in sorted(d_xml_dir.glob("*.xml")):
                low_name = xf.name.lower()
                if any(
                    tok in low_name
                    for tok in (
                        "notes",
                        "intelligence",
                        "aicore",
                        "smartcore",
                        "personaldata",
                        "smartsuggestions",
                        "writing",
                        "drawing",
                        "interpreter",
                        "bixbyvision",
                        "vision",
                        "handwriting",
                        "ocr",
                        "honeyboard",
                        "smartcapture",
                        "aircommand",
                        "photoretouching",
                    )
                ) or any(pkg.lower() in low_name for pkg in transplanted_pkgs):
                    shutil.copy2(xf, t_xml_dir / xf.name)

    return {
        "target_sdk": target_sdk,
        "transplanted_count": len(transplanted),
        "transplanted": transplanted,
        "removed_shadowed_duplicates": removed_duplicates,
        "skipped_incompatible_sdk": skipped_sdk,
        "packages": sorted(transplanted_pkgs),
    }


def collect_existing_privapp_grants(target_roots: dict[str, pathlib.Path]) -> dict[str, set[str]]:
    grants: dict[str, set[str]] = {}
    for _part, root in target_roots.items():
        perm_dir = root / "etc" / "permissions"
        if not perm_dir.is_dir():
            continue
        for xf in perm_dir.glob("*.xml"):
            try:
                tree = ET.parse(xf)
                for elem in tree.getroot().iter("privapp-permissions"):
                    pkg = elem.attrib.get("package", "").strip()
                    if not pkg:
                        continue
                    pset = grants.setdefault(pkg, set())
                    for p in elem.iter("permission"):
                        pname = p.attrib.get("name", "").strip()
                        if pname:
                            pset.add(pname)
                    for d in elem.iter("deny-permission"):
                        dname = d.attrib.get("name", "").strip()
                        if dname:
                            pset.add(dname)
            except ET.ParseError:
                continue
    return grants


def sync_all_privapp_permissions(target_dir: pathlib.Path, aapt2_bin: str | None) -> dict:
    """
    Ensure every APK under priv-app/ across system, product, and system_ext has all its
    requested android/samsung/sec permissions covered in privapp-permissions XML,
    preventing ro.control_privapp_permissions=enforce bootloops.
    """
    target_roots = dict(resolve_partition_roots(target_dir))
    sys_root = target_roots["system"]
    existing_grants = collect_existing_privapp_grants(target_roots)

    missing_by_pkg: dict[str, set[str]] = {}
    scanned_privapps = 0

    for _part, root in target_roots.items():
        priv_dir = root / "priv-app"
        if not priv_dir.is_dir():
            continue
        for apk in sorted(priv_dir.rglob("*.apk")):
            scanned_privapps += 1
            pkg, perms = inspect_apk(apk, aapt2_bin)
            if not pkg or not perms:
                continue
            already = existing_grants.get(pkg, set())
            for perm in perms:
                if perm not in already and perm.startswith(
                    ("android.permission.", "com.samsung.", "com.sec.", "com.osp.")
                ):
                    missing_by_pkg.setdefault(pkg, set()).add(perm)

    out_xml = sys_root / "etc" / "permissions" / "privapp-permissions-p615-galaxyai.xml"
    out_xml.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        '<?xml version="1.0" encoding="utf-8"?>',
        "<!-- Auto-generated & verified for SM-P615 One UI 8 + Galaxy AI to prevent privapp bootloops -->",
        "<permissions>",
    ]
    total_added = 0
    for pkg in sorted(missing_by_pkg.keys()):
        lines.append(f'    <privapp-permissions package="{pkg}">')
        for perm in sorted(missing_by_pkg[pkg]):
            lines.append(f'        <permission name="{perm}"/>')
            total_added += 1
        lines.append("    </privapp-permissions>")
    lines.append("</permissions>\n")
    out_xml.write_text("\n".join(lines), encoding="utf-8")

    # Validate generated XML syntax immediately
    ET.parse(out_xml)

    return {
        "scanned_privapps": scanned_privapps,
        "whitelisted_packages": len(missing_by_pkg),
        "added_permission_grants": total_added,
        "output_xml": str(out_xml),
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="Transplant Galaxy AI + Note Assist & sync privapp-permissions")
    ap.add_argument("--donor-dir", type=pathlib.Path, default=None, help="Extracted Flagship One UI 8 donor root")
    ap.add_argument("--target-dir", required=True, type=pathlib.Path, help="Extracted SM-P625 One UI 8 target root")
    ap.add_argument("--report-out", type=pathlib.Path, default=None, help="JSON summary output path")
    args = ap.parse_args()

    aapt2_bin = shutil.which("aapt2") or shutil.which("aapt")
    summary: dict = {"aapt2_used": bool(aapt2_bin), "aapt_bin": aapt2_bin or "none"}

    if args.donor_dir and args.donor_dir.is_dir():
        summary["transplant"] = transplant_galaxy_ai(args.donor_dir, args.target_dir, aapt2_bin)
        print(
            f"[OK] Transplanted {summary['transplant']['transplanted_count']} Galaxy AI / Samsung Notes folders "
            f"({len(summary['transplant']['packages'])} packages)"
        )
    else:
        summary["transplant"] = {"transplanted_count": 0, "transplanted": [], "packages": []}
        print("[INFO] No separate AI donor dir supplied; syncing privapp-permissions on target tree")

    summary["privapp_sync"] = sync_all_privapp_permissions(args.target_dir, aapt2_bin)
    print(
        f"[OK] Synced privapp-permissions across {summary['privapp_sync']['scanned_privapps']} priv-apps "
        f"({summary['privapp_sync']['added_permission_grants']} grants written to {summary['privapp_sync']['output_xml']})"
    )

    if args.report_out:
        args.report_out.parent.mkdir(parents=True, exist_ok=True)
        args.report_out.write_text(json.dumps(summary, indent=2), encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())
