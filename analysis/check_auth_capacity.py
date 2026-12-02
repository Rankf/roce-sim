#!/usr/bin/env python3
import csv
from pathlib import Path

path = Path("results/auth/capacity-v01/summary.csv")
with path.open(newline="") as source:
    rows = list(csv.DictReader(source))
if len(rows) != 24:
    raise SystemExit(f"AUTH_CAPACITY_CHECK=FAIL cases={len(rows)}")
expected = set()
for width, prefix in ((256, "01"), (512, "02"), (1024, "04"), (2048, "08")):
    for pattern in ("U", "H"):
        expected.add(f"{pattern}{prefix}")
if {row["case"] for row in rows} != expected:
    raise SystemExit("AUTH_CAPACITY_CHECK=FAIL case identifiers")
intervals = {}
for row in rows:
    for field in ("allowed", "denied", "backpressure", "metadata_reads", "p50", "p99", "elapsed_ticks"):
        if int(row[field]) < 0:
            raise SystemExit(f"AUTH_CAPACITY_CHECK=FAIL field={field}")
    if int(row["allowed"]) == 0 or int(row["denied"]) != 0:
        raise SystemExit(f"AUTH_CAPACITY_CHECK=FAIL request outcome {row}")
    if int(row["p50"]) > int(row["p99"]):
        raise SystemExit(f"AUTH_CAPACITY_CHECK=FAIL latency order {row}")
    key = (row["case"], row["pattern"])
    interval = int(row["interval"])
    if key in intervals and intervals[key] != interval:
        raise SystemExit(f"AUTH_CAPACITY_CHECK=FAIL interval mismatch {key}")
    intervals[key] = interval
    print(f"PASS {row['case']} {row['pattern']} width={row['width']} seed={row['seed']} p99={row['p99']} metadata={row['metadata_reads']}")
print("AUTH_CAPACITY_CHECK=PASS cases=24")
