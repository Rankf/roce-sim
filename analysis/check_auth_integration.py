#!/usr/bin/env python3
import argparse
import re
from pathlib import Path

GUARD = 0x875BA9063DBF9103
PAYLOAD = {"write": 0x1720BC0FC349392B, "read": 0x9599CA298EA25C83}

parser = argparse.ArgumentParser()
parser.add_argument("expectation", choices=["allow", "deny"])
parser.add_argument("results", nargs="+", type=Path)
args = parser.parse_args()

for result in args.results:
    log = (result / "simulation.log").read_text(errors="replace")
    run = (result / "run.yaml").read_text()
    operation = re.search(r"^operation=(write|read)$", run, re.MULTILINE).group(1)
    expected_requests = int(re.search(r"^fixed_wr_num=(\d+)$", run, re.MULTILINE).group(1))
    summary = re.search(r"FIXED_SUMMARY submitted=(\d+) success=(\d+) failure=(\d+) outstanding=(\d+)", log)
    assert summary, f"{result}: summary missing"
    submitted, success, failure, outstanding = map(int, summary.groups())
    assert submitted == expected_requests and outstanding == 0, f"{result}: incomplete requests"
    assert "Exiting @ tick" in log, f"{result}: no normal exit"
    assert not any(value in log for value in ["segmentation fault", "Program aborted", "panic:"]), f"{result}: simulator failure"

    timing = re.search(r"^enable_auth_timing=1$", run, re.MULTILINE) is not None
    if args.expectation == "allow":
        assert success == expected_requests and failure == 0, f"{result}: authorized requests failed"
        assert "AUTH_ADMIT" in log, f"{result}: no authorization admission"
        assert "AUTH_DENY" not in log, f"{result}: unexpected authorization denial"
        if timing:
            assert "AUTH_METADATA_ISSUE" in log, f"{result}: no metadata request"
            assert "AUTH_METADATA_RESPONSE" in log, f"{result}: no metadata response"
    else:
        assert success == 0 and failure == expected_requests, f"{result}: unauthorized requests succeeded"
        assert "AUTH_DENY" in log, f"{result}: no authorization denial"
        assert "AUTH_ADMIT" not in log, f"{result}: unexpected authorization admission"

    for endpoint in ["TARGET", "LOCAL"]:
        match = re.search(rf"FIXED_{endpoint} digest=0x([0-9a-f]+) guard=0x([0-9a-f]+)", log)
        assert match, f"{result}: {endpoint} memory evidence missing"
        digest = int(match.group(1), 16)
        assert int(match.group(2), 16) == GUARD, f"{result}: {endpoint} guard changed"
        if args.expectation == "allow":
            assert digest == PAYLOAD[operation], f"{result}: unexpected {endpoint} payload"
        elif endpoint == ("TARGET" if operation == "write" else "LOCAL"):
            assert digest != PAYLOAD[operation], f"{result}: unauthorized payload effect"
    print(f"PASS {result} expectation={args.expectation} requests={expected_requests}")
