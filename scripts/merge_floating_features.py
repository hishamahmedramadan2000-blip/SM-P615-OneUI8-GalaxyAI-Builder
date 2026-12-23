#!/usr/bin/env python3
"""
Deterministic XML floating_feature.xml merger for SM-P615 One UI 8 + Galaxy AI.

Combines:
1. SM-P625 One UI 8.0 tablet base features (10.4" tablet UI, multiwindow, taskbar)
2. Authentic live SM-P615 hardware features (2-speaker Dolby audio, camera IDs, S-Pen, standalone DeX)
3. Flagship One UI 8.0 Galaxy AI donor features (SM-X716B Tab S9 / SM-S901B S22 Note Assist & GenAI keys)

Validates output XML via ElementTree so malformed XML can never bootloop SystemServer.
"""

import argparse
import pathlib
import sys
import xml.etree.ElementTree as ET

# Hardware-specific prefixes/keys that MUST reflect real SM-P615 hardware
P615_HARDWARE_EXACT_KEYS = {
    "SEC_FLOATING_FEATURE_AUDIO_CONFIG_MIC_POSITION",
    "SEC_FLOATING_FEATURE_AUDIO_CONFIG_MULTIRECORD",
    "SEC_FLOATING_FEATURE_AUDIO_CONFIG_MULTI_MIC",
    "SEC_FLOATING_FEATURE_AUDIO_CONFIG_REMOTE_MIC",
    "SEC_FLOATING_FEATURE_AUDIO_CONFIG_SOUNDALIVE_VERSION",
    "SEC_FLOATING_FEATURE_AUDIO_NUMBER_OF_SPEAKER",
    "SEC_FLOATING_FEATURE_AUDIO_SUPPORT_BT_RECORDING",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_CAMID_BOKEH",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_CAMID_MACRO",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_CAMID_TELE2",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_CAMID_TELE_BINNING",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_CAMID_TELE_STANDARD_CROP",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_CAMID_UW",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_CAMID_WIDE",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_CORE_VERSION",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_VENDOR_LIB_INFO",
    "SEC_FLOATING_FEATURE_COMMON_CONFIG_DEX_MODE",
    "SEC_FLOATING_FEATURE_COMMON_CONFIG_SPEN_SENSITIVITY_ADJUSTMENT",
    "SEC_FLOATING_FEATURE_BIOAUTH_CONFIG_FINGERPRINT_FEATURES",
    "SEC_FLOATING_FEATURE_LCD_CONFIG_HFR_MODE",
    "SEC_FLOATING_FEATURE_LCD_CONFIG_HFR_DEFAULT_REFRESH_RATE",
}

# Keys that MUST be deleted because they disable or downgrade full Galaxy AI / Note Assist
FORBIDDEN_AI_DOWNGRADE_KEYS = {
    "SEC_FLOATING_FEATURE_COMMON_DISABLE_NATIVE_AI",
    "SEC_FLOATING_FEATURE_COMMON_CONFIG_AWESOME_INTELLIGENCE",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_OCR_ENGINE_UNSUPPORT",
}

# Mandatory Galaxy AI & Tablet Note Assist overrides (applied on top of donor AI keys)
MANDATORY_GALAXY_AI_OVERRIDES = {
    "SEC_FLOATING_FEATURE_COMMON_CONFIG_AI_VERSION": "20251",
    "SEC_FLOATING_FEATURE_COMMON_SUPPORT_AI_AGENT": "TRUE",
    "SEC_FLOATING_FEATURE_SETTINGS_SUPPORT_ADVANCED_INTELLIGENCE": "TRUE",
    "SEC_FLOATING_FEATURE_FRAMEWORK_SUPPORT_PERSONALIZED_DATA_CORE": "TRUE",
    "SEC_FLOATING_FEATURE_FRAMEWORK_SUPPORT_SMART_SUGGESTIONS_WIDGET": "TRUE",
    "SEC_FLOATING_FEATURE_GENAI_SUPPORT_C2PA": "TRUE",
    "SEC_FLOATING_FEATURE_GENAI_SUPPORT_IMAGE_CLIPPER": "TRUE",
    "SEC_FLOATING_FEATURE_GENAI_SUPPORT_OBJECT_ERASER": "TRUE",
    "SEC_FLOATING_FEATURE_GENAI_SUPPORT_REFLECTION_ERASER": "TRUE",
    "SEC_FLOATING_FEATURE_GENAI_SUPPORT_SHADOW_ERASER": "TRUE",
    "SEC_FLOATING_FEATURE_GENAI_SUPPORT_SMART_LASSO": "TRUE",
    "SEC_FLOATING_FEATURE_GENAI_SUPPORT_SPOT_FIXER": "TRUE",
    "SEC_FLOATING_FEATURE_GENAI_SUPPORT_STYLE_TRANSFER": "TRUE",
    "SEC_FLOATING_FEATURE_VISION_SUPPORT_AI_MY_FAVORITE_CONTENTS": "TRUE",
    "SEC_FLOATING_FEATURE_MSCH_SUPPORT_NLSEARCH": "TRUE",
    "SEC_FLOATING_FEATURE_CAMERA_CONFIG_STRIDE_OCR_VERSION": "V2",
    "SEC_FLOATING_FEATURE_COMMON_CONFIG_SEP_CATEGORY": "sep_basic",
    "SEC_FLOATING_FEATURE_COMMON_CONFIG_DEX_MODE": "standalone",
    "SEC_FLOATING_FEATURE_FRAMEWORK_SUPPORT_SCREEN_RECORDER": "TRUE",
    "SEC_FLOATING_FEATURE_SETTINGS_SUPPORT_DEFAULT_DOUBLE_TAP_TO_WAKE": "TRUE",
    "SEC_FLOATING_FEATURE_SETTINGS_SUPPORT_FUNCTION_KEY_MENU": "TRUE",
    # Force 60Hz non-AOD LCD & no fingerprint hardware on SM-P615
    "SEC_FLOATING_FEATURE_LCD_CONFIG_HFR_MODE": "0",
    "SEC_FLOATING_FEATURE_LCD_CONFIG_HFR_DEFAULT_REFRESH_RATE": "60",
    "SEC_FLOATING_FEATURE_LCD_CONFIG_AOD_FULLSCREEN": "0",
    "SEC_FLOATING_FEATURE_FRAMEWORK_CONFIG_AOD_ITEM": "",
    "SEC_FLOATING_FEATURE_BIOAUTH_CONFIG_FINGERPRINT_FEATURES": "none",
    "SEC_FLOATING_FEATURE_COMMON_SUPPORT_EMBEDDED_SIM": "FALSE",
}


