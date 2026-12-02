#!/usr/bin/env python3
import json
from pathlib import Path

from auth_layout import build_layout

ROOT = Path(__file__).resolve().parents[1]
UNIT = ROOT / "results" / "auth" / "unit"


def require_marker(path, marker):
    text = path.read_text(encoding="utf-8")
    if marker not in text or "=FAIL" in text:
        raise SystemExit(f"AUTH_CHECK=FAIL file={path} expected={marker}")
    print(f"PASS {path.relative_to(ROOT)} {marker}")


def main():
    require_marker(UNIT / "semantics.log", "AUTH_SEMANTICS=PASS")
    require_marker(UNIT / "engine.log", "AUTH_ENGINE=PASS")
    require_marker(UNIT / "oracle.log", "AUTH_ORACLE_SELF_TEST=PASS")
    require_marker(UNIT / "layout.log", "AUTH_LAYOUT=PASS")
    actual = json.loads((ROOT / "results" / "auth" / "layout.json").read_text(encoding="utf-8"))
    expected = build_layout(ROOT / "configs" / "auth" / "layout_v01.json")
    if actual != expected:
        raise SystemExit("AUTH_CHECK=FAIL layout manifest differs from packed configuration")
    print(f"PASS packed layout bytes={actual['total_sram_bytes']}")
    print("AUTH_CHECK=PASS scope=functional_semantics_and_layout")


if __name__ == "__main__":
    main()
