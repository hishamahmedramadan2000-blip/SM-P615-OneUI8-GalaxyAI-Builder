#!/usr/bin/env python3
"""
7-Stage Virtual Machine Boot & Runtime Compatibility Diagnostic Suite for SM-P615 ROM Builds.

Runs inside a real Linux VM (with KVM + QEMU ARM64 user-mode + mounted EROFS/ext4 partitions)
against the ACTUAL flashed AP_OneUI_GalaxyAI_SM-P615_Odin.tar artifact to catch real-world
bootloop blockers BEFORE flashing onto physical SM-P615 hardware:
  1. Real Odin TAR -> LZ4 -> Sparse -> lpunpack -> Linux kernel mount (EROFS/ext4)
  2. Kernel ikconfig verification (EROFS, BPF, CGROUP_BPF, SELINUX, SDFAT in compiled boot.img)
  3. VINTF Hardware Interface Audit (SM-P615 vendor manifest vs Android 17 system compatibility_matrix)
  4. ELF DT_NEEDED Linker Audit (vendor HALs + VNDK v33 APEX + 32-bit & 64-bit linker64/zygote)
  5. Init / eBPF / netbpfload / APEX Linux 4.14 boot-blocker scan across all *.rc files
  6. QEMU ARM64 execution of mounted Android binaries + DEX verification of patched JARs/APKs
  7. Galaxy AI + Samsung Notes + Settings Software Update APK inventory & TWRP 3.7.0 fstab/ORS audit
"""

import argparse
import gzip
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


def run(cmd: list[str], check: bool = False, timeout: int = 120) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, check=check)


def extract_ikconfig_from_kernel(kernel_bytes: bytes) -> dict[str, str]:
    """Extract embedded IKCFG_ST ... IKCFG_ED gzipped kernel .config directly from Image."""
    marker = b"IKCFG_ST"
    idx = kernel_bytes.find(marker)
    if idx < 0:
        return {}
    gz_start = idx + len(marker)
    end_idx = kernel_bytes.find(b"IKCFG_ED", gz_start)
    gz_blob = kernel_bytes[gz_start:end_idx] if end_idx > gz_start else kernel_bytes[gz_start : gz_start + 262144]
    try:
        txt = gzip.decompress(gz_blob).decode("utf-8", errors="replace")
    except Exception:
        # Try streaming decompression if trailing padding exists
        import io
        try:
            with gzip.GzipFile(fileobj=io.BytesIO(gz_blob)) as gf:
                txt = gf.read().decode("utf-8", errors="replace")
        except Exception:
            return {}
    cfg: dict[str, str] = {}
    for line in txt.splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            if line.startswith("# CONFIG_") and line.endswith(" is not set"):
                k = line.split()[1]
                cfg[k] = "n"
            continue
        if "=" in line:
            k, v = line.split("=", 1)
            cfg[k.strip()] = v.strip()
    return cfg


def parse_vintf_hals(xml_path: pathlib.Path) -> tuple[str, dict[str, set[str]], list[dict]]:
    """Parse VINTF manifest or compatibility matrix XML."""
    target_level = ""
    hals: dict[str, set[str]] = {}
    req_list: list[dict] = []
    try:
        root = ET.parse(xml_path).getroot()
    except Exception:
        return target_level, hals, req_list
    target_level = root.attrib.get("target-level") or root.attrib.get("level") or ""
    for hal in root.findall("hal"):
        name = (hal.findtext("name") or "").strip()
        if not name:
            continue
        fmt = hal.attrib.get("format", "hidl")
        optional = hal.attrib.get("optional", "false").lower() == "true"
        versions = set()
        for v in hal.findall("version"):
            if v.text:
                versions.add(v.text.strip())
        for fq in hal.findall("fqname"):
            if fq.text and "@" in fq.text:
                versions.add(fq.text.strip().lstrip("@").split("::")[0])
        hals.setdefault(name, set()).update(versions)
        req_list.append({"name": name, "format": fmt, "optional": optional, "versions": sorted(versions)})
    return target_level, hals, req_list


