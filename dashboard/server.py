import sys
from pathlib import Path

sys.path.extend((str(Path(__file__).resolve().parent.parent / "libexec"), "/usr/local/libexec"))
from ai_branding import render as render_ai_name
import storage_health
import cn_tripwire_status
import chart_catalog
import case_controls

#!/usr/bin/python3
import collections, datetime, html, http.server, json, math, pathlib, sqlite3, time, urllib.parse, os, tempfile, threading
from benchmarks import payload as benchmark_payload
import gpu_controls
import fan_current
import psu_current

ROOT = pathlib.Path("/opt/hal-dashboard")
DB = "/var/lib/hal-monitor/history.sqlite3"


def load_sensor_names(path):
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"devices": {}, "channels": {}}
    if not isinstance(data, dict):
        return {"devices": {}, "channels": {}}
    return {
        section: (
            {key: value for key, value in data[section].items() if isinstance(value, str)}
            if isinstance(data.get(section), dict)
            else {}
        )
        for section in ("devices", "channels")
    }


NAMES = load_sensor_names(ROOT / "sensor-names.json")


def sensor_name(sensor):
    parts = sensor.removeprefix("/sys/class/hwmon/").split("/")
    if len(parts) < 3:
        return sensor
    hwmon, driver = parts[:2]
    channel = "/".join(parts[2:])
    device = NAMES["devices"].get(hwmon + "/" + driver, driver.upper())
    label = NAMES["channels"].get(driver + "/" + channel, channel)
    if driver == "nct6799" and channel.startswith("fan") and label == channel:
        label = "Fan header " + channel[3:] + " (connection unconfirmed)"
    elif driver == "nct6799" and channel.startswith("AUXTIN"):
        label = "Auxiliary sensor " + channel[6:] + " (unmapped)"
    return device + " · " + label


PHYSICAL_FAN_NAMES = {
    "CHA_FAN1": "Rear case fan",
    "CHA_FAN2": "Empty",
    "CHA_FAN3": "Front lower",
    "CHA_FAN4": "Front top",
    "CHA_FAN5": "Front middle",
    "CPU_OPT": "CPU cooler fan",
    "CPU_FAN": "CPU fan header",
    "W_PUMP+": "Water pump",
}


def display_sensor_name(sensor):
    name = sensor_name(sensor)
    if name.startswith("Motherboard BMC · "):
        return PHYSICAL_FAN_NAMES.get(name.split(" · ")[-1], name)
    return name


FAN_POSITIONS = ("rear", "front_top", "front_middle", "front_bottom")
SETTINGS_PATH = pathlib.Path("/var/lib/hal-monitor/airflow-settings.json")
SETTINGS_LOCK = threading.Lock()


def idle_settings():
    try:
        saved = json.loads(SETTINGS_PATH.read_text())
        if not isinstance(saved, dict):
            saved = {}
    except (OSError, ValueError):
        saved = {}
    default = saved.get("idle_percent", 30)
    if type(default) is not int or default not in range(10, 101, 10):
        default = 30
    values = saved.get("fans", {})
    if not isinstance(values, dict):
        values = {}
    fans = {}
    for name in FAN_POSITIONS:
        value = values.get(name, default)
        fans[name] = value if type(value) is int and value in range(10, 101, 10) else default
    return {"idle_percent": default, "fans": fans}


