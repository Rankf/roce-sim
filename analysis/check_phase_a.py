#!/usr/bin/env python3
import argparse
import re
from pathlib import Path

parser = argparse.ArgumentParser()
parser.add_argument("result", type=Path)
parser.add_argument("--kind", choices=["read", "write"], required=True)
parser.add_argument("--requests", type=int, required=True)
parser.add_argument("--rounds", type=int, required=True)
parser.add_argument("--require-all-grants", action="store_true")
args = parser.parse_args()
log_path = args.result / "simulation.log"
text = log_path.read_text(errors="replace")
assert "IBV_EVENT_CQ_ERR" not in text, "CQ was disabled"
summary = re.search(
    r"FIXED_SUMMARY submitted=(\d+) success=(\d+) failure=(\d+) outstanding=(\d+)", text)
assert summary, "application completion summary missing"
submitted, success, failure, outstanding = map(int, summary.groups())
assert submitted == args.requests and success + failure == submitted and outstanding == 0, (
    f"bad application summary: {submitted}/{success}/{failure}/{outstanding}")
assert success > 0, "no request recovered after reauthorization"

def fields(line, marker):
    match = re.search(re.escape(marker) + r" ([^\n]+)", line)
    if not match:
        return None
    result = {}
    for key, value in re.findall(r"(\w+)=([^ ]+)", match.group(1)):
        result[key] = int(value) if value.isdigit() else value
    return result

cq_last = {}
dma_last = {}
auth_last = {}
read_credit_last = {}
read_local_last = {}
dest_read_last = {}
management = {}
request_count = 0
admit_count = 0
deny_count = 0
wait_count = 0
admitted_grants = set()
error_retire_count = 0
for line in text.splitlines():
    system_match = re.match(r"\d+: ([^.:]+)", line)
    system = system_match.group(1) if system_match else "userspace"
    request_count += "AUTH_REQUEST " in line
    admit_count += "AUTH_ADMIT " in line
    grant = re.search(r"AUTH_ADMIT op=\d+ grant=(\d+)", line)
    if grant:
        admitted_grants.add(int(grant.group(1)))
    deny_count += "AUTH_DENY " in line
    wait_count += "AUTH_BACKPRESSURE " in line
    action = re.search(r"AUTH_MANAGEMENT action=(\w+)", line)
    if action:
        management.setdefault(system, []).append(action.group(1))
    values = fields(line, "CQ_ACCOUNT")
    if values:
        assert values["allocated"] - values["released"] == values["in_use"], line
        cq_last[(system, values["cqn"])] = values
    values = fields(line, "DMA_ACCOUNT")
    if values:
        assert values["issued"] - values["returned"] == values["in_flight"], line
        dma_last[system] = values
    error_retire_count += "AUTH_RESOURCE action=error_retire" in line
    values = fields(line, "AUTH_RESOURCE")
    if values:
        assert values["created"] == values["retired"] + values["errors"] + values["live"], line
        assert values["dma_issued"] == values["dma_returned"] + values["dma_in_flight"], line
        if values["action"] in ("drain", "install"):
            for key in ("live", "admitted", "pending", "misses", "fences", "dma_in_flight"):
                assert values[key] == 0, f"management resource not drained: {line}"
        auth_last[system] = values
    values = fields(line, "READ_CREDIT_ACCOUNT")
    if values:
        read_credit_last[(system, values["qpn"])] = values
    values = fields(line, "READ_LOCAL_ACCOUNT")
    if values:
        read_local_last[(system, values["qpn"])] = values
    values = fields(line, "DEST_READ_ACCOUNT")
    if values:
        dest_read_last[(system, values["qpn"])] = values

assert cq_last, "CQ accounting missing"
for (system, cqn), values in cq_last.items():
    assert values["in_use"] == 0, f"{system} cqn={cqn}: CQ still occupied: {values}"
assert dma_last, "DMA accounting missing"
for system, values in dma_last.items():
    assert values["in_flight"] == 0, f"{system}: DMA still active: {values}"
assert auth_last, "authorization resource accounting missing"
for system, values in auth_last.items():
    for key in ("live", "admitted", "pending", "misses", "fences"):
        assert values[key] == 0, f"{system}: {key} nonzero at end: {values}"
assert management, "management trace missing"
if args.require_all_grants:
    assert admitted_grants == set(range(2, 2 + args.rounds + 1)), (
        f"not every grant generation was admitted: {sorted(admitted_grants)}")
    assert deny_count >= args.rounds, f"missing device denial rounds: {deny_count}"
    assert error_retire_count >= args.rounds, f"missing protection error retirement: {error_retire_count}"
for system, actions in management.items():
    expected = ["revoke", "drain", "install"] * args.rounds
    assert actions == expected, f"{system}: management sequence {actions}"
if args.kind == "read":
    assert read_credit_last and read_local_last and dest_read_last, "Read resource accounting missing"
    for values in read_credit_last.values():
        assert values["outstanding"] == 0, f"requester Read credit leaked: {values}"
    for values in read_local_last.values():
        assert values["local_pending"] == 0 and values["window"] == 0, f"local Read active: {values}"
    for values in dest_read_last.values():
        assert values["outstanding"] == 0, f"target Read credit leaked: {values}"

print(f"PHASE_A_APP kind={args.kind} planned={args.requests} submitted={submitted} success={success} failure={failure} outstanding={outstanding}")
print(f"PHASE_A_DEVICE requests={request_count} admits={admit_count} denies={deny_count} waits={wait_count}")
for system in sorted(dma_last):
    values = dma_last[system]
    print(f"PHASE_A_DMA system={system} issued={values['issued']} returned={values['returned']} in_flight={values['in_flight']}")
for (system, cqn), values in sorted(cq_last.items()):
    print(f"PHASE_A_CQ system={system} cqn={cqn} allocated={values['allocated']} released={values['released']} in_use={values['in_use']}")
for system, values in sorted(auth_last.items()):
    print("PHASE_A_AUTH system={} created={} retired={} errors={} live={} admitted={} pending={} misses={} fences={}".format(
        system, values["created"], values["retired"], values["errors"], values["live"],
        values["admitted"], values["pending"], values["misses"], values["fences"]))
if args.kind == "read":
    for (system, qpn), values in sorted(read_credit_last.items()):
        print(f"PHASE_A_READ_CREDIT system={system} qpn={qpn} outstanding={values['outstanding']}")
    for (system, qpn), values in sorted(read_local_last.items()):
        print(f"PHASE_A_READ_LOCAL system={system} qpn={qpn} pending={values['local_pending']} window={values['window']}")
    for (system, qpn), values in sorted(dest_read_last.items()):
        print(f"PHASE_A_DEST_READ system={system} qpn={qpn} outstanding={values['outstanding']}")
print(f"PHASE_A_CHECK=PASS kind={args.kind} requests={args.requests} rounds={args.rounds}")