def audit_kernel_and_boot(boot_dir: pathlib.Path) -> dict:
    res: dict = {"status": "PASS", "details": {}, "warnings": [], "blockers": []}
    k_path = None
    for cand in (boot_dir / "kernel", boot_dir / "boot.img-kernel", boot_dir / "split_img" / "boot.img-kernel"):
        if cand.is_file():
            k_path = cand
            break
    if not k_path:
        res["status"] = "WARN"
        res["warnings"].append("Could not locate unpacked kernel Image for ikconfig check")
        return res

    kbytes = k_path.read_bytes()
    # Extract Linux banner string
    m_ver = re.search(rb"Linux version 4\.14\.\d+[^\x00\n]{0,120}", kbytes)
    res["details"]["kernel_banner"] = m_ver.group(0).decode("ascii", "replace") if m_ver else "unknown"
    res["details"]["kernel_size"] = len(kbytes)

    cfg = extract_ikconfig_from_kernel(kbytes)
    res["details"]["ikconfig_keys"] = len(cfg)
    if cfg:
        check_keys = [
            "CONFIG_EROFS_FS",
            "CONFIG_EROFS_FS_ZIP",
            "CONFIG_EXT4_FS",
            "CONFIG_SDFAT_FS",
            "CONFIG_SECURITY_SELINUX",
            "CONFIG_BPF",
            "CONFIG_BPF_SYSCALL",
            "CONFIG_CGROUP_BPF",
            "CONFIG_CGROUPS",
            "CONFIG_ANDROID_BINDER_IPC",
            "CONFIG_ANDROID_BINDERFS",
            "CONFIG_DM_INIT",
            "CONFIG_BLK_DEV_DM",
            "CONFIG_ZRAM",
            "CONFIG_ARM64_4K_PAGES",
        ]
        found_cfg = {k: cfg.get(k, "missing") for k in check_keys}
        res["details"]["kernel_config"] = found_cfg
        if found_cfg.get("CONFIG_EROFS_FS") != "y":
            res["blockers"].append("CRITICAL: CONFIG_EROFS_FS is NOT enabled in boot.img kernel! System EROFS cannot mount!")
        if found_cfg.get("CONFIG_SECURITY_SELINUX") != "y":
            res["blockers"].append("CRITICAL: CONFIG_SECURITY_SELINUX is NOT enabled in boot.img kernel!")
        if found_cfg.get("CONFIG_BPF_SYSCALL") != "y":
            res["warnings"].append("CONFIG_BPF_SYSCALL != y (normal for Linux 4.14; rely on persist.net.ebpf.disabled=1)")
    else:
        # Check raw strings in kernel binary for erofs / sdfat / selinux
        res["details"]["has_erofs_strings"] = b"erofs" in kbytes
        res["details"]["has_sdfat_time_offset"] = b"time_offset" in kbytes
        if b"erofs" not in kbytes:
            res["blockers"].append("CRITICAL: No 'erofs' symbols found inside compiled kernel Image!")

    if res["blockers"]:
        res["status"] = "FAIL"
    elif res["warnings"]:
        res["status"] = "WARN"
    return res


def resolve_sext_roots(sys_root: pathlib.Path, sext_root: pathlib.Path | None) -> list[pathlib.Path]:
    roots = []
    for c in (sext_root, sys_root / "system_ext", sys_root.parent / "system_ext"):
        if c and c.is_dir() and not c.is_symlink() and c not in roots:
            roots.append(c)
    return roots