class Handler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        if urllib.parse.urlsplit(self.path).path == "/api/case-fans":
            case_controls.post(self)
            return
        if urllib.parse.urlsplit(self.path).path == "/api/gpu-fans":
            gpu_controls.post(self)
            return
        if urllib.parse.urlsplit(self.path).path != "/api/airflow/idle":
            self.send_error(404)
            return
        if self.headers.get("Origin") not in (None, "http://" + self.headers.get("Host", "")):
            self.send_json(403, {"error": "Use the HAL monitor page to change this setting."})
            return
        try:
            length = int(self.headers.get("Content-Length", "0"))
            if not 0 < length <= 1024 or self.headers.get_content_type() != "application/json":
                raise ValueError()
            body = json.loads(self.rfile.read(length))
            value = body["idle_percent"]
            fan = body.get("fan")
            if type(value) is not int or value not in range(10, 101, 10):
                raise ValueError()
            if fan is not None and fan not in FAN_POSITIONS:
                raise ValueError()
        except (ValueError, KeyError, TypeError, AttributeError):
            self.send_json(
                400, {"error": "Choose a case-fan position and 10% through 100% in 10% steps."}
            )
            return
        temporary = None
        try:
            with SETTINGS_LOCK:
                saved = idle_settings()
                if fan is None:
                    saved = {"idle_percent": value, "fans": dict.fromkeys(FAN_POSITIONS, value)}
                else:
                    saved["fans"][fan] = value
                with tempfile.NamedTemporaryFile(
                    mode="w", dir=SETTINGS_PATH.parent, delete=False
                ) as stream:
                    temporary = pathlib.Path(stream.name)
                    json.dump(saved, stream)
                    stream.flush()
                    os.fsync(stream.fileno())
                    os.fchmod(stream.fileno(), 0o644)
                temporary.replace(SETTINGS_PATH)
            self.send_json(200, saved)
        except OSError:
            self.send_json(503, {"error": "Unable to save the idle setting."})
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)

    def do_GET(self):
        url = urllib.parse.urlsplit(self.path)
        if url.path == "/llama/benchmark-results":
            self.send_response(307)
            self.send_header("Location", "https://192.0.2.10:8443/llama/benchmark-results")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if url.path == "/api/hardware-inventory":
            import hardware_inventory

            try:
                self.send_json(200, hardware_inventory.status())
            except (OSError, ValueError, TypeError, KeyError):
                self.send_json(503, {"error": "Hardware inventory unavailable"})
            return
        if url.path == "/api/storage-health":
            storage_health.get(self)
            return
        if url.path == "/api/cn-tripwire":
            origin = self.headers.get("Origin")
            allowed = os.environ.get("AI_CONTROLS_TRIPWIRE_ORIGINS", "").split(",")
            cors = {"Access-Control-Allow-Origin": origin, "Vary": "Origin"} if origin and origin in allowed else None
            self.send_json(200, cn_tripwire_status.snapshot(), headers=cors)
            return
        if url.path == "/api/case-fans":
            case_controls.get(self)
            return
        if url.path == "/api/psu-current":
            psu_current.get(self)
            return
        if url.path == "/api/fan-current":
            fan_current.get(self, sensor_name)
            return
        if url.path == "/api/gpu-fans":
            gpu_controls.get(self)
            return
        if url.path == "/api/coding-concurrent":
            try:
                d = json.loads(
                    pathlib.Path(
                        "/scratch/b65-model-testing/coding-concurrent-20261116-070555/results.json"
                    ).read_text()
                )
                rows = d.pop("requests", [])
                d["completed_requests"] = sum(x["state"] == "complete" for x in rows)
                d["incomplete_requests"] = sum(x["state"] != "complete" for x in rows)
                comparisons = [dict(d)]
                try:
                    other = json.loads(
                        pathlib.Path(
                            "/scratch/b65-model-testing/coding-concurrent-20261116-072432/results.json"
                        ).read_text()
                    )
                    rr = other.pop("requests", [])
                    other["completed_requests"] = sum(x["state"] == "complete" for x in rr)
                    other["incomplete_requests"] = sum(x["state"] != "complete" for x in rr)
                    comparisons.append(other)
                except (OSError, ValueError):
                    pass
                try:
                    single = json.loads(
                        pathlib.Path(
                            "/scratch/b65-model-testing/coding-concurrent-20261116-080855/results.json"
                        ).read_text()
                    )
                    rr = single.pop("requests", [])
                    single["completed_requests"] = sum(x["state"] == "complete" for x in rr)
                    single["incomplete_requests"] = sum(x["state"] != "complete" for x in rr)
                    comparisons.append(single)
                except (OSError, ValueError):
                    pass
                d["comparisons"] = comparisons
                self.send_json(200, d)
            except (OSError, ValueError):
                self.send_json(200, {"state": "unavailable"})
            return
        if url.path == "/api/b65-sustained":
            try:
                self.send_json(
                    200,
                    json.loads(pathlib.Path("/var/lib/hal-monitor/b65-sustained.json").read_text()),
                )
            except (OSError, ValueError):
                self.send_json(200, {"state": "preparing", "runs": []})
            return
        if url.path == "/api/benchmark-state":
            try:
                state = json.loads(
                    pathlib.Path("/var/lib/hal-monitor/benchmark-state.json").read_text()
                )
            except (OSError, ValueError):
                state = {"running": False}
            state["running"] = bool(state.get("running") and state.get("expires", 0) > time.time())
            self.send_json(200, state)
            return
        if url.path == "/api/airflow/idle":
            self.send_json(200, idle_settings())
            return
        if url.path == "/api/airflow":
            try:
                self.send_json(
                    200, json.loads(pathlib.Path("/var/lib/hal-monitor/airflow.json").read_text())
                )
            except (OSError, ValueError):
                self.send_json(503, {"error": "Airflow state unavailable"})
            return
        if url.path == "/api/calibration":
            try:
                cal = json.loads(pathlib.Path("/var/lib/hal-monitor/calibration.json").read_text())
                if cal.get("running"):
                    lines = (pathlib.Path(cal["run"]) / "samples.jsonl").read_text().splitlines()
                    if lines:
                        cal["live_rpm"] = json.loads(lines[-1])["rpm"]
                self.send_json(200, cal)
            except (OSError, ValueError):
                self.send_json(200, {"running": False})
            return
        if url.path == "/api/local-ai":
            try:
                d = json.loads(pathlib.Path("/var/lib/hal-worker/status.json").read_text())
                fresh = time.time() - d.get("time", 0) < 30
                self.send_json(
                    200,
                    {
                        "worker_state": d.get("state", "unknown") if fresh else "stale",
                        "current_job": None,
                        "queue_jobs": [],
                        "scope": "Isolated worker; authenticated access required for task details.",
                    },
                )
            except (OSError, ValueError):
                self.send_json(503, {"error": "Worker status unavailable"})
            return
        if url.path == "/api/standardized-benchmarks":
            try:
                data = json.loads(
                    pathlib.Path("/var/lib/hal-benchmarks/standardized/latest.json").read_text(
                        encoding="utf-8"
                    )
                )
            except FileNotFoundError:
                data = {"suites": []}
            except (OSError, ValueError):
                return self.send_json(503, {"error": "Benchmark results unavailable"})
            return self.send_json(200, data)
        if url.path == "/api/benchmarks":
            self.send_json(200, benchmark_payload())
            return
        if url.path == "/api/history":
            try:
                q = urllib.parse.parse_qs(url.query)
                hours = float(q.get("hours", ["24"])[0])
                end = int(q.get("end", [str(int(time.time()))])[0])
                if (
                    not math.isfinite(hours)
                    or not 1 / 60 <= hours <= 87600
                    or not 0 < end <= time.time() + 60
                ):
                    raise ValueError()
                start = end - int(hours * 3600)
                bucket = max(60, math.ceil(hours * 3600 / 1440))
                with sqlite3.connect("file:" + DB + "?mode=ro", uri=True, timeout=10) as db:
                    db.execute("PRAGMA query_only=ON")
                    grouped = collections.defaultdict(list)
                    for ts, sensor, kind, value in db.execute(
                        "SELECT (ts/?)*?,sensor,kind,avg(value) FROM readings WHERE ts>=? AND ts<=? GROUP BY sensor,kind,ts/? ORDER BY sensor,ts/?",
                        (bucket, bucket, start, end, bucket, bucket),
                    ):
                        grouped[(sensor, kind)].append([ts, value])
                    latest = db.execute(
                        "SELECT ts,health FROM samples ORDER BY ts DESC LIMIT 1"
                    ).fetchone()
                    bounds = db.execute("SELECT min(ts),max(ts),count(*) FROM samples").fetchone()
                storage = chart_catalog.inventory()
                payload = {
                    "start": start,
                    "end": end,
                    "bucket": bucket,
                    "latest": latest,
                    "retained": bounds,
                    "series": [
                        item
                        for (s, k), p in grouped.items()
                        if (item := chart_catalog.series(s, k, p, sensor_name, storage)) is not None
                    ],
                    "storage_inventory": storage,
                }
                events = pathlib.Path("/var/lib/hal-monitor/airflow-events.sqlite3")
                payload["fan_events"] = []
                if events.exists():
                    with sqlite3.connect(
                        "file:" + str(events) + "?mode=ro", uri=True, timeout=5
                    ) as db:
                        payload["fan_events"] = [
                            {
                                "time": t,
                                "fan": f,
                                "old": o,
                                "new": n,
                                "reason": r,
                                "sensors": json.loads(v),
                            }
                            for t, f, o, n, r, v in db.execute(
                                "SELECT ts,fan,old,new,reason,sensors FROM changes WHERE ts>=? AND ts<=? ORDER BY ts DESC LIMIT 2000",
                                (start, end),
                            )
                        ]
                self.send_json(200, payload)
            except (ValueError, OverflowError):
                self.send_json(400, {"error": "Invalid history range"})
            except Exception:
                self.send_json(503, {"error": "History temporarily unavailable"})
            return
        files = {
            "/b65-sustained": "b65-sustained.html",
            "/b65-sustained.js": "b65-sustained.js",
            "/benchmarks": "benchmarks.html",
            "/standardized-benchmarks": "standardized-benchmarks.html",
            "/standardized-benchmarks.js": "standardized-benchmarks.js",
            "/benchmarks/": "benchmarks.html",
            "/benchmarks.js": "benchmarks.js",
            "/benchmarks.css": "benchmarks.css",
            "/": "index.html",
            "/app.js": "app.js",
            "/history-refresh.js": "history-refresh.js",
            "/hardware-inventory.js": "hardware-inventory.js",
            "/style.css": "style.css",
        }
        files.update(
            {
                "/hal-comparison": "hal-comparison/index.html",
                "/hal-comparison/": "hal-comparison/index.html",
                "/hal-comparison/evaluation.txt": "hal-comparison/evaluation.txt",
                "/hal-comparison/report.css": "hal-comparison/report.css",
                "/hal-comparison/task.txt": "hal-comparison/task.txt",
                "/hal-comparison/hal-solution.txt": "hal-comparison/hal-solution.txt",
                "/hal-comparison/codex-solution.txt": "hal-comparison/codex-solution.txt",
                "/hal-comparison/hardware-evidence.txt": "hal-comparison/hardware-evidence.txt",
                "/hal-comparison/hal-revision.txt": "hal-comparison/hal-revision.txt",
            }
        )
        files.update(
            {
                "/hal-comparison/controls-hal.txt": "hal-comparison/controls-hal.txt",
                "/hal-comparison/case-hal.txt": "hal-comparison/case-hal.txt",
                "/hal-comparison/controls-task.txt": "hal-comparison/controls-task.txt",
                "/hal-comparison/controls-codex.txt": "hal-comparison/controls-codex.txt",
                "/hal-comparison/controls-hal.html": "hal-comparison/controls-hal.html",
                "/hal-comparison/controls-codex.html": "hal-comparison/controls-codex.html",
                "/hal-comparison/case-hal.html": "hal-comparison/case-hal.html",
                "/hal-comparison/fan-test.html": "hal-comparison/fan-test.html",
            }
        )
        files["/gpu-controls.js"] = "gpu-controls.js"
        files.update(
            {
                "/hal-comparison/gpu-automatic-curve-hal.txt": "hal-comparison/gpu-automatic-curve-hal.txt",
                "/hal-comparison/gpu-automatic-curve-task.txt": "hal-comparison/gpu-automatic-curve-task.txt",
                "/hal-comparison/gpu-automatic-curve-codex.txt": "hal-comparison/gpu-automatic-curve-codex.txt",
                "/hal-comparison/gpu-automatic-curve-hal.html": "hal-comparison/gpu-automatic-curve-hal.html",
                "/hal-comparison/gpu-automatic-curve-codex.html": "hal-comparison/gpu-automatic-curve-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/psu-smbus-hal.txt": "hal-comparison/psu-smbus-hal.txt",
                "/hal-comparison/psu-smbus-task.txt": "hal-comparison/psu-smbus-task.txt",
                "/hal-comparison/psu-smbus-codex.txt": "hal-comparison/psu-smbus-codex.txt",
                "/hal-comparison/psu-smbus-hal.html": "hal-comparison/psu-smbus-hal.html",
                "/hal-comparison/psu-smbus-codex.html": "hal-comparison/psu-smbus-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/laptop-local-ai-hal.txt": "hal-comparison/laptop-local-ai-hal.txt",
                "/hal-comparison/laptop-local-ai-task.txt": "hal-comparison/laptop-local-ai-task.txt",
                "/hal-comparison/laptop-local-ai-codex.txt": "hal-comparison/laptop-local-ai-codex.txt",
                "/hal-comparison/laptop-local-ai-hal.html": "hal-comparison/laptop-local-ai-hal.html",
                "/hal-comparison/laptop-local-ai-codex.html": "hal-comparison/laptop-local-ai-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/laptop-matched-benchmark-hal.txt": "hal-comparison/laptop-matched-benchmark-hal.txt",
                "/hal-comparison/laptop-matched-benchmark-task.txt": "hal-comparison/laptop-matched-benchmark-task.txt",
                "/hal-comparison/laptop-matched-benchmark-codex.txt": "hal-comparison/laptop-matched-benchmark-codex.txt",
                "/hal-comparison/laptop-matched-benchmark-hal.html": "hal-comparison/laptop-matched-benchmark-hal.html",
                "/hal-comparison/laptop-matched-benchmark-codex.html": "hal-comparison/laptop-matched-benchmark-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/dashboard-current-fan-rpm-hal.txt": "hal-comparison/dashboard-current-fan-rpm-hal.txt",
                "/hal-comparison/dashboard-current-fan-rpm-task.txt": "hal-comparison/dashboard-current-fan-rpm-task.txt",
                "/hal-comparison/dashboard-current-fan-rpm-codex.txt": "hal-comparison/dashboard-current-fan-rpm-codex.txt",
                "/hal-comparison/dashboard-current-fan-rpm-hal.html": "hal-comparison/dashboard-current-fan-rpm-hal.html",
                "/hal-comparison/dashboard-current-fan-rpm-codex.html": "hal-comparison/dashboard-current-fan-rpm-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/gpu-fan-boot-repair-hal.txt": "hal-comparison/gpu-fan-boot-repair-hal.txt",
                "/hal-comparison/gpu-fan-boot-repair-task.txt": "hal-comparison/gpu-fan-boot-repair-task.txt",
                "/hal-comparison/gpu-fan-boot-repair-codex.txt": "hal-comparison/gpu-fan-boot-repair-codex.txt",
                "/hal-comparison/gpu-fan-boot-repair-hal.html": "hal-comparison/gpu-fan-boot-repair-hal.html",
                "/hal-comparison/gpu-fan-boot-repair-codex.html": "hal-comparison/gpu-fan-boot-repair-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/updated-kernel-fan-compatibility-hal.txt": "hal-comparison/updated-kernel-fan-compatibility-hal.txt",
                "/hal-comparison/updated-kernel-fan-compatibility-task.txt": "hal-comparison/updated-kernel-fan-compatibility-task.txt",
                "/hal-comparison/updated-kernel-fan-compatibility-codex.txt": "hal-comparison/updated-kernel-fan-compatibility-codex.txt",
                "/hal-comparison/updated-kernel-fan-compatibility-hal.html": "hal-comparison/updated-kernel-fan-compatibility-hal.html",
                "/hal-comparison/updated-kernel-fan-compatibility-codex.html": "hal-comparison/updated-kernel-fan-compatibility-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/standard-kernel-preference-hal.txt": "hal-comparison/standard-kernel-preference-hal.txt",
                "/hal-comparison/standard-kernel-preference-task.txt": "hal-comparison/standard-kernel-preference-task.txt",
                "/hal-comparison/standard-kernel-preference-codex.txt": "hal-comparison/standard-kernel-preference-codex.txt",
                "/hal-comparison/standard-kernel-preference-hal.html": "hal-comparison/standard-kernel-preference-hal.html",
                "/hal-comparison/standard-kernel-preference-codex.html": "hal-comparison/standard-kernel-preference-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/standard-kernel-b65-fan-port-hal.txt": "hal-comparison/standard-kernel-b65-fan-port-hal.txt",
                "/hal-comparison/standard-kernel-b65-fan-port-task.txt": "hal-comparison/standard-kernel-b65-fan-port-task.txt",
                "/hal-comparison/standard-kernel-b65-fan-port-codex.txt": "hal-comparison/standard-kernel-b65-fan-port-codex.txt",
                "/hal-comparison/standard-kernel-b65-fan-port-hal.html": "hal-comparison/standard-kernel-b65-fan-port-hal.html",
                "/hal-comparison/standard-kernel-b65-fan-port-codex.html": "hal-comparison/standard-kernel-b65-fan-port-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/case-fan-header-mapping-standard-kernel-hal.txt": "hal-comparison/case-fan-header-mapping-standard-kernel-hal.txt",
                "/hal-comparison/case-fan-header-mapping-standard-kernel-task.txt": "hal-comparison/case-fan-header-mapping-standard-kernel-task.txt",
                "/hal-comparison/case-fan-header-mapping-standard-kernel-codex.txt": "hal-comparison/case-fan-header-mapping-standard-kernel-codex.txt",
                "/hal-comparison/case-fan-header-mapping-standard-kernel-hal.html": "hal-comparison/case-fan-header-mapping-standard-kernel-hal.html",
                "/hal-comparison/case-fan-header-mapping-standard-kernel-codex.html": "hal-comparison/case-fan-header-mapping-standard-kernel-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/psu-usb-driver-selection-hal.txt": "hal-comparison/psu-usb-driver-selection-hal.txt",
                "/hal-comparison/psu-usb-driver-selection-task.txt": "hal-comparison/psu-usb-driver-selection-task.txt",
                "/hal-comparison/psu-usb-driver-selection-codex.txt": "hal-comparison/psu-usb-driver-selection-codex.txt",
                "/hal-comparison/psu-usb-driver-selection-hal.html": "hal-comparison/psu-usb-driver-selection-hal.html",
                "/hal-comparison/psu-usb-driver-selection-codex.html": "hal-comparison/psu-usb-driver-selection-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/gpu-fan-minimum-and-rpm-hal.txt": "hal-comparison/gpu-fan-minimum-and-rpm-hal.txt",
                "/hal-comparison/gpu-fan-minimum-and-rpm-task.txt": "hal-comparison/gpu-fan-minimum-and-rpm-task.txt",
                "/hal-comparison/gpu-fan-minimum-and-rpm-codex.txt": "hal-comparison/gpu-fan-minimum-and-rpm-codex.txt",
                "/hal-comparison/gpu-fan-minimum-and-rpm-hal.html": "hal-comparison/gpu-fan-minimum-and-rpm-hal.html",
                "/hal-comparison/gpu-fan-minimum-and-rpm-codex.html": "hal-comparison/gpu-fan-minimum-and-rpm-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/psu-dashboard-and-chassis-dropdowns-hal.txt": "hal-comparison/psu-dashboard-and-chassis-dropdowns-hal.txt",
                "/hal-comparison/psu-dashboard-and-chassis-dropdowns-task.txt": "hal-comparison/psu-dashboard-and-chassis-dropdowns-task.txt",
                "/hal-comparison/psu-dashboard-and-chassis-dropdowns-codex.txt": "hal-comparison/psu-dashboard-and-chassis-dropdowns-codex.txt",
                "/hal-comparison/psu-dashboard-and-chassis-dropdowns-hal.html": "hal-comparison/psu-dashboard-and-chassis-dropdowns-hal.html",
                "/hal-comparison/psu-dashboard-and-chassis-dropdowns-codex.html": "hal-comparison/psu-dashboard-and-chassis-dropdowns-codex.html",
            }
        )
        files.update({"/psu-current.js": "psu-current.js"})
        files.update(
            {
                "/hal-comparison/psu-usb-report6-investigation-hal.txt": "hal-comparison/psu-usb-report6-investigation-hal.txt",
                "/hal-comparison/psu-usb-report6-investigation-task.txt": "hal-comparison/psu-usb-report6-investigation-task.txt",
                "/hal-comparison/psu-usb-report6-investigation-codex.txt": "hal-comparison/psu-usb-report6-investigation-codex.txt",
                "/hal-comparison/psu-usb-report6-investigation-hal.html": "hal-comparison/psu-usb-report6-investigation-hal.html",
                "/hal-comparison/psu-usb-report6-investigation-codex.html": "hal-comparison/psu-usb-report6-investigation-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/psu-provisional-fan-monitor-hal.txt": "hal-comparison/psu-provisional-fan-monitor-hal.txt",
                "/hal-comparison/psu-provisional-fan-monitor-task.txt": "hal-comparison/psu-provisional-fan-monitor-task.txt",
                "/hal-comparison/psu-provisional-fan-monitor-codex.txt": "hal-comparison/psu-provisional-fan-monitor-codex.txt",
                "/hal-comparison/psu-provisional-fan-monitor-hal.html": "hal-comparison/psu-provisional-fan-monitor-hal.html",
                "/hal-comparison/psu-provisional-fan-monitor-codex.html": "hal-comparison/psu-provisional-fan-monitor-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/os-owned-case-fan-control-hal.txt": "hal-comparison/os-owned-case-fan-control-hal.txt",
                "/hal-comparison/os-owned-case-fan-control-task.txt": "hal-comparison/os-owned-case-fan-control-task.txt",
                "/hal-comparison/os-owned-case-fan-control-codex.txt": "hal-comparison/os-owned-case-fan-control-codex.txt",
                "/hal-comparison/os-owned-case-fan-control-hal.html": "hal-comparison/os-owned-case-fan-control-hal.html",
                "/hal-comparison/os-owned-case-fan-control-codex.html": "hal-comparison/os-owned-case-fan-control-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/dashboard-fluid-width-hal.txt": "hal-comparison/dashboard-fluid-width-hal.txt",
                "/hal-comparison/dashboard-fluid-width-task.txt": "hal-comparison/dashboard-fluid-width-task.txt",
                "/hal-comparison/dashboard-fluid-width-codex.txt": "hal-comparison/dashboard-fluid-width-codex.txt",
                "/hal-comparison/dashboard-fluid-width-hal.html": "hal-comparison/dashboard-fluid-width-hal.html",
                "/hal-comparison/dashboard-fluid-width-codex.html": "hal-comparison/dashboard-fluid-width-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/physical-fan-names-hal.txt": "hal-comparison/physical-fan-names-hal.txt",
                "/hal-comparison/physical-fan-names-task.txt": "hal-comparison/physical-fan-names-task.txt",
                "/hal-comparison/physical-fan-names-codex.txt": "hal-comparison/physical-fan-names-codex.txt",
                "/hal-comparison/physical-fan-names-hal.html": "hal-comparison/physical-fan-names-hal.html",
                "/hal-comparison/physical-fan-names-codex.html": "hal-comparison/physical-fan-names-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/cpu-fan-identification-test-hal.txt": "hal-comparison/cpu-fan-identification-test-hal.txt",
                "/hal-comparison/cpu-fan-identification-test-task.txt": "hal-comparison/cpu-fan-identification-test-task.txt",
                "/hal-comparison/cpu-fan-identification-test-codex.txt": "hal-comparison/cpu-fan-identification-test-codex.txt",
                "/hal-comparison/cpu-fan-identification-test-hal.html": "hal-comparison/cpu-fan-identification-test-hal.html",
                "/hal-comparison/cpu-fan-identification-test-codex.html": "hal-comparison/cpu-fan-identification-test-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/unified-cooling-daemon-hal.txt": "hal-comparison/unified-cooling-daemon-hal.txt",
                "/hal-comparison/unified-cooling-daemon-task.txt": "hal-comparison/unified-cooling-daemon-task.txt",
                "/hal-comparison/unified-cooling-daemon-codex.txt": "hal-comparison/unified-cooling-daemon-codex.txt",
                "/hal-comparison/unified-cooling-daemon-hal.html": "hal-comparison/unified-cooling-daemon-hal.html",
                "/hal-comparison/unified-cooling-daemon-codex.html": "hal-comparison/unified-cooling-daemon-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/dashboard-separated-hardware-charts-hal.txt": "hal-comparison/dashboard-separated-hardware-charts-hal.txt",
                "/hal-comparison/dashboard-separated-hardware-charts-task.txt": "hal-comparison/dashboard-separated-hardware-charts-task.txt",
                "/hal-comparison/dashboard-separated-hardware-charts-codex.txt": "hal-comparison/dashboard-separated-hardware-charts-codex.txt",
                "/hal-comparison/dashboard-separated-hardware-charts-hal.html": "hal-comparison/dashboard-separated-hardware-charts-hal.html",
                "/hal-comparison/dashboard-separated-hardware-charts-codex.html": "hal-comparison/dashboard-separated-hardware-charts-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/storage-incomplete-alert-hal.txt": "hal-comparison/storage-incomplete-alert-hal.txt",
                "/hal-comparison/storage-incomplete-alert-task.txt": "hal-comparison/storage-incomplete-alert-task.txt",
                "/hal-comparison/storage-incomplete-alert-codex.txt": "hal-comparison/storage-incomplete-alert-codex.txt",
                "/hal-comparison/storage-incomplete-alert-hal.html": "hal-comparison/storage-incomplete-alert-hal.html",
                "/hal-comparison/storage-incomplete-alert-codex.html": "hal-comparison/storage-incomplete-alert-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/ten-minute-dual-b65-ai-test-hal.txt": "hal-comparison/ten-minute-dual-b65-ai-test-hal.txt",
                "/hal-comparison/ten-minute-dual-b65-ai-test-task.txt": "hal-comparison/ten-minute-dual-b65-ai-test-task.txt",
                "/hal-comparison/ten-minute-dual-b65-ai-test-codex.txt": "hal-comparison/ten-minute-dual-b65-ai-test-codex.txt",
                "/hal-comparison/ten-minute-dual-b65-ai-test-hal.html": "hal-comparison/ten-minute-dual-b65-ai-test-hal.html",
                "/hal-comparison/ten-minute-dual-b65-ai-test-codex.html": "hal-comparison/ten-minute-dual-b65-ai-test-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/one-hour-dual-gpu-coding-test-hal.txt": "hal-comparison/one-hour-dual-gpu-coding-test-hal.txt",
                "/hal-comparison/one-hour-dual-gpu-coding-test-task.txt": "hal-comparison/one-hour-dual-gpu-coding-test-task.txt",
                "/hal-comparison/one-hour-dual-gpu-coding-test-codex.txt": "hal-comparison/one-hour-dual-gpu-coding-test-codex.txt",
                "/hal-comparison/one-hour-dual-gpu-coding-test-hal.html": "hal-comparison/one-hour-dual-gpu-coding-test-hal.html",
                "/hal-comparison/one-hour-dual-gpu-coding-test-codex.html": "hal-comparison/one-hour-dual-gpu-coding-test-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/psu-total-wattage-graph-hal.txt": "hal-comparison/psu-total-wattage-graph-hal.txt",
                "/hal-comparison/psu-total-wattage-graph-task.txt": "hal-comparison/psu-total-wattage-graph-task.txt",
                "/hal-comparison/psu-total-wattage-graph-codex.txt": "hal-comparison/psu-total-wattage-graph-codex.txt",
                "/hal-comparison/psu-total-wattage-graph-hal.html": "hal-comparison/psu-total-wattage-graph-hal.html",
                "/hal-comparison/psu-total-wattage-graph-codex.html": "hal-comparison/psu-total-wattage-graph-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/utilization-stacked-power-hal.txt": "hal-comparison/utilization-stacked-power-hal.txt",
                "/hal-comparison/utilization-stacked-power-task.txt": "hal-comparison/utilization-stacked-power-task.txt",
                "/hal-comparison/utilization-stacked-power-codex.txt": "hal-comparison/utilization-stacked-power-codex.txt",
                "/hal-comparison/utilization-stacked-power-hal.html": "hal-comparison/utilization-stacked-power-hal.html",
                "/hal-comparison/utilization-stacked-power-codex.html": "hal-comparison/utilization-stacked-power-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/conversation-delete-button-hal.txt": "hal-comparison/conversation-delete-button-hal.txt",
                "/hal-comparison/conversation-delete-button-task.txt": "hal-comparison/conversation-delete-button-task.txt",
                "/hal-comparison/conversation-delete-button-codex.txt": "hal-comparison/conversation-delete-button-codex.txt",
                "/hal-comparison/conversation-delete-button-hal.html": "hal-comparison/conversation-delete-button-hal.html",
                "/hal-comparison/conversation-delete-button-codex.html": "hal-comparison/conversation-delete-button-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/conversation-stop-and-create-selection-hal.txt": "hal-comparison/conversation-stop-and-create-selection-hal.txt",
                "/hal-comparison/conversation-stop-and-create-selection-task.txt": "hal-comparison/conversation-stop-and-create-selection-task.txt",
                "/hal-comparison/conversation-stop-and-create-selection-codex.txt": "hal-comparison/conversation-stop-and-create-selection-codex.txt",
                "/hal-comparison/conversation-stop-and-create-selection-hal.html": "hal-comparison/conversation-stop-and-create-selection-hal.html",
                "/hal-comparison/conversation-stop-and-create-selection-codex.html": "hal-comparison/conversation-stop-and-create-selection-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/new-project-workspace-permissions-hal.txt": "hal-comparison/new-project-workspace-permissions-hal.txt",
                "/hal-comparison/new-project-workspace-permissions-task.txt": "hal-comparison/new-project-workspace-permissions-task.txt",
                "/hal-comparison/new-project-workspace-permissions-codex.txt": "hal-comparison/new-project-workspace-permissions-codex.txt",
                "/hal-comparison/new-project-workspace-permissions-hal.html": "hal-comparison/new-project-workspace-permissions-hal.html",
                "/hal-comparison/new-project-workspace-permissions-codex.html": "hal-comparison/new-project-workspace-permissions-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/chat-attachments-code-blocks-hal.txt": "hal-comparison/chat-attachments-code-blocks-hal.txt",
                "/hal-comparison/chat-attachments-code-blocks-task.txt": "hal-comparison/chat-attachments-code-blocks-task.txt",
                "/hal-comparison/chat-attachments-code-blocks-codex.txt": "hal-comparison/chat-attachments-code-blocks-codex.txt",
                "/hal-comparison/chat-attachments-code-blocks-hal.html": "hal-comparison/chat-attachments-code-blocks-hal.html",
                "/hal-comparison/chat-attachments-code-blocks-codex.html": "hal-comparison/chat-attachments-code-blocks-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/raid-5tb-member-readd-hal.txt": "hal-comparison/raid-5tb-member-readd-hal.txt",
                "/hal-comparison/raid-5tb-member-readd-task.txt": "hal-comparison/raid-5tb-member-readd-task.txt",
                "/hal-comparison/raid-5tb-member-readd-codex.txt": "hal-comparison/raid-5tb-member-readd-codex.txt",
                "/hal-comparison/raid-5tb-member-readd-hal.html": "hal-comparison/raid-5tb-member-readd-hal.html",
                "/hal-comparison/raid-5tb-member-readd-codex.html": "hal-comparison/raid-5tb-member-readd-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/sn850x-pcie-aspm-diagnosis-hal.txt": "hal-comparison/sn850x-pcie-aspm-diagnosis-hal.txt",
                "/hal-comparison/sn850x-pcie-aspm-diagnosis-task.txt": "hal-comparison/sn850x-pcie-aspm-diagnosis-task.txt",
                "/hal-comparison/sn850x-pcie-aspm-diagnosis-codex.txt": "hal-comparison/sn850x-pcie-aspm-diagnosis-codex.txt",
                "/hal-comparison/sn850x-pcie-aspm-diagnosis-hal.html": "hal-comparison/sn850x-pcie-aspm-diagnosis-hal.html",
                "/hal-comparison/sn850x-pcie-aspm-diagnosis-codex.html": "hal-comparison/sn850x-pcie-aspm-diagnosis-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/bmc-case-fan-nuisance-alerts-hal.txt": "hal-comparison/bmc-case-fan-nuisance-alerts-hal.txt",
                "/hal-comparison/bmc-case-fan-nuisance-alerts-task.txt": "hal-comparison/bmc-case-fan-nuisance-alerts-task.txt",
                "/hal-comparison/bmc-case-fan-nuisance-alerts-codex.txt": "hal-comparison/bmc-case-fan-nuisance-alerts-codex.txt",
                "/hal-comparison/bmc-case-fan-nuisance-alerts-hal.html": "hal-comparison/bmc-case-fan-nuisance-alerts-hal.html",
                "/hal-comparison/bmc-case-fan-nuisance-alerts-codex.html": "hal-comparison/bmc-case-fan-nuisance-alerts-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/commit-permissions-tablet-layout-hal.txt": "hal-comparison/commit-permissions-tablet-layout-hal.txt",
                "/hal-comparison/commit-permissions-tablet-layout-task.txt": "hal-comparison/commit-permissions-tablet-layout-task.txt",
                "/hal-comparison/commit-permissions-tablet-layout-codex.txt": "hal-comparison/commit-permissions-tablet-layout-codex.txt",
                "/hal-comparison/commit-permissions-tablet-layout-hal.html": "hal-comparison/commit-permissions-tablet-layout-hal.html",
                "/hal-comparison/commit-permissions-tablet-layout-codex.html": "hal-comparison/commit-permissions-tablet-layout-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/ol9-readonly-hardware-lab-hal.txt": "hal-comparison/ol9-readonly-hardware-lab-hal.txt",
                "/hal-comparison/ol9-readonly-hardware-lab-task.txt": "hal-comparison/ol9-readonly-hardware-lab-task.txt",
                "/hal-comparison/ol9-readonly-hardware-lab-codex.txt": "hal-comparison/ol9-readonly-hardware-lab-codex.txt",
                "/hal-comparison/ol9-readonly-hardware-lab-hal.html": "hal-comparison/ol9-readonly-hardware-lab-hal.html",
                "/hal-comparison/ol9-readonly-hardware-lab-codex.html": "hal-comparison/ol9-readonly-hardware-lab-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/ol9-lab-outbound-updates-hal.txt": "hal-comparison/ol9-lab-outbound-updates-hal.txt",
                "/hal-comparison/ol9-lab-outbound-updates-task.txt": "hal-comparison/ol9-lab-outbound-updates-task.txt",
                "/hal-comparison/ol9-lab-outbound-updates-codex.txt": "hal-comparison/ol9-lab-outbound-updates-codex.txt",
                "/hal-comparison/ol9-lab-outbound-updates-hal.html": "hal-comparison/ol9-lab-outbound-updates-hal.html",
                "/hal-comparison/ol9-lab-outbound-updates-codex.html": "hal-comparison/ol9-lab-outbound-updates-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/chat-followup-steering-hal.txt": "hal-comparison/chat-followup-steering-hal.txt",
                "/hal-comparison/chat-followup-steering-task.txt": "hal-comparison/chat-followup-steering-task.txt",
                "/hal-comparison/chat-followup-steering-codex.txt": "hal-comparison/chat-followup-steering-codex.txt",
                "/hal-comparison/chat-followup-steering-hal.html": "hal-comparison/chat-followup-steering-hal.html",
                "/hal-comparison/chat-followup-steering-codex.html": "hal-comparison/chat-followup-steering-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/status-relative-font-controls-hal.txt": "hal-comparison/status-relative-font-controls-hal.txt",
                "/hal-comparison/status-relative-font-controls-task.txt": "hal-comparison/status-relative-font-controls-task.txt",
                "/hal-comparison/status-relative-font-controls-codex.txt": "hal-comparison/status-relative-font-controls-codex.txt",
                "/hal-comparison/status-relative-font-controls-hal.html": "hal-comparison/status-relative-font-controls-hal.html",
                "/hal-comparison/status-relative-font-controls-codex.html": "hal-comparison/status-relative-font-controls-codex.html",
            }
        )
        files["/status-font-controls.js"] = "status-font-controls.js"
        files.update(
            {
                "/hal-comparison/b65-pcie-link-power-policy-hal.txt": "hal-comparison/b65-pcie-link-power-policy-hal.txt",
                "/hal-comparison/b65-pcie-link-power-policy-task.txt": "hal-comparison/b65-pcie-link-power-policy-task.txt",
                "/hal-comparison/b65-pcie-link-power-policy-codex.txt": "hal-comparison/b65-pcie-link-power-policy-codex.txt",
                "/hal-comparison/b65-pcie-link-power-policy-hal.html": "hal-comparison/b65-pcie-link-power-policy-hal.html",
                "/hal-comparison/b65-pcie-link-power-policy-codex.html": "hal-comparison/b65-pcie-link-power-policy-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/beginner-ide-hal-connection-hal.txt": "hal-comparison/beginner-ide-hal-connection-hal.txt",
                "/hal-comparison/beginner-ide-hal-connection-task.txt": "hal-comparison/beginner-ide-hal-connection-task.txt",
                "/hal-comparison/beginner-ide-hal-connection-codex.txt": "hal-comparison/beginner-ide-hal-connection-codex.txt",
                "/hal-comparison/beginner-ide-hal-connection-hal.html": "hal-comparison/beginner-ide-hal-connection-hal.html",
                "/hal-comparison/beginner-ide-hal-connection-codex.html": "hal-comparison/beginner-ide-hal-connection-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/android-emulator-for-hal-hal.txt": "hal-comparison/android-emulator-for-hal-hal.txt",
                "/hal-comparison/android-emulator-for-hal-task.txt": "hal-comparison/android-emulator-for-hal-task.txt",
                "/hal-comparison/android-emulator-for-hal-codex.txt": "hal-comparison/android-emulator-for-hal-codex.txt",
                "/hal-comparison/android-emulator-for-hal-hal.html": "hal-comparison/android-emulator-for-hal-hal.html",
                "/hal-comparison/android-emulator-for-hal-codex.html": "hal-comparison/android-emulator-for-hal-codex.html",
            }
        )
        files["/hal-comparison/android-emulator-for-hal-source.txt"] = (
            "hal-comparison/android-emulator-for-hal-source.txt"
        )
        files.update(
            {
                "/hal-comparison/chat-timeout-and-commit-status-hal.txt": "hal-comparison/chat-timeout-and-commit-status-hal.txt",
                "/hal-comparison/chat-timeout-and-commit-status-task.txt": "hal-comparison/chat-timeout-and-commit-status-task.txt",
                "/hal-comparison/chat-timeout-and-commit-status-codex.txt": "hal-comparison/chat-timeout-and-commit-status-codex.txt",
                "/hal-comparison/chat-timeout-and-commit-status-hal.html": "hal-comparison/chat-timeout-and-commit-status-hal.html",
                "/hal-comparison/chat-timeout-and-commit-status-codex.html": "hal-comparison/chat-timeout-and-commit-status-codex.html",
            }
        )
        files["/hal-comparison/chat-timeout-and-commit-status-source.txt"] = (
            "hal-comparison/chat-timeout-and-commit-status-source.txt"
        )
        files.update(
            {
                "/hal-comparison/dismiss-completed-push-notices-hal.txt": "hal-comparison/dismiss-completed-push-notices-hal.txt",
                "/hal-comparison/dismiss-completed-push-notices-task.txt": "hal-comparison/dismiss-completed-push-notices-task.txt",
                "/hal-comparison/dismiss-completed-push-notices-codex.txt": "hal-comparison/dismiss-completed-push-notices-codex.txt",
                "/hal-comparison/dismiss-completed-push-notices-hal.html": "hal-comparison/dismiss-completed-push-notices-hal.html",
                "/hal-comparison/dismiss-completed-push-notices-codex.html": "hal-comparison/dismiss-completed-push-notices-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/conversational-global-preferences-hal.txt": "hal-comparison/conversational-global-preferences-hal.txt",
                "/hal-comparison/conversational-global-preferences-task.txt": "hal-comparison/conversational-global-preferences-task.txt",
                "/hal-comparison/conversational-global-preferences-codex.txt": "hal-comparison/conversational-global-preferences-codex.txt",
                "/hal-comparison/conversational-global-preferences-hal.html": "hal-comparison/conversational-global-preferences-hal.html",
                "/hal-comparison/conversational-global-preferences-codex.html": "hal-comparison/conversational-global-preferences-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/version-hal-interface-project-hal.txt": "hal-comparison/version-hal-interface-project-hal.txt",
                "/hal-comparison/version-hal-interface-project-task.txt": "hal-comparison/version-hal-interface-project-task.txt",
                "/hal-comparison/version-hal-interface-project-codex.txt": "hal-comparison/version-hal-interface-project-codex.txt",
                "/hal-comparison/version-hal-interface-project-hal.html": "hal-comparison/version-hal-interface-project-hal.html",
                "/hal-comparison/version-hal-interface-project-codex.html": "hal-comparison/version-hal-interface-project-codex.html",
            }
        )
        files["/hal-comparison/dismiss-completed-push-notices-source.txt"] = (
            "hal-comparison/dismiss-completed-push-notices-source.txt"
        )
        files["/hal-comparison/conversational-global-preferences-source.txt"] = (
            "hal-comparison/conversational-global-preferences-source.txt"
        )
        files.update(
            {
                "/hal-comparison/ol9-lab-putty-launch-button-hal.txt": "hal-comparison/ol9-lab-putty-launch-button-hal.txt",
                "/hal-comparison/ol9-lab-putty-launch-button-task.txt": "hal-comparison/ol9-lab-putty-launch-button-task.txt",
                "/hal-comparison/ol9-lab-putty-launch-button-codex.txt": "hal-comparison/ol9-lab-putty-launch-button-codex.txt",
                "/hal-comparison/ol9-lab-putty-launch-button-hal.html": "hal-comparison/ol9-lab-putty-launch-button-hal.html",
                "/hal-comparison/ol9-lab-putty-launch-button-codex.html": "hal-comparison/ol9-lab-putty-launch-button-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/upgrade-hardware-lab-to-ol10-2-hal.txt": "hal-comparison/upgrade-hardware-lab-to-ol10-2-hal.txt",
                "/hal-comparison/upgrade-hardware-lab-to-ol10-2-task.txt": "hal-comparison/upgrade-hardware-lab-to-ol10-2-task.txt",
                "/hal-comparison/upgrade-hardware-lab-to-ol10-2-codex.txt": "hal-comparison/upgrade-hardware-lab-to-ol10-2-codex.txt",
                "/hal-comparison/upgrade-hardware-lab-to-ol10-2-hal.html": "hal-comparison/upgrade-hardware-lab-to-ol10-2-hal.html",
                "/hal-comparison/upgrade-hardware-lab-to-ol10-2-codex.html": "hal-comparison/upgrade-hardware-lab-to-ol10-2-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/mirror-psu-telemetry-into-hardware-lab-hal.txt": "hal-comparison/mirror-psu-telemetry-into-hardware-lab-hal.txt",
                "/hal-comparison/mirror-psu-telemetry-into-hardware-lab-task.txt": "hal-comparison/mirror-psu-telemetry-into-hardware-lab-task.txt",
                "/hal-comparison/mirror-psu-telemetry-into-hardware-lab-codex.txt": "hal-comparison/mirror-psu-telemetry-into-hardware-lab-codex.txt",
                "/hal-comparison/mirror-psu-telemetry-into-hardware-lab-hal.html": "hal-comparison/mirror-psu-telemetry-into-hardware-lab-hal.html",
                "/hal-comparison/mirror-psu-telemetry-into-hardware-lab-codex.html": "hal-comparison/mirror-psu-telemetry-into-hardware-lab-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/hardware-faithful-lab-fan-control-hal.txt": "hal-comparison/hardware-faithful-lab-fan-control-hal.txt",
                "/hal-comparison/hardware-faithful-lab-fan-control-task.txt": "hal-comparison/hardware-faithful-lab-fan-control-task.txt",
                "/hal-comparison/hardware-faithful-lab-fan-control-codex.txt": "hal-comparison/hardware-faithful-lab-fan-control-codex.txt",
                "/hal-comparison/hardware-faithful-lab-fan-control-hal.html": "hal-comparison/hardware-faithful-lab-fan-control-hal.html",
                "/hal-comparison/hardware-faithful-lab-fan-control-codex.html": "hal-comparison/hardware-faithful-lab-fan-control-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/adaptive-chat-routing-and-topic-branches-hal.txt": "hal-comparison/adaptive-chat-routing-and-topic-branches-hal.txt",
                "/hal-comparison/adaptive-chat-routing-and-topic-branches-task.txt": "hal-comparison/adaptive-chat-routing-and-topic-branches-task.txt",
                "/hal-comparison/adaptive-chat-routing-and-topic-branches-codex.txt": "hal-comparison/adaptive-chat-routing-and-topic-branches-codex.txt",
                "/hal-comparison/adaptive-chat-routing-and-topic-branches-hal.html": "hal-comparison/adaptive-chat-routing-and-topic-branches-hal.html",
                "/hal-comparison/adaptive-chat-routing-and-topic-branches-codex.html": "hal-comparison/adaptive-chat-routing-and-topic-branches-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/archive-running-production-cooling-hal.txt": "hal-comparison/archive-running-production-cooling-hal.txt",
                "/hal-comparison/archive-running-production-cooling-task.txt": "hal-comparison/archive-running-production-cooling-task.txt",
                "/hal-comparison/archive-running-production-cooling-codex.txt": "hal-comparison/archive-running-production-cooling-codex.txt",
                "/hal-comparison/archive-running-production-cooling-hal.html": "hal-comparison/archive-running-production-cooling-hal.html",
                "/hal-comparison/archive-running-production-cooling-codex.html": "hal-comparison/archive-running-production-cooling-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/status-page-hal-chat-button-hal.txt": "hal-comparison/status-page-hal-chat-button-hal.txt",
                "/hal-comparison/status-page-hal-chat-button-task.txt": "hal-comparison/status-page-hal-chat-button-task.txt",
                "/hal-comparison/status-page-hal-chat-button-codex.txt": "hal-comparison/status-page-hal-chat-button-codex.txt",
                "/hal-comparison/status-page-hal-chat-button-hal.html": "hal-comparison/status-page-hal-chat-button-hal.html",
                "/hal-comparison/status-page-hal-chat-button-codex.html": "hal-comparison/status-page-hal-chat-button-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/explicit-lab-fan-modes-hal.txt": "hal-comparison/explicit-lab-fan-modes-hal.txt",
                "/hal-comparison/explicit-lab-fan-modes-task.txt": "hal-comparison/explicit-lab-fan-modes-task.txt",
                "/hal-comparison/explicit-lab-fan-modes-codex.txt": "hal-comparison/explicit-lab-fan-modes-codex.txt",
                "/hal-comparison/explicit-lab-fan-modes-hal.html": "hal-comparison/explicit-lab-fan-modes-hal.html",
                "/hal-comparison/explicit-lab-fan-modes-codex.html": "hal-comparison/explicit-lab-fan-modes-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/automatic-lab-deployment-permission-hal.txt": "hal-comparison/automatic-lab-deployment-permission-hal.txt",
                "/hal-comparison/automatic-lab-deployment-permission-task.txt": "hal-comparison/automatic-lab-deployment-permission-task.txt",
                "/hal-comparison/automatic-lab-deployment-permission-codex.txt": "hal-comparison/automatic-lab-deployment-permission-codex.txt",
                "/hal-comparison/automatic-lab-deployment-permission-hal.html": "hal-comparison/automatic-lab-deployment-permission-hal.html",
                "/hal-comparison/automatic-lab-deployment-permission-codex.html": "hal-comparison/automatic-lab-deployment-permission-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/local-ipmi-cooling-fallback-hal.txt": "hal-comparison/local-ipmi-cooling-fallback-hal.txt",
                "/hal-comparison/local-ipmi-cooling-fallback-task.txt": "hal-comparison/local-ipmi-cooling-fallback-task.txt",
                "/hal-comparison/local-ipmi-cooling-fallback-codex.txt": "hal-comparison/local-ipmi-cooling-fallback-codex.txt",
                "/hal-comparison/local-ipmi-cooling-fallback-hal.html": "hal-comparison/local-ipmi-cooling-fallback-hal.html",
                "/hal-comparison/local-ipmi-cooling-fallback-codex.html": "hal-comparison/local-ipmi-cooling-fallback-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/deepseek-local-security-install-hal.txt": "hal-comparison/deepseek-local-security-install-hal.txt",
                "/hal-comparison/deepseek-local-security-install-task.txt": "hal-comparison/deepseek-local-security-install-task.txt",
                "/hal-comparison/deepseek-local-security-install-codex.txt": "hal-comparison/deepseek-local-security-install-codex.txt",
                "/hal-comparison/deepseek-local-security-install-hal.html": "hal-comparison/deepseek-local-security-install-hal.html",
                "/hal-comparison/deepseek-local-security-install-codex.html": "hal-comparison/deepseek-local-security-install-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/cogito-full-three-tier-benchmark-hal.txt": "hal-comparison/cogito-full-three-tier-benchmark-hal.txt",
                "/hal-comparison/cogito-full-three-tier-benchmark-task.txt": "hal-comparison/cogito-full-three-tier-benchmark-task.txt",
                "/hal-comparison/cogito-full-three-tier-benchmark-codex.txt": "hal-comparison/cogito-full-three-tier-benchmark-codex.txt",
                "/hal-comparison/cogito-full-three-tier-benchmark-hal.html": "hal-comparison/cogito-full-three-tier-benchmark-hal.html",
                "/hal-comparison/cogito-full-three-tier-benchmark-codex.html": "hal-comparison/cogito-full-three-tier-benchmark-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/status-page-live-refresh-recovery-hal.txt": "hal-comparison/status-page-live-refresh-recovery-hal.txt",
                "/hal-comparison/status-page-live-refresh-recovery-task.txt": "hal-comparison/status-page-live-refresh-recovery-task.txt",
                "/hal-comparison/status-page-live-refresh-recovery-codex.txt": "hal-comparison/status-page-live-refresh-recovery-codex.txt",
                "/hal-comparison/status-page-live-refresh-recovery-hal.html": "hal-comparison/status-page-live-refresh-recovery-hal.html",
                "/hal-comparison/status-page-live-refresh-recovery-codex.html": "hal-comparison/status-page-live-refresh-recovery-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/live-right-edge-chart-zoom-hal.txt": "hal-comparison/live-right-edge-chart-zoom-hal.txt",
                "/hal-comparison/live-right-edge-chart-zoom-task.txt": "hal-comparison/live-right-edge-chart-zoom-task.txt",
                "/hal-comparison/live-right-edge-chart-zoom-codex.txt": "hal-comparison/live-right-edge-chart-zoom-codex.txt",
                "/hal-comparison/live-right-edge-chart-zoom-hal.html": "hal-comparison/live-right-edge-chart-zoom-hal.html",
                "/hal-comparison/live-right-edge-chart-zoom-codex.html": "hal-comparison/live-right-edge-chart-zoom-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/paired-one-hour-models-fan-audit-hal.txt": "hal-comparison/paired-one-hour-models-fan-audit-hal.txt",
                "/hal-comparison/paired-one-hour-models-fan-audit-task.txt": "hal-comparison/paired-one-hour-models-fan-audit-task.txt",
                "/hal-comparison/paired-one-hour-models-fan-audit-codex.txt": "hal-comparison/paired-one-hour-models-fan-audit-codex.txt",
                "/hal-comparison/paired-one-hour-models-fan-audit-hal.html": "hal-comparison/paired-one-hour-models-fan-audit-hal.html",
                "/hal-comparison/paired-one-hour-models-fan-audit-codex.html": "hal-comparison/paired-one-hour-models-fan-audit-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/gpu-fan-full-at-75c-hal.txt": "hal-comparison/gpu-fan-full-at-75c-hal.txt",
                "/hal-comparison/gpu-fan-full-at-75c-task.txt": "hal-comparison/gpu-fan-full-at-75c-task.txt",
                "/hal-comparison/gpu-fan-full-at-75c-codex.txt": "hal-comparison/gpu-fan-full-at-75c-codex.txt",
                "/hal-comparison/gpu-fan-full-at-75c-hal.html": "hal-comparison/gpu-fan-full-at-75c-hal.html",
                "/hal-comparison/gpu-fan-full-at-75c-codex.html": "hal-comparison/gpu-fan-full-at-75c-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/conversation-internet-access-hal.txt": "hal-comparison/conversation-internet-access-hal.txt",
                "/hal-comparison/conversation-internet-access-task.txt": "hal-comparison/conversation-internet-access-task.txt",
                "/hal-comparison/conversation-internet-access-codex.txt": "hal-comparison/conversation-internet-access-codex.txt",
                "/hal-comparison/conversation-internet-access-hal.html": "hal-comparison/conversation-internet-access-hal.html",
                "/hal-comparison/conversation-internet-access-codex.html": "hal-comparison/conversation-internet-access-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/javascript-web-search-browser-hal.txt": "hal-comparison/javascript-web-search-browser-hal.txt",
                "/hal-comparison/javascript-web-search-browser-task.txt": "hal-comparison/javascript-web-search-browser-task.txt",
                "/hal-comparison/javascript-web-search-browser-codex.txt": "hal-comparison/javascript-web-search-browser-codex.txt",
                "/hal-comparison/javascript-web-search-browser-hal.html": "hal-comparison/javascript-web-search-browser-hal.html",
                "/hal-comparison/javascript-web-search-browser-codex.html": "hal-comparison/javascript-web-search-browser-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/dynamic-gpu-fan-discovery-hal.txt": "hal-comparison/dynamic-gpu-fan-discovery-hal.txt",
                "/hal-comparison/dynamic-gpu-fan-discovery-task.txt": "hal-comparison/dynamic-gpu-fan-discovery-task.txt",
                "/hal-comparison/dynamic-gpu-fan-discovery-codex.txt": "hal-comparison/dynamic-gpu-fan-discovery-codex.txt",
                "/hal-comparison/dynamic-gpu-fan-discovery-hal.html": "hal-comparison/dynamic-gpu-fan-discovery-hal.html",
                "/hal-comparison/dynamic-gpu-fan-discovery-codex.html": "hal-comparison/dynamic-gpu-fan-discovery-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/chat-gpu-affinity-hal.txt": "hal-comparison/chat-gpu-affinity-hal.txt",
                "/hal-comparison/chat-gpu-affinity-task.txt": "hal-comparison/chat-gpu-affinity-task.txt",
                "/hal-comparison/chat-gpu-affinity-codex.txt": "hal-comparison/chat-gpu-affinity-codex.txt",
                "/hal-comparison/chat-gpu-affinity-hal.html": "hal-comparison/chat-gpu-affinity-hal.html",
                "/hal-comparison/chat-gpu-affinity-codex.html": "hal-comparison/chat-gpu-affinity-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/r9700-matched-benchmarks-hal.txt": "hal-comparison/r9700-matched-benchmarks-hal.txt",
                "/hal-comparison/r9700-matched-benchmarks-task.txt": "hal-comparison/r9700-matched-benchmarks-task.txt",
                "/hal-comparison/r9700-matched-benchmarks-codex.txt": "hal-comparison/r9700-matched-benchmarks-codex.txt",
                "/hal-comparison/r9700-matched-benchmarks-hal.html": "hal-comparison/r9700-matched-benchmarks-hal.html",
                "/hal-comparison/r9700-matched-benchmarks-codex.html": "hal-comparison/r9700-matched-benchmarks-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/automatic-chat-title-hal.txt": "hal-comparison/automatic-chat-title-hal.txt",
                "/hal-comparison/automatic-chat-title-task.txt": "hal-comparison/automatic-chat-title-task.txt",
                "/hal-comparison/automatic-chat-title-codex.txt": "hal-comparison/automatic-chat-title-codex.txt",
                "/hal-comparison/automatic-chat-title-hal.html": "hal-comparison/automatic-chat-title-hal.html",
                "/hal-comparison/automatic-chat-title-codex.html": "hal-comparison/automatic-chat-title-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/hal-benchmark-queue-hal.txt": "hal-comparison/hal-benchmark-queue-hal.txt",
                "/hal-comparison/hal-benchmark-queue-task.txt": "hal-comparison/hal-benchmark-queue-task.txt",
                "/hal-comparison/hal-benchmark-queue-codex.txt": "hal-comparison/hal-benchmark-queue-codex.txt",
                "/hal-comparison/hal-benchmark-queue-hal.html": "hal-comparison/hal-benchmark-queue-hal.html",
                "/hal-comparison/hal-benchmark-queue-codex.html": "hal-comparison/hal-benchmark-queue-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/hal-transcript-assistant-instructions-hal.txt": "hal-comparison/hal-transcript-assistant-instructions-hal.txt",
                "/hal-comparison/hal-transcript-assistant-instructions-task.txt": "hal-comparison/hal-transcript-assistant-instructions-task.txt",
                "/hal-comparison/hal-transcript-assistant-instructions-codex.txt": "hal-comparison/hal-transcript-assistant-instructions-codex.txt",
                "/hal-comparison/hal-transcript-assistant-instructions-hal.html": "hal-comparison/hal-transcript-assistant-instructions-hal.html",
                "/hal-comparison/hal-transcript-assistant-instructions-codex.html": "hal-comparison/hal-transcript-assistant-instructions-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/fixed-work-benchmark-hal.txt": "hal-comparison/fixed-work-benchmark-hal.txt",
                "/hal-comparison/fixed-work-benchmark-task.txt": "hal-comparison/fixed-work-benchmark-task.txt",
                "/hal-comparison/fixed-work-benchmark-codex.txt": "hal-comparison/fixed-work-benchmark-codex.txt",
                "/hal-comparison/fixed-work-benchmark-hal.html": "hal-comparison/fixed-work-benchmark-hal.html",
                "/hal-comparison/fixed-work-benchmark-codex.html": "hal-comparison/fixed-work-benchmark-codex.html",
            }
        )
        files.update(
            {
                "/hal-comparison/littlebit-checkpoint-install-hal.txt": "hal-comparison/littlebit-checkpoint-install-hal.txt",
                "/hal-comparison/littlebit-checkpoint-install-task.txt": "hal-comparison/littlebit-checkpoint-install-task.txt",
                "/hal-comparison/littlebit-checkpoint-install-codex.txt": "hal-comparison/littlebit-checkpoint-install-codex.txt",
                "/hal-comparison/littlebit-checkpoint-install-hal.html": "hal-comparison/littlebit-checkpoint-install-hal.html",
                "/hal-comparison/littlebit-checkpoint-install-codex.html": "hal-comparison/littlebit-checkpoint-install-codex.html",
            }
        )
        if url.path not in files:
            self.send_error(404)
            return
        p = ROOT / files[url.path]
        body = p.read_bytes()
        if url.path == "/":
            try:
                authority = urllib.parse.urlsplit("//" + self.headers.get("Host", "localhost"))
                hostname = authority.hostname
                if (
                    not hostname
                    or authority.username is not None
                    or authority.password is not None
                    or authority.path
                    or authority.query
                    or authority.fragment
                ):
                    raise ValueError("Invalid Host")
                authority.port
            except ValueError:
                self.send_error(400, "Invalid Host header")
                return
            host = "[" + hostname + "]" if ":" in hostname else hostname
            body = render_ai_name(
                body.decode("utf-8").replace("{{HAL_HOST}}", html.escape(host, quote=True))
            ).encode("utf-8")
        self.send_response(200)
        self.send_header(
            "Content-Type",
            {
                "html": "text/html; charset=utf-8",
                "js": "text/javascript; charset=utf-8",
                "css": "text/css; charset=utf-8",
                "txt": "text/plain; charset=utf-8",
            }[p.suffix[1:]],
        )
        if url.path == "/":
            self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; style-src 'self'; script-src 'self'; object-src 'none'; frame-ancestors 'none'",
        )
        self.end_headers()
        self.wfile.write(body)

    def send_json(self, status, payload, *, headers=None):
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Cache-Control", "no-store")
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


http.server.ThreadingHTTPServer(("0.0.0.0", 80), Handler).serve_forever()
