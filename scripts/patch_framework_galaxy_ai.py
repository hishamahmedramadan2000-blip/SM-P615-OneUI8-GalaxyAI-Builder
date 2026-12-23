#!/usr/bin/env python3
"""
Method-boundary-safe Smali Patcher for SM-P615 One UI 8 + Galaxy AI & KnoxPatch.

1. Injects io.p615.galaxyai.GalaxyAiPropsHook into decompiled framework.jar:
   - Spoofs Build.MODEL / Build.DEVICE / Build.PRODUCT and SemSystemProperties model queries
     to "SM-X716B" (Galaxy Tab S9 5G — official S-Pen LTE/5G Flagship Tablet with full
     Note Assist, Writing Assist, Drawing Assist, Photo Assist) ONLY inside Samsung Notes
     and Galaxy AI / Cloud Intelligence processes.
   - Keeps authentic "SM-P615" ("gta4xl") for Camera, Telephony/RIL, IMS, and normal apps!
2. Hooks android/app/Instrumentation.smali & android/os/SemSystemProperties.smali cleanly.
3. Applies KnoxPatch integrity hooks in decompiled samsungkeystoreutils.jar & services.jar:
   - AttestParameterSpec->isVerifiableIntegrity()Z -> true
   - DarManagerService->checkDeviceIntegrity([Ljava/security/cert/Certificate;)Z -> true
   - DarManagerService->isDeviceRooted()Z -> false
   - DarManagerService->isKnoxKeyInstallable()Z -> true
"""

import argparse
import pathlib
import re
import sys
import zipfile