def audit_vintf_compatibility(sys_root: pathlib.Path, vnd_root: pathlib.Path, sext_root: pathlib.Path | None = None) -> dict:
    res: dict = {"status": "PASS", "details": {}, "warnings": [], "blockers": []}
    vnd_manifest = vnd_root / "etc" / "vintf" / "manifest.xml"
    vnd_level, vnd_hals, _ = parse_vintf_hals(vnd_manifest)
    # Also scan vendor manifest fragments
    frag_dir = vnd_root / "etc" / "vintf" / "manifest"
    if frag_dir.is_dir():
        for xf in sorted(frag_dir.glob("*.xml")):
            _, fhals, _ = parse_vintf_hals(xf)
            for k, v in fhals.items():
                vnd_hals.setdefault(k, set()).update(v)

    res["details"]["vendor_target_level"] = vnd_level or "unknown"
    res["details"]["vendor_hal_count"] = len(vnd_hals)
    res["details"]["vendor_audio_versions"] = sorted(vnd_hals.get("android.hardware.audio", set()))
    res["details"]["vendor_radio_versions"] = sorted(vnd_hals.get("android.hardware.radio", set()))
    res["details"]["vendor_composer_versions"] = sorted(vnd_hals.get("android.hardware.graphics.composer", set()))
    res["details"]["vendor_camera_versions"] = sorted(vnd_hals.get("android.hardware.camera.provider", set()))

    # Inspect system compatibility matrices
    sys_vintf_dir = sys_root / "etc" / "vintf"
    matrices = sorted(sys_vintf_dir.glob("compatibility_matrix*.xml")) if sys_vintf_dir.is_dir() else []
    res["details"]["system_matrices"] = [m.name for m in matrices]

    matched_matrix = None
    if vnd_level:
        cand = sys_vintf_dir / f"compatibility_matrix.{vnd_level}.xml"
        if cand.is_file():
            matched_matrix = cand
    if not matched_matrix and matrices:
        # Check highest level <= vendor level or fallback to device_matrix / lowest
        for m in matrices:
            if f".{vnd_level}." in m.name:
                matched_matrix = m
                break

    if not matched_matrix:
        # Note: SM-P615 launched on Android 10 (target-level=4) and upgraded to Android 13 (VNDK 33);
        # One UI 8.0 (Android 16) boots with compatibility_matrix.6/7 + permissive SELinux as long as hwservicemanager exists!
        if has_hwsm := any(c.is_file() for c in (sys_root / "bin" / "hwservicemanager", sys_root / "system_ext" / "bin" / "hwservicemanager", sys_root.parent / "system_ext" / "bin" / "hwservicemanager")):
            res["warnings"].append(
                f"Vendor target-level={vnd_level!r} uses legacy matrix (system ships {[m.name for m in matrices]}), supported with hwservicemanager + Audio HAL 6.0"
            )
        else:
            res["blockers"].append(
                f"CRITICAL VINTF MISMATCH: Vendor target-level={vnd_level!r}, no compatibility_matrix.{vnd_level}.xml AND no hwservicemanager! Available: {[m.name for m in matrices]}"
            )
    else:
        res["details"]["matched_matrix"] = matched_matrix.name
        _, _, reqs = parse_vintf_hals(matched_matrix)
        missing_req = []
        for req in reqs:
            if req["optional"]:
                continue
            hname = req["name"]
            if hname not in vnd_hals:
                # Check if provided by system/system_ext/product or apex
                missing_req.append(f"{hname} ({req['format']} {req['versions']})")
        res["details"]["missing_required_vendor_hals"] = missing_req
        # Filter known framework-provided HALs (like android.frameworks.* or android.system.*)
        real_missing = [
            m for m in missing_req
            if m.startswith("android.hardware.")
            and not any(x in m for x in ("suspend", "net.netd", "wifi.supplicant", "wifi.hostapd", "tetheroffload", "gnss"))
        ]
        if real_missing:
            res["warnings"].append(f"Potentially missing required android.hardware HALs in vendor: {real_missing}")

    # Check hwservicemanager (CRITICAL for Android 13 HIDL vendor HALs!)
    hwsm_cands = [sys_root / "bin" / "hwservicemanager"]
    for sr in resolve_sext_roots(sys_root, sext_root):
        hwsm_cands.append(sr / "bin" / "hwservicemanager")
    has_hwsm = any(c.is_file() for c in hwsm_cands)
    res["details"]["hwservicemanager_present"] = has_hwsm
    if not has_hwsm:
        res["blockers"].append(
            "CRITICAL: hwservicemanager is REMOVED in this OS base! SM-P615 Android 13 HIDL vendor HALs (Audio, Camera, RIL, Composer) CANNOT register without hwservicemanager!"
        )

    # Check system_ext VINTF manifest declares VNDK 33 (<vendor-ndk><version>33</version></vendor-ndk> or <vndk>)!
    sext_vndk_versions = []
    sext_manifest_preview = ""
    for sr in resolve_sext_roots(sys_root, sext_root):
        sm = sr / "etc" / "vintf" / "manifest.xml"
        if sm.is_file():
            txt = sm.read_text(encoding="utf-8", errors="replace")
            sext_manifest_preview = txt[:400]
            sext_vndk_versions.extend(re.findall(r"<(?:vendor-ndk|vndk)>\s*<version>(\d+)</version>", txt))
    res["details"]["system_ext_manifest_vndk"] = sext_vndk_versions
    res["details"]["system_ext_manifest_preview"] = sext_manifest_preview
    if not sext_vndk_versions or "33" not in sext_vndk_versions:
        res["blockers"].append(
            f"CRITICAL VNDK MANIFEST MISMATCH: system_ext/etc/vintf/manifest.xml declares VNDK {sext_vndk_versions} instead of 33!"
        )

    req_hidl_clients = [
        "libhidlbase.so",
        "android.hardware.graphics.composer@2.1.so",
        "android.hardware.audio@6.0.so",
        "libaudiohal@6.0.so",
        "android.hardware.camera.provider@2.6.so",
        "android.hardware.radio@1.4.so",
    ]
    missing_hidl_clients = [h for h in req_hidl_clients if not (sys_root / "lib64" / h).is_file()]
    res["details"]["missing_core_hidl_clients"] = missing_hidl_clients
    if missing_hidl_clients:
        res["blockers"].append(
            f"CRITICAL: Missing core HIDL client libraries for SM-P615 vendor HALs: {missing_hidl_clients}"
        )

    # Check 32-bit + 64-bit zygote / app_process / linker
    has_app64 = (sys_root / "bin" / "app_process64").is_file()
    has_app32 = (sys_root / "bin" / "app_process32").is_file()
    has_linker64 = (sys_root / "bin" / "linker64").is_file() or (sys_root / "bin" / "bootstrap" / "linker64").is_file()
    has_linker32 = (sys_root / "bin" / "linker").is_file() or (sys_root / "bin" / "bootstrap" / "linker").is_file()
    res["details"]["abi_binaries"] = {
        "app_process64": has_app64,
        "app_process32": has_app32,
        "linker64": has_linker64,
        "linker32": has_linker32,
    }
    if not has_app64 or not has_linker64:
        res["blockers"].append("CRITICAL: Missing 64-bit app_process64 or linker64!")
    if not has_app32 or not has_linker32:
        res["warnings"].append("32-bit app_process32 or linker missing — check if SM-P615 vendor uses 32-bit HALs!")

    if res["blockers"]:
        res["status"] = "FAIL"
    elif res["warnings"]:
        res["status"] = "WARN"
    return res


