#!/usr/bin/env python3
import argparse
import json
from pathlib import Path


def build_layout(path):
    with open(path, encoding="utf-8") as source:
        config = json.load(source)
    if config.get("schema") != "auth-packed-layout-v1":
        raise ValueError("unsupported layout schema")
    if not config.get("name") or not config.get("clock"):
        raise ValueError("layout name and clock are required")
    architecture = config.get("architecture")
    required_architecture = {
        "cache_sets", "cache_ways", "cache_index", "replacement",
        "version_banks", "read_ports_per_bank", "write_ports_per_bank",
        "sram_read_cycles", "max_grant_depth", "metadata_path",
    }
    if not isinstance(architecture, dict) or set(architecture) != required_architecture:
        raise ValueError("complete architecture parameters are required")
    for key in required_architecture - {"cache_index", "replacement", "metadata_path"}:
        if not isinstance(architecture[key], int) or architecture[key] <= 0:
            raise ValueError(f"invalid architecture parameter {key}")
    for key in ("cache_index", "replacement", "metadata_path"):
        if not architecture[key]:
            raise ValueError(f"invalid architecture parameter {key}")
    classes = config.get("classes")
    if not isinstance(classes, list) or not classes:
        raise ValueError("layout classes are required")
    names = set()
    output = []
    for item in classes:
        name = item.get("name")
        if not name or name in names:
            raise ValueError("class names must be unique")
        names.add(name)
        slots = item.get("slots")
        fields = item.get("fields")
        if not isinstance(slots, int) or slots <= 0 or not isinstance(fields, dict) or not fields:
            raise ValueError(f"invalid slots or fields in {name}")
        bits = 0
        for field, width in fields.items():
            if not field or not isinstance(width, int) or width <= 0:
                raise ValueError(f"invalid field width in {name}")
            bits += width
        slot_bytes = (bits + 7) // 8
        output.append({
            "name": name,
            "slots": slots,
            "sram": bool(item.get("sram", True)),
            "bits": bits,
            "slot_bytes": slot_bytes,
            "total_bytes": slots * slot_bytes,
        })
    cache = next((item for item in output if item["name"] == "permission_cache_slot"), None)
    if cache is None or cache["slots"] != architecture["cache_sets"] * architecture["cache_ways"]:
        raise ValueError("cache sets and ways do not match permission cache slots")
    return {
        "schema": config["schema"],
        "name": config["name"],
        "clock": config["clock"],
        "architecture": architecture,
        "classes": output,
        "total_sram_bytes": sum(item["total_bytes"] for item in output if item["sram"]),
        "total_offchip_bytes": sum(item["total_bytes"] for item in output if not item["sram"]),
    }


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("command", choices=["check"])
    parser.add_argument("--config", default="configs/auth/layout_v01.json")
    parser.add_argument("--output")
    args = parser.parse_args()
    layout = build_layout(args.config)
    if args.output:
        output = Path(args.output)
        output.parent.mkdir(parents=True, exist_ok=True)
        output.write_text(json.dumps(layout, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    else:
        print(json.dumps(layout, indent=2, sort_keys=True))
    print(f"AUTH_LAYOUT=PASS total_sram_bytes={layout['total_sram_bytes']} total_offchip_bytes={layout['total_offchip_bytes']}")


if __name__ == "__main__":
    main()