GALAXY_AI_PROPS_HOOK_SMALI = r""".class public final Lio/p615/galaxyai/GalaxyAiPropsHook;
.super Ljava/lang/Object;
.source "GalaxyAiPropsHook.java"

.field private static volatile sSpoofFlagshipTablet:Z

.method public constructor <init>()V
    .locals 0
    invoke-direct {p0}, Ljava/lang/Object;-><init>()V
    return-void
.end method

.method private static isGalaxyAiTargetPackage(Ljava/lang/String;)Z
    .locals 2

    const/4 v0, 0x0
    if-nez p0, :cond_0
    return v0

    :cond_0
    # Never spoof Camera, Phone/RIL, or IMS so SM-P615 hardware HALs stay 100% native
    const-string v1, "com.sec.android.app.camera"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_deny

    const-string v1, "com.android.phone"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_deny

    const-string v1, "com.sec.imsservice"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-eqz v1, :cond_check_ai

    :cond_deny
    return v0

    :cond_check_ai
    # Samsung Notes & Addons (Note Assist, Summarize, Auto-Format, Translate, Cover)
    const-string v1, "com.samsung.android.app.notes"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    # Samsung Intelligence / Galaxy AI Cloud & Core Services
    const-string v1, "com.samsung.android.intelligenceservice"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.aicore"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.ai"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.scs"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.moneta"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.settings.intelligence"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.google.android.aicore"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.smartcore"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.personaldatacore"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.smartsuggestions"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.writingtoolkit"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.drawing"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.honeyboard"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.app.interpreter"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.intellivoice"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.visionintelligence"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.bixby.vision"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.service.aircommand"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.app.smartcapture"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.sec.android.mimage.photoretouching"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.sec.android.app.sbrowser"
    invoke-virtual {p0, v1}, Ljava/lang/String;->startsWith(Ljava/lang/String;)Z
    move-result v1
    if-nez v1, :cond_allow

    const-string v1, "com.samsung.android.goodlock"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-eqz v1, :cond_return_false

    :cond_allow
    const/4 v0, 0x1
    return v0

    :cond_return_false
    return v0
.end method

.method private static setBuildField(Ljava/lang/String;Ljava/lang/Object;)V
    .locals 2

    :try_start_0
    const-class v0, Landroid/os/Build;
    invoke-virtual {v0, p0}, Ljava/lang/Class;->getDeclaredField(Ljava/lang/String;)Ljava/lang/reflect/Field;
    move-result-object v0
    const/4 v1, 0x1
    invoke-virtual {v0, v1}, Ljava/lang/reflect/Field;->setAccessible(Z)V
    const/4 v1, 0x0
    invoke-virtual {v0, v1, p1}, Ljava/lang/reflect/Field;->set(Ljava/lang/Object;Ljava/lang/Object;)V
    const/4 v1, 0x0
    invoke-virtual {v0, v1}, Ljava/lang/reflect/Field;->setAccessible(Z)V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0

    :catch_0
    move-exception v0
    return-void
.end method

.method public static init(Landroid/content/Context;)V
    .locals 2

    if-nez p0, :cond_0
    return-void

    :cond_0
    :try_start_0
    invoke-virtual {p0}, Landroid/content/Context;->getPackageName()Ljava/lang/String;
    move-result-object v0
    invoke-static {v0}, Lio/p615/galaxyai/GalaxyAiPropsHook;->isGalaxyAiTargetPackage(Ljava/lang/String;)Z
    move-result v1
    if-eqz v1, :cond_done

    const/4 v1, 0x1
    sput-boolean v1, Lio/p615/galaxyai/GalaxyAiPropsHook;->sSpoofFlagshipTablet:Z

    const-string v0, "MODEL"
    const-string v1, "SM-X716B"
    invoke-static {v0, v1}, Lio/p615/galaxyai/GalaxyAiPropsHook;->setBuildField(Ljava/lang/String;Ljava/lang/Object;)V

    const-string v0, "DEVICE"
    const-string v1, "gts9"
    invoke-static {v0, v1}, Lio/p615/galaxyai/GalaxyAiPropsHook;->setBuildField(Ljava/lang/String;Ljava/lang/Object;)V

    const-string v0, "PRODUCT"
    const-string v1, "gts9xxx"
    invoke-static {v0, v1}, Lio/p615/galaxyai/GalaxyAiPropsHook;->setBuildField(Ljava/lang/String;Ljava/lang/Object;)V
    :try_end_0
    .catch Ljava/lang/Exception; {:try_start_0 .. :try_end_0} :catch_0
    goto :cond_done

    :catch_0
    move-exception v0

    :cond_done
    return-void
.end method

.method public static onSystemPropertiesGet(Ljava/lang/String;)Ljava/lang/String;
    .locals 2

    const/4 v0, 0x0
    sget-boolean v1, Lio/p615/galaxyai/GalaxyAiPropsHook;->sSpoofFlagshipTablet:Z
    if-eqz v1, :cond_none
    if-nez p0, :cond_check

    :cond_none
    return-object v0

    :cond_check
    const-string v1, "ro.product.model"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_model

    const-string v1, "ro.product.system.model"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_model

    const-string v1, "ro.product.vendor.model"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_model

    const-string v1, "ro.product.odm.model"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_model

    const-string v1, "ro.boot.em.model"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-eqz v1, :cond_device_chk

    :cond_model
    const-string v0, "SM-X716B"
    return-object v0

    :cond_device_chk
    const-string v1, "ro.product.device"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-nez v1, :cond_dev

    const-string v1, "ro.product.system.device"
    invoke-virtual {p0, v1}, Ljava/lang/String;->equals(Ljava/lang/Object;)Z
    move-result v1
    if-eqz v1, :cond_none_end

    :cond_dev
    const-string v0, "gts9"
    return-object v0

    :cond_none_end
    return-object v0
.end method
"""


def find_smali_file(decompiled_dir: pathlib.Path, rel_suffix: str) -> pathlib.Path | None:
    rel_norm = rel_suffix.replace("\\", "/")
    for p in sorted(decompiled_dir.rglob(pathlib.Path(rel_norm).name)):
        if p.as_posix().endswith(rel_norm):
            return p
    return None


