"""Retain one minute samples of the host metrics reported by AI Controls."""

import json
import re
import sqlite3
import time


class History:
    def __init__(self, folder):
        self.file = folder / "hardware-history.sqlite3"
        with sqlite3.connect(self.file) as db:
            db.execute("CREATE TABLE IF NOT EXISTS samples (observed INTEGER PRIMARY KEY, readings TEXT NOT NULL)")

    def read(self, hours):
        since = int(time.time()) - hours * 3600
        with sqlite3.connect(self.file) as db:
            rows = db.execute("SELECT observed, readings FROM samples WHERE observed >= ? ORDER BY observed", (since,))
            return [{"timestamp": stamp, **json.loads(readings)} for stamp, readings in rows]

    def record(self, status):
        now = int(time.time()) // 60 * 60
        gpu = status["gpu"]
        pc = status["computer"]
        total = pc.get("TotalPhysicalMemory")
        free = pc.get("FreePhysicalMemory")
        readings = {name: gpu.get(name) for name in
                    ("temperature", "gpu_load_percent", "gpu_watts", "gpu_fan_percent", "gpu_used_bytes")}
        readings["cpu_load"] = pc.get("CPULoad")
        readings["ram_percent"] = 100 * (1 - free / total) if total and free is not None else None
        cpu_temperatures = [sensor["Value"] for sensor in status.get("monitor", {}).get("sensors", [])
                            if sensor["SensorType"] == "Temperature" and
                            re.match(r"/(?:intel|amd)cpu/", sensor["Parent"] or "", re.I) and
                            type(sensor["Value"]) in (int, float)]
        readings["cpu_temperature"] = max(cpu_temperatures, default=None)
        with sqlite3.connect(self.file) as db:
            db.execute("INSERT OR IGNORE INTO samples VALUES (?, ?)", (now, json.dumps(readings, allow_nan=False)))
            db.execute("DELETE FROM samples WHERE observed < ?", (now - 7 * 24 * 3600,))
