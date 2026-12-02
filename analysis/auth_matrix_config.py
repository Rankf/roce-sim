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
parser.add_argument("--read-only", action="store_true")
args = parser.parse_args()
text = args.log.read_text(errors="replace")
matches = PATTERN.findall(text)
if not matches:
    raise SystemExit("AUTH_MATRIX_CONFIG=FAIL no AUTH_REQUEST")
key, pd, base, length, *_ = matches[0]
sessions = sorted(set((local, peer, generation, node)
                      for _, _, _, _, local, peer, generation, node, _ in matches))
if len(sessions) != 80:
    raise SystemExit(f"AUTH_MATRIX_CONFIG=FAIL unique_sessions={len(sessions)} expected=80")
operations = "r" if args.read_only else "rw"
lines = [f"# Generated from {args.log}"]
for index, (local, peer, generation, node) in enumerate(sessions):
    tenant = index // 10
    subject = index % 10 + 2
    lines.append(f"session {local} {peer} {generation} {node} {tenant} {subject} 1")
lines.extend([
    f"object 1 1 {key} {pd} {base} {length} 1",
    f"descriptor 1 rw 0 {length}",
    f"descriptor 2 {operations} 0 {length}",
    "grant 1 1 0 0 1 1 1 1 0 0 1",
    "grant 2 1 0 1 1 1 1 2 1 1 1",
])
for index in range(80):
    tenant = index // 10
    subject = index % 10 + 2
    lines.append(f"grant {100 + index} 1 {tenant} {subject} 1 1 1 2 2 1 0")
args.output.write_text("\n".join(lines) + "\n", encoding="utf-8")
print(f"AUTH_MATRIX_CONFIG=PASS sessions={len(sessions)} output={args.output}")