def replace_boolean_method_body(smali_text: str, method_sig_fragment: str, ret_true: bool) -> tuple[str, int]:
    """Replace any matching boolean-returning .method ... .end method body deterministically."""
    val = "0x1" if ret_true else "0x0"
    pattern = re.compile(
        r"(^\.method\b[^\n]*" + re.escape(method_sig_fragment) + r"[^\n]*\n)([\s\S]*?)(^\.end method\b)",
        re.MULTILINE,
    )

    def _repl(m: re.Match) -> str:
        header = m.group(1)
        footer = m.group(3)
        body = f"    .locals 1\n    const/4 v0, {val}\n    return v0\n"
        return header + body + footer

    return pattern.subn(_repl, smali_text)


def patch_framework_dir(fw_dir: pathlib.Path) -> dict:
    # 1. Place GalaxyAiPropsHook.smali in a dedicated smali_classes{N+1} folder
    #    so it NEVER overflows the 65,535 Dalvik method limit of an existing classesN.dex!
    smali_roots = sorted(
        [d for d in fw_dir.iterdir() if d.is_dir() and d.name.startswith("smali")],
        key=lambda d: (1 if d.name == "smali" else int(re.sub(r"\D", "", d.name) or "1")),
    )
    if not smali_roots:
        raise RuntimeError(f"No smali* directories found in {fw_dir}")

    last_idx = 1 if smali_roots[-1].name == "smali" else int(re.sub(r"\D", "", smali_roots[-1].name) or "1")
    new_smali_root = fw_dir / f"smali_classes{last_idx + 1}"
    hook_dst = new_smali_root / "io" / "p615" / "galaxyai" / "GalaxyAiPropsHook.smali"
    hook_dst.parent.mkdir(parents=True, exist_ok=True)
    hook_dst.write_text(GALAXY_AI_PROPS_HOOK_SMALI.lstrip(), encoding="utf-8")

    # 2. Hook android/app/Instrumentation.smali newApplication overloads (register-agnostic!)
    instr_file = find_smali_file(fw_dir, "android/app/Instrumentation.smali")
    instr_hooks = 0
    if instr_file:
        txt = instr_file.read_text(encoding="utf-8")
        if "GalaxyAiPropsHook" not in txt:
            txt, instr_hooks = re.subn(
                r"(invoke-virtual \{[vp]\d+, ([vp]\d+)\}, Landroid/app/Application;->attach\(Landroid/content/Context;\)V)",
                r"\1\n\n    invoke-static {\2}, Lio/p615/galaxyai/GalaxyAiPropsHook;->init(Landroid/content/Context;)V",
                txt,
            )
            instr_file.write_text(txt, encoding="utf-8")
        else:
            instr_hooks = 2

    # 3. Hook android/os/SemSystemProperties.smali get(String) and get(String, String)
    #    Safely inserts AFTER .locals and any .param / .prologue directives!
    sem_file = find_smali_file(fw_dir, "android/os/SemSystemProperties.smali")
    sem_hooks = 0
    if sem_file:
        txt = sem_file.read_text(encoding="utf-8")
        if "GalaxyAiPropsHook" not in txt:
            for sig in (
                "get(Ljava/lang/String;)Ljava/lang/String;",
                "get(Ljava/lang/String;Ljava/lang/String;)Ljava/lang/String;",
            ):
                pat = re.compile(
                    r"(^\.method\s+public\s+static\b[^\n]*"
                    + re.escape(sig)
                    + r"\n)"
                    + r"(\s*\.locals\s+)(\d+)(\n)"
                    + r"((?:\s*\.(?:param\b[^\n]*(?:\n[\s\S]*?\n\s*\.end param)?|prologue|line\b[^\n]*)\n|\s*\n)*)",
                    re.MULTILINE,
                )

                def _inject_sem(m: re.Match) -> str:
                    cur_locals = max(int(m.group(3)), 1)
                    snippet = (
                        f"{m.group(1)}{m.group(2)}{cur_locals}{m.group(4)}{m.group(5)}"
                        "    invoke-static {p0}, Lio/p615/galaxyai/GalaxyAiPropsHook;->onSystemPropertiesGet(Ljava/lang/String;)Ljava/lang/String;\n"
                        "    move-result-object v0\n"
                        "    if-eqz v0, :cond_p615_orig\n"
                        "    return-object v0\n"
                        "    :cond_p615_orig\n"
                    )
                    return snippet

                txt, n = pat.subn(_inject_sem, txt, count=1)
                sem_hooks += n
            sem_file.write_text(txt, encoding="utf-8")
        else:
            sem_hooks = 2

    return {
        "hook_smali": str(hook_dst),
        "instrumentation_hooks": instr_hooks,
        "sem_system_properties_hooks": sem_hooks,
    }


