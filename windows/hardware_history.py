"""Retain one minute samples of the host metrics reported by AI Controls."""

import json
import math
import re
import sqlite3
import time


class History:
    def __init__(self, folder):
        self.file = folder / "hardware-history.sqlite3"
        with sqlite3.connect(self.file) as db:
            db.execute("CREATE TABLE IF NOT EXISTS samples (observed INTEGER PRIMARY KEY, readings TEXT NOT NULL)")
            db.execute("CREATE TABLE IF NOT EXISTS sensors "
                       "(key TEXT PRIMARY KEY, device TEXT, name TEXT, type TEXT, observed INTEGER NOT NULL)")

    def read(self, hours):
        since = int(time.time()) - hours * 3600
        with sqlite3.connect(self.file) as db:
            rows = db.execute("SELECT observed, readings FROM samples WHERE observed >= ? ORDER BY observed", (since,))
            return [{"timestamp": stamp, **json.loads(readings)} for stamp, readings in rows]

    def sensors(self):
        with sqlite3.connect(self.file) as db:
            db.row_factory = sqlite3.Row
            return [dict(row) for row in db.execute("SELECT key, device, name, type FROM sensors ORDER BY device, type, name")]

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
        monitor = status.get("monitor", {})
        metadata = []
        cpu_temperatures = []
        for sensor in monitor.get("sensors", []):
            identifier = sensor.get("Identifier")
            value = sensor.get("Value")
            if not identifier or type(value) not in (int, float) or not math.isfinite(value):
                continue
            key = f"sensor:{monitor['provider']}:{identifier}"
            device = sensor.get("Parent") or ""
            category = sensor["SensorType"]
            readings[key] = value
            metadata.append((key, device, sensor["Name"], category, now))
            if (category == "Temperature" and re.match(r"/(?:intel|amd)cpu/", device, re.I)
                    and "distance" not in sensor["Name"].lower() and value > 0):
                cpu_temperatures.append(value)
        readings["cpu_temperature"] = max(cpu_temperatures, default=None)
        with sqlite3.connect(self.file) as db:
            db.execute("INSERT OR IGNORE INTO samples VALUES (?, ?)", (now, json.dumps(readings, allow_nan=False)))
            db.executemany("INSERT INTO sensors VALUES (?, ?, ?, ?, ?) ON CONFLICT(key) DO UPDATE SET "
                           "device=excluded.device, name=excluded.name, type=excluded.type, observed=excluded.observed", metadata)
            db.execute("DELETE FROM samples WHERE observed < ?", (now - 7 * 24 * 3600,))
            db.execute("DELETE FROM sensors WHERE observed < ?", (now - 7 * 24 * 3600,))