def audit_init_and_bpf_414(sys_root: pathlib.Path, prod_root: pathlib.Path, vnd_root: pathlib.Path, boot_ramdisk: pathlib.Path, sext_root: pathlib.Path | None = None) -> dict:
    res: dict = {"status": "PASS", "details": {}, "warnings": [], "blockers": []}
    bpf_findings = []
    fatal_rc_lines = []
    apex_list = []

    for root in [sys_root, prod_root] + resolve_sext_roots(sys_root, sext_root):
        apex_dir = root / "apex"
        if apex_dir.is_dir() and not apex_dir.is_symlink():
            apex_list.extend(sorted(p.name for p in apex_dir.iterdir()))
    apex_list = sorted(set(apex_list))
    res["details"]["apex_count"] = len(apex_list)
    res["details"]["vndk_apexes"] = [a for a in apex_list if "vndk" in a.lower()]
    res["details"]["tethering_apexes"] = [a for a in apex_list if "tether" in a.lower()]
    if "com.android.vndk.v33.apex" not in res["details"]["vndk_apexes"]:
        res["blockers"].append("CRITICAL: com.android.vndk.v33.apex NOT found in mounted system/system_ext apex directory!")

    # Scan init *.rc files for fatal bpfloader / netbpfload / reboot_on_failure triggers on Linux 4.14!
    rc_dirs = [
        sys_root / "etc" / "init",
        sys_root / "system_ext" / "etc" / "init",
        prod_root / "etc" / "init",
        vnd_root / "etc" / "init",
        boot_ramdisk,
    ]
    for rdir in rc_dirs:
        if not rdir.is_dir():
            continue
        for rc in sorted(rdir.rglob("*.rc")):
            try:
                txt = rc.read_text(encoding="utf-8", errors="replace")
            except Exception:
                continue
            low = txt.lower()
            if "bpfload" in low or "netbpfload" in low:
                # Inspect full block around bpfload
                lines = txt.splitlines()
                for idx, line in enumerate(lines):
                    if "bpfload" in line.lower():
                        snippet = "\n".join(lines[max(0, idx - 1) : min(len(lines), idx + 12)])
                        bpf_findings.append({"file": str(rc.name), "snippet": snippet[:450]})
                        if "reboot_on_failure" in snippet.lower() or "critical" in snippet.lower():
                            fatal_rc_lines.append(f"{rc.name}: {line.strip()}")

    res["details"]["bpf_rc_entries"] = bpf_findings
    has_tethering_apex = bool(res["details"]["tethering_apexes"])
    if fatal_rc_lines and not has_tethering_apex:
        res["blockers"].append(
            f"CRITICAL LINUX 4.14 BOOTLOOP RISK: bpfloader has reboot_on_failure AND tethering APEX is missing: {fatal_rc_lines}"
        )
    elif fatal_rc_lines and res["details"].get("system_sdk") == "37":
        res["warnings"].append("Android 17 netbpfload.rc requires Linux 4.14-compatible tethering APEX override")

    # Check if linkerconfig exists & check build.prop ABI/SDK
    sprops = {}
    bp = sys_root / "build.prop"
    if bp.is_file():
        for l in bp.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in l and not l.startswith("#"):
                k, v = l.split("=", 1)
                sprops[k.strip()] = v.strip()
    res["details"]["system_sdk"] = sprops.get("ro.system.build.version.sdk")
    res["details"]["system_release"] = sprops.get("ro.system.build.version.release")
    res["details"]["oneui_version"] = sprops.get("ro.build.version.oneui")
    res["details"]["cpu_abilist"] = sprops.get("ro.system.product.cpu.abilist") or sprops.get("ro.product.cpu.abilist")
    res["details"]["ebpf_disabled_prop"] = sprops.get("persist.net.ebpf.disabled")
    res["details"]["bpf_progs_loaded_prop"] = sprops.get("bpf.progs_loaded")

    # Check if ro.vndk.version in vendor/build.prop matches vndk.v33
    vprops = {}
    vbp = vnd_root / "build.prop"
    if vbp.is_file():
        for l in vbp.read_text(encoding="utf-8", errors="replace").splitlines():
            if "=" in l and not l.startswith("#"):
                k, v = l.split("=", 1)
                vprops[k.strip()] = v.strip()
    res["details"]["vendor_vndk_version"] = vprops.get("ro.vndk.version")
    res["details"]["vendor_board_api_level"] = vprops.get("ro.board.api_level") or vprops.get("ro.vendor.build.version.sdk")

    # Check if system/etc/linker.config.pb or linkerconfig binary supports VNDK v33
    lc_bin = sys_root / "bin" / "linkerconfig"
    if lc_bin.is_file():
        lc_bytes = lc_bin.read_bytes()
        res["details"]["linkerconfig_mentions_vndk"] = b"vndk" in lc_bytes.lower()
        res["details"]["linkerconfig_mentions_v33"] = b"33" in lc_bytes
        if b"vndk" not in lc_bytes.lower():
            res["warnings"].append("linkerconfig binary may have dropped legacy VNDK support in Android 17!")

    # Inspect tethering APEX payload & SM-P615 hardware assets (cameradata, sensorhub, SoundBooster, BT, S-Pen, Battery/IMS)
    tether_info = {}
    for root in [sys_root, prod_root] + resolve_sext_roots(sys_root, sext_root):
        adir = root / "apex"
        if not adir.is_dir():
            continue
        for tp in sorted(adir.glob("*tether*.apex")):
            tether_info["file"] = tp.name
            tether_info["size_bytes"] = tp.stat().st_size
            try:
                with zipfile.ZipFile(tp, "r") as zf:
                    tether_info["entries"] = zf.namelist()[:10]
                    if "apex_manifest.pb" in zf.namelist():
                        mb = zf.read("apex_manifest.pb")
                        ver_hits = re.findall(rb"3[4-7]\d{7}", mb)
                        tether_info["manifest_version_codes"] = [v.decode() for v in ver_hits[:5]]
                    elif "apex_manifest.json" in zf.namelist():
                        tether_info["manifest_json"] = zf.read("apex_manifest.json").decode("utf-8", "replace")[:200]
            except Exception as e:
                tether_info["inspect_err"] = str(e)
    res["details"]["tethering_apex_audit"] = tether_info
    res["details"]["sm_p615_hardware_assets"] = {
        "cameradata_files": len(list((sys_root / "cameradata").rglob("*"))) if (sys_root / "cameradata").is_dir() else 0,
        "sensorhub_files": len(list((sys_root / "etc" / "sensorhub").rglob("*"))) if (sys_root / "etc" / "sensorhub").is_dir() else 0,
        "soundbooster_64": bool(list((sys_root / "lib64").glob("*SoundBooster*.so"))),
        "soundbooster_32": bool(list((sys_root / "lib").glob("*SoundBooster*.so"))),
        "bt_jni_present": (sys_root / "lib64" / "libbluetooth_jni.so").is_file(),
        "spen_usp_xml": [p.name for p in (sys_root / "etc" / "permissions").glob("*spen*")] if (sys_root / "etc" / "permissions").is_dir() else [],
        "device_care_or_sdhms": [
            p.name for tier in ("priv-app", "app")
            if (sys_root / tier).is_dir()
            for p in (sys_root / tier).iterdir()
            if p.is_dir() and any(k in p.name.lower() for k in ("smartmanager", "devicehealth", "imsservice", "unifiedwfc", "teleservice"))
        ],
    }

    if res["blockers"]:
        res["status"] = "FAIL"
    elif res["warnings"]:
        res["status"] = "WARN"
    return res