def patch_keystore_utils_dir(ks_dir: pathlib.Path) -> dict:
    attest_file = find_smali_file(ks_dir, "com/samsung/android/security/keystore/AttestParameterSpec.smali")
    patched = 0
    if attest_file:
        txt = attest_file.read_text(encoding="utf-8")
        txt, patched = replace_boolean_method_body(txt, "isVerifiableIntegrity()Z", True)
        attest_file.write_text(txt, encoding="utf-8")
    return {"attest_parameter_spec_patched": patched}


def patch_services_knox_dir(svc_dir: pathlib.Path) -> dict:
    dar_file = find_smali_file(svc_dir, "com/android/server/knox/dar/DarManagerService.smali")
    counts = {}
    if dar_file:
        txt = dar_file.read_text(encoding="utf-8")
        for sig, ret_val in (
            ("checkDeviceIntegrity([Ljava/security/cert/Certificate;)Z", True),
            ("isDeviceRooted()Z", False),
            ("isKnoxKeyInstallable()Z", True),
        ):
            txt, n = replace_boolean_method_body(txt, sig, ret_val)
            counts[sig] = n
        dar_file.write_text(txt, encoding="utf-8")
    return counts


def verify_jar_dex(jar_path: pathlib.Path) -> bool:
    if not jar_path.is_file() or jar_path.stat().st_size < 512:
        return False
    with zipfile.ZipFile(jar_path, "r") as zf:
        dex_entries = [n for n in zf.namelist() if re.match(r"^classes\d*\.dex$", n)]
        if not dex_entries:
            return False
        for d in dex_entries:
            head = zf.read(d)[:4]
            if head != b"dex\n":
                return False
    return True


def main() -> int:
    ap = argparse.ArgumentParser(description="Patch framework/services/keystore smali for Galaxy AI + KnoxPatch")
    ap.add_argument("--framework-dir", type=pathlib.Path, default=None)
    ap.add_argument("--keystore-dir", type=pathlib.Path, default=None)
    ap.add_argument("--services-dir", type=pathlib.Path, default=None)
    ap.add_argument("--verify-jar", type=pathlib.Path, action="append", default=[])
    args = ap.parse_args()

    if args.framework_dir and args.framework_dir.is_dir():
        res = patch_framework_dir(args.framework_dir)
        print(f"[OK] framework.jar smali patched: {res}")

    if args.keystore_dir and args.keystore_dir.is_dir():
        res = patch_keystore_utils_dir(args.keystore_dir)
        print(f"[OK] samsungkeystoreutils.jar smali patched: {res}")

    if args.services_dir and args.services_dir.is_dir():
        res = patch_services_knox_dir(args.services_dir)
        print(f"[OK] services.jar KnoxPatch smali patched: {res}")

    for jp in args.verify_jar:
        if not verify_jar_dex(jp):
            print(f"[FATAL] Invalid or missing classes*.dex in recompiled JAR: {jp}", file=sys.stderr)
            return 1
        print(f"[OK] Verified DEX bytecode header inside {jp}")

    return 0


if __name__ == "__main__":
    sys.exit(main())