def load_feature_map(xml_path: pathlib.Path) -> dict[str, str]:
    if not xml_path or not xml_path.is_file():
        return {}
    tree = ET.parse(xml_path)
    root = tree.getroot()
    out: dict[str, str] = {}
    for child in root:
        out[child.tag.strip()] = (child.text or "").strip()
    return out


def is_ai_donor_key(tag: str) -> bool:
    prefixes = (
        "SEC_FLOATING_FEATURE_GENAI_",
        "SEC_FLOATING_FEATURE_COMMON_CONFIG_AI_",
        "SEC_FLOATING_FEATURE_COMMON_SUPPORT_AI_",
        "SEC_FLOATING_FEATURE_VISION_",
        "SEC_FLOATING_FEATURE_SAIV_",
        "SEC_FLOATING_FEATURE_HWR_",
        "SEC_FLOATING_FEATURE_BIXBY_",
        "SEC_FLOATING_FEATURE_MSCH_",
    )
    return tag.startswith(prefixes)


def merge_features(
    p615_stock: pathlib.Path,
    tablet_base: pathlib.Path,
    ai_donor: pathlib.Path | None,
) -> dict[str, str]:
    stock_map = load_feature_map(p615_stock)
    base_map = load_feature_map(tablet_base)
    donor_map = load_feature_map(ai_donor) if ai_donor else {}

    if not stock_map:
        raise RuntimeError(f"SM-P615 stock floating_feature.xml empty or missing: {p615_stock}")

    # Start with One UI 8 tablet base (or stock if base missing in unit test)
    merged: dict[str, str] = dict(base_map) if base_map else dict(stock_map)

    # Overlay authentic SM-P615 hardware keys
    for key in P615_HARDWARE_EXACT_KEYS:
        if key in stock_map:
            merged[key] = stock_map[key]

    # Also carry over any S-Pen / EPEN / HWR keys from SM-P615 stock if missing in base
    for key, val in stock_map.items():
        if any(tok in key for tok in ("SPEN", "EPEN", "HWR")) and key not in merged:
            merged[key] = val

    # Overlay all Galaxy AI / Vision / HWR / GenAI keys from Flagship One UI 8 donor
    for key, val in donor_map.items():
        if is_ai_donor_key(key) and val:
            merged[key] = val

    # Apply mandatory Galaxy AI + SM-P615 hardware safety overrides
    for key, val in MANDATORY_GALAXY_AI_OVERRIDES.items():
        if key == "SEC_FLOATING_FEATURE_COMMON_CONFIG_AI_VERSION" and key in donor_map and donor_map[key]:
            # Prefer exact flagship One UI 8 AI_VERSION if donor provided a newer integer (e.g. 20261)
            merged[key] = donor_map[key]
        elif val == "":
            merged.pop(key, None)
        else:
            merged[key] = val

    # Strip any key that disables or downgrades native Galaxy AI / Note Assist
    for bad_key in FORBIDDEN_AI_DOWNGRADE_KEYS:
        merged.pop(bad_key, None)

    return merged


def write_feature_xml(features: dict[str, str], out_path: pathlib.Path) -> None:
    out_path.parent.mkdir(parents=True, exist_ok=True)
    lines = ['<?xml version="1.0" encoding="UTF-8"?>', "<SecFloatingFeatureSet>"]
    for key in sorted(features.keys()):
        val = features[key]
        escaped = (
            val.replace("&", "&amp;")
            .replace("<", "&lt;")
            .replace(">", "&gt;")
        )
        lines.append(f"    <{key}>{escaped}</{key}>")
    lines.append("</SecFloatingFeatureSet>")
    xml_text = "\n".join(lines) + "\n"
    out_path.write_text(xml_text, encoding="utf-8")

    # Parse back immediately to guarantee 100% valid XML
    parsed = ET.parse(out_path).getroot()
    if parsed.tag != "SecFloatingFeatureSet" or len(list(parsed)) < 20:
        raise RuntimeError(f"Post-write XML validation failed for {out_path}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Merge floating_feature.xml for SM-P615 One UI 8 + Galaxy AI")
    ap.add_argument("--p615-stock", required=True, type=pathlib.Path)
    ap.add_argument("--tablet-base", required=True, type=pathlib.Path)
    ap.add_argument("--ai-donor", required=False, type=pathlib.Path, default=None)
    ap.add_argument("--output", required=True, type=pathlib.Path, action="append")
    args = ap.parse_args()

    merged = merge_features(args.p615_stock, args.tablet_base, args.ai_donor)
    for out_p in args.output:
        write_feature_xml(merged, out_p)
        print(f"[OK] Wrote & XML-verified {out_p} ({len(merged)} features, AI_VERSION={merged.get('SEC_FLOATING_FEATURE_COMMON_CONFIG_AI_VERSION')})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
