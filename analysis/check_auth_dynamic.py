#!/usr/bin/env python3
import re
from pathlib import Path

for name in ("read", "write"):
    result = Path(f"results/auth-dynamic-{name}-v2")
    log = (result / "simulation.log").read_text(errors="replace")
    revoke = log.find("AUTH_MANAGEMENT action=revoke")
    drain = log.find("AUTH_MANAGEMENT action=drain")
    install = log.find("AUTH_MANAGEMENT action=install")
    assert revoke >= 0 and drain > revoke and install > drain, f"{result}: bad management order"
    assert "AUTH_METADATA_RESPONSE" in log, f"{result}: metadata response missing"
    assert re.search(r"AUTH_ADMIT op=\d+ grant=2", log), f"{result}: old grant not admitted"
    assert re.search(r"AUTH_ADMIT op=\d+ grant=3", log), f"{result}: new grant not admitted"
    assert "AUTH_DENY" in log, f"{result}: revocation interval had no denied request"
    match = re.search(
        r"FIXED_SUMMARY submitted=(\d+) success=(\d+) failure=(\d+) outstanding=(\d+)", log)
    assert match, f"{result}: completion summary missing"
    submitted, success, failure, outstanding = map(int, match.groups())
    assert submitted == 100 and success == submitted and failure == 0 and outstanding == 0, (
        f"{result}: bad completion {submitted}/{success}/{failure}/{outstanding}")
    device_denials = len(re.findall(r"AUTH_DENY", log))
    print(f"PASS {result} old_admit revoke_drain reinstall success={success} device_denials={device_denials}")
print("AUTH_DYNAMIC=PASS requests_per_operation=100")
