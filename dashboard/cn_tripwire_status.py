"""Publish a Status summary of the HAL kernel's country-block events."""

import json
from pathlib import Path
import subprocess
import tempfile
import time

SNAPSHOT = Path("/run/hal-cn-tripwire/status.json")
PREFIX = "CN-TRIPWIRE OUT "


def summarize(active, entries, now):
    state = {"active": active, "checked_at": now, "latest": None}
    for entry in entries:
        message = entry.get("MESSAGE", "")
        if message.startswith(PREFIX):
            state["latest"] = {"time": int(entry["__REALTIME_TIMESTAMP"]) / 1_000_000,
                               "direction": "Outbound"}
            return state
    return state


def collect():
    rule = subprocess.run(("nft", "list", "chain", "inet", "hal_cn_tripwire", "host_output"),
                          capture_output=True, text=True, timeout=8)
    active = rule.returncode == 0 and "ip daddr @cn4 jump deny_out" in rule.stdout
    result = subprocess.run(("journalctl", "--dmesg", "--grep=^" + PREFIX, "--lines=1",
                             "--output=json", "--no-pager"), capture_output=True, text=True, timeout=8)
    if result.returncode not in (0, 1) or result.stderr.strip():
        raise RuntimeError("The kernel tripwire journal could not be read")
    entries = [json.loads(line) for line in result.stdout.splitlines() if line.startswith("{")]
    return summarize(active, entries, time.time())


def snapshot(path=SNAPSHOT):
    try:
        current = json.loads(path.read_text(encoding="utf-8"))
        if not 0 <= time.time() - current["checked_at"] < 90:
            raise ValueError("Stale snapshot")
        return current
    except (OSError, ValueError, KeyError, TypeError):
        return {"active": None, "latest": None}


if __name__ == "__main__":
    current = collect()
    with tempfile.NamedTemporaryFile(mode="w", dir=SNAPSHOT.parent, encoding="utf-8", delete=False) as output:
        json.dump(current, output)
        temporary = Path(output.name)
    temporary.chmod(0o644)
    temporary.replace(SNAPSHOT)
