"""Adapt Windows GPU and sensor discovery to the shared status format."""

import platform
import socket


SENSOR_UNITS = {
    "Temperature": "°C", "Power": "W", "Fan": "RPM", "Load": "%", "Voltage": "V",
    "Clock": "MHz", "Current": "A", "Data": "GiB", "Throughput": "MB/s", "Control": "%",
}


def snapshot(status, recorded_sensors):
    name = status.get("host") or socket.gethostname()
    gpu = status.get("gpu") or {}
    gpu_id = gpu.get("gpu_id") or gpu.get("pci")
    gpus = []
    if gpu_id:
        gpus.append({"id": gpu_id, "pci": gpu.get("pci"), "model": gpu.get("gpu"),
                     "driver": gpu.get("gpu_driver"), "vram_bytes": gpu.get("gpu_memory_bytes"),
                     "present": True})
    monitor = status.get("monitor") or {}
    readings = {
        f"sensor:{monitor.get('provider')}:{sensor['Identifier']}": sensor
        for sensor in monitor.get("sensors", [])
        if sensor.get("Identifier")
    }
    sensors = {}
    for row in recorded_sensors:
        observed = readings.get(row["key"], {})
        sensors[row["key"]] = {"id": row["key"], "label": row["name"], "kind": row["type"],
                               "unit": SENSOR_UNITS.get(row["type"]), "device": row["device"],
                               "value": observed.get("Value"), "present": bool(observed)}
    for key, row in readings.items():
        kind = row.get("SensorType")
        sensors.setdefault(key, {"id": key, "label": row.get("Name"), "kind": kind,
                                 "unit": SENSOR_UNITS.get(kind), "device": row.get("Parent"),
                                 "value": row.get("Value"), "present": True})
    return {"schema_version": 1, "configured": True,
            "host": {"id": name.casefold(), "label": name, "os": platform.system(),
                     "architecture": platform.machine()},
            "gpus": gpus, "sensors": list(sensors.values())}