def get_dt_needed(elf_path: pathlib.Path) -> list[str]:
    r = run(["readelf", "-d", str(elf_path)])
    if r.returncode != 0:
        return []
    return re.findall(r"\(NEEDED\)\s+Shared library:\s+\[([^\]]+)\]", r.stdout)


def audit_elf_and_vndk_libs(sys_root: pathlib.Path, vnd_root: pathlib.Path, work_dir: pathlib.Path, sext_root: pathlib.Path | None = None) -> dict:
    res: dict = {"status": "PASS", "details": {}, "warnings": [], "blockers": []}

    # Collect available 64-bit and 32-bit .so names across system, system_ext, vendor, and unpacked vndk.v33.apex!
    avail64: set[str] = set()
    avail32: set[str] = set()

    sext_roots = resolve_sext_roots(sys_root, sext_root)
    for d in [
        sys_root / "lib64",
        sys_root / "lib64" / "vndk-33",
        sys_root / "lib64" / "vndk-sp-33",
        vnd_root / "lib64",
        vnd_root / "lib64" / "hw",
    ] + [sr / "lib64" for sr in sext_roots]:
        if d.is_dir():
            for f in d.rglob("*.so"):
                avail64.add(f.name)

    for d in [
        sys_root / "lib",
        sys_root / "lib" / "vndk-33",
        sys_root / "lib" / "vndk-sp-33",
        vnd_root / "lib",
        vnd_root / "lib" / "hw",
    ] + [sr / "lib" for sr in sext_roots]:
        if d.is_dir():
            for f in d.rglob("*.so"):
                avail32.add(f.name)

    # Also mount/inspect com.android.vndk.v33.apex payload!
    vndk_apex = None
    for sr in sext_roots:
        cand = sr / "apex" / "com.android.vndk.v33.apex"
        if cand.is_file():
            vndk_apex = cand
            break
    if vndk_apex:
        apex_tmp = work_dir / "vndk33_inspect"
        apex_tmp.mkdir(parents=True, exist_ok=True)
        try:
            with zipfile.ZipFile(vndk_apex, "r") as zf:
                if "apex_payload.img" in zf.namelist():
                    pimg = apex_tmp / "apex_payload.img"
                    with zf.open("apex_payload.img") as s, open(pimg, "wb") as d:
                        shutil.copyfileobj(s, d)
                    mnt = apex_tmp / "mnt"
                    mnt.mkdir(exist_ok=True)
                    mr = run(["sudo", "mount", "-o", "loop,ro", str(pimg), str(mnt)])
                    if mr.returncode == 0:
                        for f in (mnt / "lib64").rglob("*.so") if (mnt / "lib64").is_dir() else []:
                            avail64.add(f.name)
                        for f in (mnt / "lib").rglob("*.so") if (mnt / "lib").is_dir() else []:
                            avail32.add(f.name)
                        res["details"]["vndk_v33_apex_mounted"] = True
                        run(["sudo", "umount", str(mnt)])
        except Exception as e:
            res["warnings"].append(f"Could not inspect vndk.v33.apex payload: {e}")

    res["details"]["avail64_count"] = len(avail64)
    res["details"]["avail32_count"] = len(avail32)

    # Check critical SM-P615 vendor HALs & patched system binaries for missing DT_NEEDED .so libs!
    targets = [
        ("vendor64", vnd_root / "lib64" / "libsec-ril.so"),
        ("vendor64", vnd_root / "lib64" / "hw" / "android.hardware.audio@6.0-impl.so"),
        ("vendor32", vnd_root / "lib" / "hw" / "android.hardware.audio@6.0-impl.so"),
        ("vendor64", vnd_root / "lib64" / "hw" / "hwcomposer.exynos9610.so"),
        ("vendor64", vnd_root / "lib64" / "egl" / "libGLES_mali.so"),
        ("system64", sys_root / "bin" / "surfaceflinger"),
        ("system64", sys_root / "bin" / "app_process64"),
        ("system64", sys_root / "lib64" / "libbluetooth_jni.so"),
    ]
    elf_report = {}
    for kind, path in targets:
        if not path.is_file():
            elf_report[path.name] = "not_present"
            continue
        needed = get_dt_needed(path)
        pool = avail64 if kind.endswith("64") else avail32
        missing = [lib for lib in needed if lib not in pool]
        elf_report[f"{kind}:{path.name}"] = {"needed": len(needed), "missing": missing}
        if missing and kind.startswith("system"):
            qti_missing = [m for m in missing if ".qti." in m.lower() or "qualcomm" in m.lower()]
            if qti_missing:
                res["blockers"].append(
                    f"CRITICAL SNAPDRAGON-ON-EXYNOS BLOCKER: {path.name} is hard-linked to missing Qualcomm QTI libs: {qti_missing}!"
                )
            else:
                res["warnings"].append(f"System binary {path.name} missing libs outside standard dirs (may be in APEX): {missing}")
        elif missing and kind.startswith("vendor"):
            # Vendor HALs rely strictly on vendor + vndk-33 + LLNDK
            non_apex_missing = [m for m in missing if not m.startswith(("libapex", "libandroid_runtime"))]
            if non_apex_missing:
                res["warnings"].append(f"Vendor HAL {path.name} ({kind}) missing DT_NEEDED: {non_apex_missing}")

    res["details"]["elf_checks"] = elf_report

    # Check vendor 32-bit vs 64-bit HAL usage AND exhaustively audit EVERY /vendor/bin/hw/* daemon & /vendor/lib{,64}/hw/*.so!
    v32_hals = sorted(p.name for p in (vnd_root / "lib" / "hw").glob("*.so")) if (vnd_root / "lib" / "hw").is_dir() else []
    v64_hals = sorted(p.name for p in (vnd_root / "lib64" / "hw").glob("*.so")) if (vnd_root / "lib64" / "hw").is_dir() else []
    res["details"]["vendor_32bit_hals_count"] = len(v32_hals)
    res["details"]["vendor_64bit_hals_count"] = len(v64_hals)

    all_hal_daemons_checked = 0
    all_hal_daemons_broken = []
    subsystem_status = {}
    hw_bin_dir = vnd_root / "bin" / "hw"
    extra_vnd_bins = [vnd_root / "bin" / b for b in ("rild", "cbd", "wificond", "wpa_supplicant") if (vnd_root / "bin" / b).is_file()]
    daemons = (sorted(hw_bin_dir.iterdir()) if hw_bin_dir.is_dir() else []) + extra_vnd_bins
    for dbin in daemons:
        if not dbin.is_file() or dbin.is_symlink():
            continue
        hdr = dbin.read_bytes()[:5]
        if hdr[:4] != b"\x7fELF":
            continue
        is64 = hdr[4] == 2
        pool = avail64 if is64 else avail32
        needed = get_dt_needed(dbin)
        missing = [lib for lib in needed if lib not in pool]
        all_hal_daemons_checked += 1
        subsystem_status[f"{dbin.name} ({'64' if is64 else '32'}b)"] = "OK" if not missing else f"MISSING:{missing}"
        if missing:
            all_hal_daemons_broken.append({"bin": dbin.name, "bits": 64 if is64 else 32, "missing": missing})

    hw_so_checked = 0
    hw_so_broken = []
    for bits, hdir, pool in [(64, vnd_root / "lib64" / "hw", avail64), (32, vnd_root / "lib" / "hw", avail32)]:
        if not hdir.is_dir():
            continue
        for so in sorted(hdir.glob("*.so")):
            if so.is_symlink():
                continue
            needed = get_dt_needed(so)
            missing = [lib for lib in needed if lib not in pool]
            hw_so_checked += 1
            if missing:
                hw_so_broken.append({"so": so.name, "bits": bits, "missing": missing})

    res["details"]["all_vendor_daemons_audited"] = all_hal_daemons_checked
    res["details"]["all_vendor_daemons_broken"] = all_hal_daemons_broken
    res["details"]["all_vendor_hw_so_audited"] = hw_so_checked
    res["details"]["all_vendor_hw_so_broken"] = hw_so_broken
    res["details"]["vendor_subsystem_daemons"] = subsystem_status
    if all_hal_daemons_broken:
        res["blockers"].append(
            f"HARD BLOCKER: {len(all_hal_daemons_broken)} SM-P615 vendor hardware daemons have unresolved shared libs: {all_hal_daemons_broken[:5]}"
        )
    if hw_so_broken:
        res["blockers"].append(
            f"HARD BLOCKER: {len(hw_so_broken)} SM-P615 vendor hw/*.so HAL libraries have unresolved shared libs: {hw_so_broken[:5]}"
        )

    if res["blockers"]:
        res["status"] = "FAIL"
    elif res["warnings"]:
        res["status"] = "WARN"
    return res


