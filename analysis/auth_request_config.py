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
log = args.log.read_text(errors="replace")
matches = PATTERN.findall(log)
if not matches:
    raise SystemExit(f"AUTH_REQUEST_CONFIG=FAIL no AUTH_REQUEST in {args.log}")
if len(set(matches)) != 1:
    raise SystemExit("AUTH_REQUEST_CONFIG=FAIL multiple native mappings or sessions")
key, pd, base, length, local_qpn, peer_qpn, generation, peer_node, _ = matches[0]
operations = "r" if args.read_only else "rw"
content = f"""# Generated from {args.log}
session {local_qpn} {peer_qpn} {generation} {peer_node} 1 10 1
object 1 1 {key} {pd} {base} {length} 1
descriptor 1 rw 0 {length}
descriptor 2 {operations} 0 {length}
grant 1 1 1 1 1 1 1 1 0 0 1
grant 2 1 1 10 1 1 1 2 1 1 0
"""
args.output.write_text(content, encoding="utf-8")
print(f"AUTH_REQUEST_CONFIG=PASS output={args.output} operations={operations}")
