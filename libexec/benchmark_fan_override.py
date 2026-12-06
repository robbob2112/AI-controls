"""Short-lived cooling requests for the exclusive benchmark queue job."""
import json
from pathlib import Path
import time

LEASE = Path("/run/hal-cooling/benchmark-fan-override.json")
GPU_TARGETS = {"b65": ("0000:04:00.0",), "b65-1": ("0000:09:00.0",),
               "both": ("0000:04:00.0", "0000:09:00.0")}


def valid_percent(value):
    return type(value) is int and value in range(10, 101, 10)


def validate(spec):
    if "fan_percent" in spec and (not valid_percent(spec["fan_percent"]) or spec.get("parallel")):
        raise ValueError("Fan speed must be 10–100% in 10% steps and requires an exclusive job")


def renew(spec, job, write_json):
    if "fan_percent" in spec:
        write_json(LEASE, {"job":job, "percent":spec["fan_percent"],
                           "gpus":GPU_TARGETS.get(spec.get("gpu"), ()),
                           "expires":time.monotonic() + 20})


def read():
    try:
        lease = json.loads(LEASE.read_text(encoding="utf-8"))
        if not valid_percent(lease["percent"]) or not 0 < lease["expires"] - time.monotonic() <= 20:
            return None
        return lease
    except (OSError, ValueError, KeyError, TypeError):
        return None


def release(job):
    lease = read()
    if lease and lease["job"] == job:
        LEASE.unlink(missing_ok=True)
