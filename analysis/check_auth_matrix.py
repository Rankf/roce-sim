#!/usr/bin/env python3
import re
from collections import Counter
from pathlib import Path

config = Path("results/auth/full-generated.conf").read_text(encoding="utf-8")
objects = {}
grants = {}
for line in config.splitlines():
    tokens = line.split()
    if not tokens:
        continue
    if tokens[0] == "object":
        assert tokens[8] == "native_segment"
        objects[int(tokens[1])] = {
            "key": int(tokens[3], 0), "pd": int(tokens[4], 0),
            "base": int(tokens[5], 0), "length": int(tokens[6], 0),
        }
    elif tokens[0] == "grant":
        grants[int(tokens[1])] = {
            "tenant": int(tokens[3]), "subject": int(tokens[4]), "object": int(tokens[6]),
        }
assert len(objects) == 256 and len(grants) == 3072
assert all(record["length"] == 0x10000 for record in objects.values())

REQUEST = re.compile(
    r"AUTH_REQUEST key=(0x[0-9a-f]+) pd=(\d+) base=(0x[0-9a-f]+) length=(\d+) "
    r"local_qpn=(\d+) peer_qpn=(\d+) qp_generation=(\d+) peer_node=(\d+) type=(\d+) "
    r"vaddr=(0x[0-9a-f]+) request_length=(\d+) op=(\d+)")
ADMIT = re.compile(
    r"AUTH_ADMIT op=(\d+) grant=(\d+) object=(\d+) tenant=(\d+) subject=(\d+) "
    r"vaddr=(0x[0-9a-f]+) length=(\d+)")
CASES = {
    "U01": ("results/auth-full-u01/auth-matrix/simulation.log", 100, 256),
    "U04": ("results/auth-full-u04/auth-matrix/simulation.log", 101, 4096),
    "H04": ("results/auth-full-h04/auth-matrix/simulation.log", 102, 8192),
    "NEG": ("results/auth-full-negative/auth-matrix/simulation.log", 103, 256),
}

def distribution(values):
    counts = Counter(values)
    total = sum(counts.values())
    ordered = sorted(counts.values(), reverse=True)
    return (len(counts), min(ordered), max(ordered),
            100.0 * ordered[0] / total, 100.0 * sum(ordered[:80]) / total)

for name, (filename, mode, expected_measurement) in CASES.items():
    text = Path(filename).read_text(errors="replace")
    assert "IBV_EVENT_CQ_ERR" not in text, f"{name}: CQ disabled"
    assert "AUTH_TARGET_VERIFY objects=256 guards=8 errors=0" in text, f"{name}: data/guard verification"
    requests = {}
    for match in REQUEST.finditer(text):
        key, pd, base, native_length, local, peer, generation, node, kind, address, length, op = match.groups()
        requests[int(op)] = {
            "key": int(key, 16), "pd": int(pd), "base": int(base, 16),
            "native_length": int(native_length), "address": int(address, 16),
            "length": int(length), "session": (int(local), int(peer), int(generation), int(node)),
        }
    measurement = []
    seen = Counter()
    coverage = 0
    deny_count = len(re.findall(r"AUTH_DENY", text))
    for match in ADMIT.finditer(text):
        op, grant, object_id, tenant, subject, address, length = match.groups()
        op, grant, object_id = int(op), int(grant), int(object_id)
        tenant, subject, length = int(tenant), int(subject), int(length)
        address = int(address, 16)
        assert op in requests, f"{name}: admit without native request op={op}"
        request = requests[op]
        assert request["native_length"] == 0x200000, f"{name}: wrong native MR size"
        assert request["address"] == address and request["length"] == length, f"{name}: address/length changed"
        candidates = [candidate for candidate, record in objects.items()
                      if record["key"] == request["key"] and record["pd"] == request["pd"]
                      and record["base"] <= address
                      and address + length <= record["base"] + record["length"]]
        assert candidates == [object_id], f"{name}: real mapping mismatch op={op} candidates={candidates} object={object_id}"
        holder = grants[grant]
        assert holder == {"tenant": tenant, "subject": subject, "object": object_id}, (
            f"{name}: grant/holder/object mismatch op={op}")
        assert address >= request["base"] and address + length <= request["base"] + 0x200000
        agent = subject - 2
        seen[(tenant, subject)] += 1
        coverage_count = 25 + (agent < 6) if mode in (101, 102) else 0
        if seen[(tenant, subject)] <= coverage_count:
            coverage += 1
        else:
            measurement.append((tenant, subject, object_id, grant))
    if mode in (101, 102):
        assert coverage == 2048, f"{name}: coverage operations {coverage}"
    else:
        assert coverage == 0
    summaries = re.findall(
        r"AUTH_MATRIX_SUMMARY case=(\d+) submitted=(\d+) success=(\d+) failure=(\d+) outstanding=(\d+)", text)
    assert len(summaries) == 3, f"{name}: sender summaries"
    totals = [0, 0, 0, 0]
    for case, submitted, success, failure, outstanding in summaries:
        assert int(case) == mode
        for index, value in enumerate((submitted, success, failure, outstanding)):
            totals[index] += int(value)
    assert totals == [expected_measurement, expected_measurement, 0, 0], f"{name}: summary {totals}"
    assert len(measurement) == expected_measurement
    subjects = {(tenant, subject) for tenant, subject, _, _ in measurement}
    object_values = [object_id for _, _, object_id, _ in measurement]
    grant_values = [grant for _, _, _, grant in measurement]
    subject_values = [(tenant, subject) for tenant, subject, _, _ in measurement]
    assert len(subjects) == 80 and len(set(object_values)) == 256
    expected_grants = 256 if mode in (100, 103) else 2560
    assert len(set(grant_values)) == expected_grants, f"{name}: grant coverage {len(set(grant_values))}"
    assert deny_count == (80 if mode == 103 else 0), f"{name}: denials {deny_count}"
    if mode == 103:
        negatives = re.findall(r"AUTH_NEGATIVE_SUMMARY submitted=(\d+) success=(\d+) failure=(\d+) outstanding=0", text)
        assert len(negatives) == 3
        assert sum(int(item[0]) for item in negatives) == 80
        assert sum(int(item[1]) + int(item[2]) for item in negatives) == 80
    print(f"PASS {name} configured_subjects=80 measured_subjects={len(subjects)} configured_objects=256 measured_objects={len(set(object_values))} configured_grants=3072 measured_grants={len(set(grant_values))}")
    for label, values in (("subjects", subject_values), ("objects", object_values), ("grants", grant_values)):
        unique, minimum, maximum, top1, top80 = distribution(values)
        print(f"DIST {name} dimension={label} unique={unique} min={minimum} max={maximum} top1_pct={top1:.3f} top80_pct={top80:.3f}")
    print(f"MEASURE {name} coverage_excluded={coverage} measurement_operations={len(measurement)}")
print("AUTH_MATRIX=PASS native_mrs=8 native_mr_bytes=2097152 objects=256 object_bytes=65536 cross_object_denials=80")