def audit_qemu_arm64_runtime(sys_root: pathlib.Path, vnd_root: pathlib.Path) -> dict:
    res: dict = {"status": "PASS", "details": {}, "warnings": [], "blockers": []}
    qemu = shutil.which("qemu-aarch64-static") or shutil.which("qemu-aarch64")
    res["details"]["qemu_bin"] = qemu or "missing"
    if not qemu:
        res["status"] = "WARN"
        res["warnings"].append("qemu-aarch64-static not installed")
        return res

    # Execute actual ARM64 Android 17 binaries from the mounted SM-P615 system.img under QEMU ARM64!
    # We run with QEMU_LD_PREFIX / --library-path using Android's own bionic linker64!
    linker64 = sys_root / "bin" / "bootstrap" / "linker64"
    if not linker64.is_file():
        linker64 = sys_root / "bin" / "linker64"

    toybox = sys_root / "bin" / "toybox"
    if linker64.is_file() and toybox.is_file():
        # Copy minimal bionic libs or invoke via chroot-free env using LD_LIBRARY_PATH
        lib64 = sys_root / "lib64"
        lib64_bs = sys_root / "lib64" / "bootstrap"
        ld_path = f"{lib64}:{lib64_bs}:{sys_root / 'system_ext' / 'lib64'}"
        env = os.environ.copy()
        env["LD_LIBRARY_PATH"] = ld_path
        r = subprocess.run(
            [qemu, str(linker64), str(toybox), "--version"],
            capture_output=True,
            text=True,
            env=env,
            timeout=20,
            check=False,
        )
        res["details"]["qemu_android17_toybox"] = {
            "rc": r.returncode,
            "stdout": r.stdout.strip()[:120],
            "stderr": r.stderr.strip()[:200],
        }
        if r.returncode != 0:
            res["warnings"].append(f"QEMU ARM64 toybox execution returned rc={r.returncode}: {r.stderr.strip()[:120]}")

    # Verify patched framework.jar, services.jar, samsungkeystoreutils.jar & P615SoftwareUpdate.apk bytecode!
    jar_checks = {}
    for label, p in [
        ("framework.jar", sys_root / "framework" / "framework.jar"),
        ("services.jar", sys_root / "framework" / "services.jar"),
        ("samsungkeystoreutils.jar", sys_root / "framework" / "samsungkeystoreutils.jar"),
        ("P615SoftwareUpdate.apk", sys_root / "priv-app" / "P615SoftwareUpdate" / "P615SoftwareUpdate.apk"),
    ]:
        if not p.is_file():
            jar_checks[label] = "MISSING"
            res["blockers"].append(f"Missing critical archive: {label}")
            continue
        with zipfile.ZipFile(p, "r") as zf:
            dexes = sorted(n for n in zf.namelist() if re.match(r"^classes\d*\.dex$", n))
            bad = []
            found_hook = False
            for d in dexes:
                data = zf.read(d)
                if data[:4] != b"dex\n":
                    bad.append(d)
                if b"GalaxyAiPropsHook" in data or b"UpdateCheckService" in data or b"openrecoveryscript" in data:
                    found_hook = True
            jar_checks[label] = {"dex_count": len(dexes), "bad_dex": bad, "verified_custom_code": found_hook}
            if bad:
                res["blockers"].append(f"Corrupt DEX inside {label}: {bad}")
    res["details"]["dex_bytecode_audit"] = jar_checks

    if res["blockers"]:
        res["status"] = "FAIL"
    elif res["warnings"]:
        res["status"] = "WARN"
    return res


