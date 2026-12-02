#!/usr/bin/env python3
import argparse
import re
from pathlib import Path

PATTERN = re.compile(
    r"AUTH_REQUEST key=(0x[0-9a-f]+) pd=(\d+) base=(0x[0-9a-f]+) length=(\d+) "
    r"local_qpn=(\d+) peer_qpn=(\d+) qp_generation=(\d+) peer_node=(\d+) type=(\d+)"
)
parser = argparse.ArgumentParser()
parser.add_argument("log", type=Path)
parser.add_argument("output", type=Path)
args = parser.parse_args()
text = args.log.read_text(errors="replace")
matches = PATTERN.findall(text)
if not matches:
    raise SystemExit("AUTH_FULL_CONFIG=FAIL no AUTH_REQUEST")
native = {}
sessions = set()
for key, pd, base, length, local, peer, generation, node, _ in matches:
    native[(int(key, 16), int(pd), int(base, 16), int(length))] = (key, pd, base, length)
    sessions.add((local, peer, generation, node))
if len(native) != 8 or len(sessions) != 80:
    raise SystemExit(f"AUTH_FULL_CONFIG=FAIL native_mappings={len(native)} sessions={len(sessions)}")
ordered = sorted(native.values(), key=lambda value: int(value[0], 16))
if any(int(length) != 0x200000 for _, _, _, length in ordered):
    raise SystemExit("AUTH_FULL_CONFIG=FAIL each native MR must be 2 MiB")
lines = [f"# Generated from {args.log}"]
for index, (local, peer, generation, node) in enumerate(sorted(
        sessions, key=lambda values: tuple(int(value) for value in values))):
    lines.append(f"session {local} {peer} {generation} {node} {index // 10} {index % 10 + 2} 1")
for index in range(1, 257):
    object_index = index - 1
    tenant = object_index // 32
    slot = object_index % 32
    key, pd, base, _ = ordered[tenant]
    object_base = int(base, 16) + slot * 0x10000
    lines.append(f"object {index} 1 {key} {pd} 0x{object_base:x} 0x10000 1 native_segment")
for index in range(1, 257):
    lines.append(f"descriptor {index} rw 0 0x10000")
for index in range(1, 257):
    lines.append(f"grant {index} 1 0 0 1 {index} 1 {index} 0 0 1")
for index in range(1, 257):
    lines.append(f"grant {256 + index} 1 {index // 32} 1 1 {index} 1 {index} {index} 1 1")
for object_index in range(256):
    for child in range(10):
        grant_id = 513 + object_index * 10 + child
        tenant = object_index // 32
        lines.append(f"grant {grant_id} 1 {tenant} {child + 2} 1 {object_index + 1} 1 {object_index + 1} {256 + object_index + 1} 1 0")
args.output.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"AUTH_FULL_CONFIG=PASS objects=256 native_mappings={len(native)} sessions={len(sessions)} grants=3072 output={args.output}")
