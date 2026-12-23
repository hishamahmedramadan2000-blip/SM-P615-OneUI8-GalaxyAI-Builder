#!/usr/bin/env bash
set -euo pipefail

# Clean SELinux CIL policies in One UI 8 target firmware for Linux 4.14.356 compatibility
# (removes unsupported Android 15/16 nlmsg extended permissions & heatmap_default rules)
# and stages CILs + SHA256 manifests for CI secilc compilation gate.

if [ "$#" -lt 2 ]; then
    echo "Usage: $0 <FIRM_DIR> <OUT_DIR>"
    exit 1
fi

FIRM_DIR="$(realpath "$1")"
OUT_DIR="$(realpath "$2")"
STAGE_DIR="${OUT_DIR}/p615_cil_stage"
rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR"

echo "=== Target ROM metadata ==="
grep -E '^(ro\.system\.build\.version\.sdk|ro\.build\.version\.oneui|ro\.build\.display\.id|ro\.system\.build\.id)=' \
    "${FIRM_DIR}/system/system/build.prop" 2>/dev/null || true

echo "=== Stripping Linux-4.14-incompatible SELinux CIL statements ==="
python3 - "$FIRM_DIR" <<'PYEOF'
import pathlib
import re
import sys

firm = pathlib.Path(sys.argv[1])
nlmsg_re = re.compile(r'^\((?:allowx|auditallowx|dontauditx|neverallowx)\b.*\(nlmsg\b')
policycap_re = re.compile(r'^\(policycap\s+"?([A-Za-z0-9_]+)"?\s*\)$')
# Exact SELinux policy capabilities supported by Linux 4.14 (policy v31) & Ubuntu 22.04 secilc
LINUX_414_POLICYCAPS = {
    "network_peer_controls",
    "open_perms",
    "extended_socket_class",
    "always_check_network",
    "cgroup_seclabel",
    "nnp_nosuid_transition",
}
total_heatmap = 0
total_nlmsg = 0
removed_policycaps = []

for cil in sorted(firm.rglob('*.cil')):
    try:
        lines = cil.read_text(encoding='utf-8', errors='replace').splitlines(keepends=True)
    except Exception:
        continue
    new_lines = []
    changed = False
    for line in lines:
        s = line.strip()
        if s.startswith(';;*'):
            new_lines.append(line)
            continue
        m_cap = policycap_re.match(s)
        if m_cap and m_cap.group(1) not in LINUX_414_POLICYCAPS:
            removed_policycaps.append(m_cap.group(1))
            changed = True
            continue
        if 'heatmap_default' in s:
            total_heatmap += 1
            changed = True
            continue
        if nlmsg_re.match(s):
            total_nlmsg += 1
            changed = True
            continue
        new_lines.append(line)
    if changed:
        cil.write_text(''.join(new_lines), encoding='utf-8')
        print(f"Cleaned {cil}")

print(
    f"Removed {total_heatmap} heatmap_default lines, {total_nlmsg} nlmsg xperm lines, "
    f"and {len(removed_policycaps)} unsupported policycaps ({sorted(set(removed_policycaps))})."
)
PYEOF

for rel in \
    "system/system/etc/selinux/plat_sepolicy.cil" \
    "system/system/etc/selinux/mapping/33.0.cil" \
    "system/system/etc/selinux/mapping/33.0.compat.cil" \
    "system/system_ext/etc/selinux/system_ext_sepolicy.cil" \
    "system/system_ext/etc/selinux/mapping/33.0.cil" \
    "system/system_ext/etc/selinux/mapping/33.0.compat.cil" \
    "system/system/system_ext/etc/selinux/system_ext_sepolicy.cil" \
    "system/system/system_ext/etc/selinux/mapping/33.0.cil" \
    "system/system/system_ext/etc/selinux/mapping/33.0.compat.cil" \
    "system_ext/etc/selinux/system_ext_sepolicy.cil" \
    "system_ext/etc/selinux/mapping/33.0.cil" \
    "system_ext/etc/selinux/mapping/33.0.compat.cil" \
    "product/etc/selinux/product_sepolicy.cil" \
    "product/etc/selinux/mapping/33.0.cil" \
    "product/etc/selinux/mapping/33.0.compat.cil"; do
    src="${FIRM_DIR}/${rel}"
    if [ -f "$src" ] && [ ! -L "$(dirname "$src")" ]; then
        flat="$(echo "$rel" | tr '/' '_')"
        cp -f "$src" "${STAGE_DIR}/${flat}"
    fi
done

for sha_rel in \
    "system/system/etc/selinux/plat_sepolicy_and_mapping.sha256" \
    "system/system_ext/etc/selinux/system_ext_sepolicy_and_mapping.sha256" \
    "system/system/system_ext/etc/selinux/system_ext_sepolicy_and_mapping.sha256" \
    "system_ext/etc/selinux/system_ext_sepolicy_and_mapping.sha256" \
    "product/etc/selinux/product_sepolicy_and_mapping.sha256"; do
    src="${FIRM_DIR}/${sha_rel}"
    if [ -f "$src" ]; then
        cp -f "$src" "${STAGE_DIR}/$(basename "$sha_rel")"
    fi
done

echo "33" > "${OUT_DIR}/detected_vndk.txt"
echo "[OK] Staged SELinux CIL policies in ${STAGE_DIR}"