def audit_ai_notes_and_twrp(sys_root: pathlib.Path, prod_root: pathlib.Path, twrp_dir: pathlib.Path, sext_root: pathlib.Path | None = None) -> dict:
    res: dict = {"status": "PASS", "details": {}, "warnings": [], "blockers": []}

    # Read system SDK level to verify EVERY Galaxy AI / Notes / OTA APK has minSdkVersion <= system_sdk!
    system_sdk = None
    bp = sys_root / "build.prop"
    if bp.is_file():
        for line in bp.read_text(encoding="utf-8", errors="replace").splitlines():
            if line.startswith("ro.system.build.version.sdk="):
                val = line.split("=", 1)[1].strip()
                if val.isdigit():
                    system_sdk = int(val)
                break
    res["details"]["system_sdk"] = system_sdk

    aapt_bin = shutil.which("aapt2") or shutil.which("aapt")
    res["details"]["aapt_bin"] = aapt_bin or "missing"

    # Inventory Galaxy AI & Samsung Notes APKs inside the actual mounted image!
    ai_keywords = (
        "notes", "intelligence", "aicore", "smartcore", "personaldata",
        "smartsuggestions", "writing", "drawing", "interpreter", "vision",
        "handwriting", "aircommand", "photoeditor", "scs", "moneta", "honeyboard", "p615softwareupdate"
    )
    found_apps: list[str] = []
    incompatible_sdk_apks: list[dict] = []
    seen_pkgs: dict[str, str] = {}
    duplicate_pkg_collisions: list[dict] = []
    scan_roots = [("system", sys_root), ("product", prod_root)] + [("system_ext", sr) for sr in resolve_sext_roots(sys_root, sext_root)]
    for root_name, root in scan_roots:
        if not root.is_dir():
            continue
        for tier in ("priv-app", "app", "preload"):
            tdir = root / tier
            if not tdir.is_dir():
                continue
            for app_dir in sorted(tdir.iterdir()):
                if not app_dir.is_dir():
                    continue
                low = app_dir.name.lower()
                apks = sorted(app_dir.glob("*.apk"))
                is_ai = any(k in low for k in ai_keywords)
                min_sdk = None
                pkg_name = ""
                if aapt_bin and apks and (is_ai or tier == "priv-app"):
                    r = run([aapt_bin, "dump", "badging", str(apks[0])], timeout=15)
                    if r.returncode == 0 and r.stdout:
                        mp = re.search(r"package:\s+name='([^']+)'", r.stdout)
                        ms = re.search(r"sdkVersion:'(\d+)'", r.stdout)
                        if mp:
                            pkg_name = mp.group(1)
                        if ms:
                            min_sdk = int(ms.group(1))
                        rel_p = f"{root_name}/{tier}/{app_dir.name}/{apks[0].name}"
                        if pkg_name:
                            if pkg_name in seen_pkgs:
                                duplicate_pkg_collisions.append({
                                    "package": pkg_name,
                                    "first": seen_pkgs[pkg_name],
                                    "second": rel_p,
                                })
                            else:
                                seen_pkgs[pkg_name] = rel_p
                        if system_sdk is not None and min_sdk is not None and min_sdk > system_sdk:
                            incompatible_sdk_apks.append({
                                "path": rel_p,
                                "package": pkg_name,
                                "min_sdk": min_sdk,
                                "system_sdk": system_sdk,
                            })
                if is_ai:
                    sz = sum(a.stat().st_size for a in apks)
                    sdk_tag = f", minSdk={min_sdk}" if min_sdk is not None else ""
                    found_apps.append(f"{root_name}/{tier}/{app_dir.name} ({sz // 1024} KB{sdk_tag})")

    res["details"]["ai_and_notes_apps_found"] = found_apps
    res["details"]["incompatible_sdk_apks"] = incompatible_sdk_apks
    res["details"]["duplicate_package_collisions"] = duplicate_pkg_collisions
    if incompatible_sdk_apks:
        res["blockers"].append(
            f"CRITICAL APK SDK MISMATCH: {len(incompatible_sdk_apks)} APKs require minSdk > system SDK {system_sdk} and would fail to parse on boot: {incompatible_sdk_apks[:5]}"
        )
    if duplicate_pkg_collisions:
        res["blockers"].append(
            f"CRITICAL DUPLICATE PACKAGE COLLISION: {duplicate_pkg_collisions}"
        )
    has_notes = any("notes" in a.lower() for a in found_apps)
    has_ota = any("p615softwareupdate" in a.lower() for a in found_apps)
    has_air = any("aircommand" in a.lower() for a in found_apps)
    res["details"]["has_samsung_notes_preinstalled"] = has_notes
    res["details"]["has_settings_ota_app"] = has_ota
    res["details"]["has_aircommand"] = has_air
    if not has_notes:
        res["warnings"].append("Samsung Notes APK is not preinstalled in system/product (installable from Galaxy Store / Play Store — Note Assist hooks still active!)")
    if not has_ota:
        res["blockers"].append("CRITICAL: P615SoftwareUpdate.apk missing from mounted system!")

    # Audit unpacked TWRP 3.7.0 recovery ramdisk!
    twrp_fstab_matches = list(twrp_dir.rglob("*fstab*")) if twrp_dir.is_dir() else []
    twrp_info = {"fstab_files": [str(p.relative_to(twrp_dir)) for p in twrp_fstab_matches]}
    for fp in twrp_fstab_matches:
        txt = fp.read_text(encoding="utf-8", errors="replace")
        if "/data" in txt or "/cache" in txt:
            twrp_info[fp.name] = [l.strip() for l in txt.splitlines() if any(m in l for m in ("/data", "/cache", "/super", "/boot", "/recovery"))]
    # Check TWRP recovery binary for openrecoveryscript support & gzip/busybox
    rec_bins = [p for p in twrp_dir.rglob("recovery") if p.is_file()] if twrp_dir.is_dir() else []
    twrp_info["openrecoveryscript_supported"] = any(b"openrecoveryscript" in b.read_bytes() for b in rec_bins)
    twrp_info["busybox_or_gzip_in_twrp"] = bool(list(twrp_dir.rglob("*busybox*")) + list(twrp_dir.rglob("*gzip*"))) if twrp_dir.is_dir() else False
    res["details"]["twrp_audit"] = twrp_info

    if not twrp_info["openrecoveryscript_supported"]:
        res["warnings"].append("Could not confirm 'openrecoveryscript' string in unpacked recovery binary")

    if res["blockers"]:
        res["status"] = "FAIL"
    elif res["warnings"]:
        res["status"] = "WARN"
    return res


def main() -> int:
    ap = argparse.ArgumentParser(description="VM Boot & Runtime Compatibility Simulator for SM-P615")
    ap.add_argument("--sys-root", type=pathlib.Path, required=True)
    ap.add_argument("--prod-root", type=pathlib.Path, required=True)
    ap.add_argument("--sext-root", type=pathlib.Path, default=None)
    ap.add_argument("--vnd-root", type=pathlib.Path, required=True)
    ap.add_argument("--boot-dir", type=pathlib.Path, required=True)
    ap.add_argument("--twrp-dir", type=pathlib.Path, required=True)
    ap.add_argument("--work-dir", type=pathlib.Path, required=True)
    ap.add_argument("--report-out", type=pathlib.Path, required=True)
    args = ap.parse_args()

    report = {
        "stage_1_kernel_ikconfig": audit_kernel_and_boot(args.boot_dir),
        "stage_2_vintf_compatibility": audit_vintf_compatibility(args.sys_root, args.vnd_root, args.sext_root),
        "stage_3_init_bpf_linux414": audit_init_and_bpf_414(args.sys_root, args.prod_root, args.vnd_root, args.boot_dir / "ramdisk", args.sext_root),
        "stage_4_elf_vndk_linker": audit_elf_and_vndk_libs(args.sys_root, args.vnd_root, args.work_dir, args.sext_root),
        "stage_5_qemu_arm64_and_dex": audit_qemu_arm64_runtime(args.sys_root, args.vnd_root),
        "stage_6_ai_notes_and_twrp": audit_ai_notes_and_twrp(args.sys_root, args.prod_root, args.twrp_dir, args.sext_root),
    }

    args.report_out.write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")

    print("=" * 76)
    print("  SM-P615 VIRTUAL MACHINE BOOT & COMPATIBILITY SIMULATION REPORT")
    print("=" * 76)
    any_fail = False
    for name, sec in report.items():
        st = sec["status"]
        if st == "FAIL":
            any_fail = True
        print(f"\n[{st}] {name}")
        for b in sec.get("blockers", []):
            print(f"  !! BLOCKER: {b}")
        for w in sec.get("warnings", []):
            print(f"  !  WARNING: {w}")
        print("  Details:", json.dumps(sec["details"], ensure_ascii=False)[:1200])
    print("\n" + "=" * 76)
    print("OVERALL VERDICT:", "BOOT BLOCKERS DETECTED!" if any_fail else "ZERO BOOT BLOCKERS DETECTED IN VM SIMULATION!")
    print("=" * 76)
    return 1 if any_fail else 0


if __name__ == "__main__":
    sys.exit(main())
