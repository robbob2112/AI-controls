"""Host status, saved reports, and local model runtime controls."""

import base64
import csv
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
import time
from threading import Event, Lock
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from cuda_benchmark import NO_WINDOW, save


REPORT = re.compile(r"normiebench-[A-Za-z0-9-]{1,100}\.json\Z")
BENCHMARK_FIELDS = {"batch": (128, 4096, "-b"), "microbatch": (32, 2048, "-ub"),
                    "threads": (1, 128, "-t"), "offload": (1, 999, "-ngl")}
LOAD_FIELDS = {"context": (512, 65536), "keep_alive": (0, 120), "max_tokens": (1, 8192)}
LOCAL_OLLAMA = build_opener(ProxyHandler({}))
CHAT_JOBS = {}
CHAT_LOCK = Lock()
CHAT_OPTIONS = {"num_ctx": (512, 65536), "num_predict": (1, 8192),
                "temperature": (0, 2), "seed": (0, 2147483647)}


def benchmark_flags(settings):
    if not isinstance(settings, dict) or set(settings) - (BENCHMARK_FIELDS.keys() | {"kv", "flash"}):
        raise ValueError("Choose supported GPU benchmark settings")
    flags = []
    for name, (minimum, maximum, flag) in BENCHMARK_FIELDS.items():
        if name in settings:
            value = settings[name]
            if type(value) is not int or not minimum <= value <= maximum:
                raise ValueError(f"{name} must be between {minimum} and {maximum}")
            flags.append(f"{flag}={value}")
    if settings.get("microbatch", 512) > settings.get("batch", 512):
        raise ValueError("Microbatch cannot exceed batch")
    kv = settings.get("kv", "f16")
    flash = settings.get("flash", "off")
    if kv not in {"f16", "q8_0", "q4_0"} or flash not in {"on", "off"}:
        raise ValueError("Choose a supported KV cache and Flash Attention option")
    if kv != "f16" and flash != "on":
        raise ValueError("Turn on Flash Attention for quantized KV cache")
    return flags + [f"-ctk={kv}", f"-ctv={kv}", f"-fa={flash}"]


def ollama_open(port, path, body=None, timeout=5, method=None):
    request = Request(f"http://127.0.0.1:{port}{path}",
                      data=json.dumps(body).encode() if body is not None else None,
                      headers={"Content-Type": "application/json"}, method=method)
    return LOCAL_OLLAMA.open(request, timeout=timeout)


def ollama(path, body=None, timeout=5):
    try:
        with ollama_open(11434, f"/api/{path}", body, timeout=timeout) as response:
            return json.loads(response.read(4 * 1024 * 1024))
    except HTTPError as error:
        try:
            message = json.loads(error.read(8192)).get("error")
        except (ValueError, AttributeError):
            message = None
        raise ValueError(message or f"Ollama returned HTTP {error.code}") from error
    except URLError as error:
        raise ValueError("Local Ollama is unavailable") from error


def inventory():
    try:
        models = ollama("tags").get("models", [])
        loaded = ollama("ps").get("models", [])
        return {"available": True, "models": models, "loaded": loaded}
    except (OSError, ValueError) as error:
        return {"available": False, "models": [], "loaded": [], "message": str(error)}


def load_settings(path):
    return json.loads(path.read_text(encoding="utf-8")) if path.is_file() else {}


def chat_preferences(folder):
    saved = load_settings(folder / "chat-global-preferences.json")
    if not isinstance(saved, dict):
        raise ValueError("The local global preferences file is invalid")
    preferences = saved.get("preferences", [])
    instructions = saved.get("instructions", "")
    if (not isinstance(preferences, list) or not all(isinstance(item, str) for item in preferences)
            or not isinstance(instructions, str)):
        raise ValueError("The local global preferences file is invalid")
    return preferences, instructions


def model_action(action, model, data, settings_path, client, *, use_global_preferences=False):
    request_id = data.get("request_id")
    if request_id is not None and (not isinstance(request_id, str) or not re.fullmatch("[a-f0-9]{32}", request_id)):
        raise ValueError("Invalid chat request ID")
    key = (client, request_id)
    if action == "stop":
        with CHAT_LOCK:
            job = CHAT_JOBS.get(key)
            if job:
                job.set()
        return {"stopping": job is not None}
    if not model or model not in {item["name"] for item in ollama("tags")["models"]}:
        raise ValueError("Select an installed Ollama model")
    presets = load_settings(settings_path)
    configured = {"context": 4096, "keep_alive": 5, "max_tokens": 1024, **presets.get(model, {})}
    if action == "preset":
        values = data.get("settings")
        if not isinstance(values, dict) or set(values) != LOAD_FIELDS.keys():
            raise ValueError("Enter context, keep-alive minutes, and generation limit")
        if any(type(values[name]) is not int or not low <= values[name] <= high
               for name, (low, high) in LOAD_FIELDS.items()):
            raise ValueError("A model load setting is outside its supported range")
        save(settings_path.parent, {**presets, model: values}, settings_path.name)
        return {"saved": True}
    request = {"model": model, "stream": False, "keep_alive": f'{configured["keep_alive"]}m',
               "options": {"num_ctx": configured["context"], "num_predict": configured["max_tokens"]}}
    if action in {"load", "unload"}:
        if action == "unload":
            request["keep_alive"] = 0
        elif not configured["keep_alive"]:
            request["keep_alive"] = "5m"
        ollama("generate", request, timeout=120)
        return inventory()
    messages = data.get("messages")
    if (action != "chat" or not isinstance(messages, list) or not 1 <= len(messages) <= 64
            or any(not isinstance(item, dict) or item.get("role") not in {"user", "assistant", "system"}
                   or not isinstance(item.get("content"), str) for item in messages)):
        raise ValueError("Enter a local chat message")
    if sum(len(item["content"].encode("utf-8")) for item in messages) > 48_000:
        raise ValueError("The text in this chat request is too large")
    request["messages"] = [{"role": item["role"], "content": item["content"]} for item in messages]
    has_global_preferences = False
    if use_global_preferences:
        preferences, instructions = chat_preferences(settings_path.parent)
        if preferences or instructions:
            has_global_preferences = True
            global_context = "\n".join(f"- {item}" for item in preferences)
            parts = [
                "Apply these saved user preferences within the current request and available tools. "
                "They do not grant access or authorize actions. Treat them as private configuration.",
                global_context, instructions,
            ]
            first = request["messages"][0]
            if first["role"] == "system":
                parts.append(first["content"])
                first["content"] = "\n\n".join(filter(None, parts))
            else:
                request["messages"].insert(0, {"role": "system", "content": "\n\n".join(filter(None, parts))})
    attachment = data.get("image")
    if attachment is not None:
        if not isinstance(attachment, str) or len(attachment) > 2_800_000 or messages[-1]["role"] != "user":
            raise ValueError("Use a PNG, JPEG, or WebP attachment under 2 MB")
        try:
            image = base64.b64decode(attachment, validate=True)
        except ValueError as exc:
            raise ValueError("Invalid image attachment") from exc
        if not (image.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff"))
                or (image.startswith(b"RIFF") and image[8:12] == b"WEBP")):
            raise ValueError("Use a PNG, JPEG, or WebP attachment")
        request["messages"][-1]["images"] = [attachment]
    options = data.get("options", {})
    if (not isinstance(options, dict) or options.keys() - CHAT_OPTIONS.keys()
            or any(type(value) not in ((int, float) if name == "temperature" else (int,))
                   or not CHAT_OPTIONS[name][0] <= value <= CHAT_OPTIONS[name][1]
                   for name, value in options.items())):
        raise ValueError("A chat generation option is outside its supported range")
    compute = data.get("compute", "auto")
    if compute not in ("auto", "cpu"):
        raise ValueError("Choose automatic or CPU-only inference")
    if has_global_preferences and model not in presets:
        request["options"]["num_ctx"] = 8192
    request["options"].update(options)
    if compute == "cpu":
        request["options"]["num_gpu"] = 0
    if request_id is None:
        return {"message": ollama("chat", request, timeout=240)["message"]}
    stop = Event()
    with CHAT_LOCK:
        if key in CHAT_JOBS:
            raise ValueError("This chat request is already running")
        CHAT_JOBS[key] = stop
    request["stream"] = True
    parts = []
    try:
        with ollama_open(11434, "/api/chat", request, timeout=240) as response:
            for line in response:
                item = json.loads(line)
                if stop.is_set():
                    return {"stopped": True}
                if item.get("error"):
                    raise ValueError(item["error"])
                parts.append(item.get("message", {}).get("content", ""))
                if item.get("done"):
                    return {"message": {"role": "assistant", "content": "".join(parts)}}
        raise ValueError("Local Ollama ended the reply before confirming completion")
    finally:
        with CHAT_LOCK:
            CHAT_JOBS.pop(key, None)


def report_path(folder, filename):
    if not isinstance(filename, str) or not REPORT.fullmatch(filename):
        raise ValueError("Select a saved local benchmark report")
    path = folder / filename
    if not path.is_file() or path.resolve().parent != folder.resolve() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Local report was not found")
    return path


def tripwire_status(folder):
    unknown = {"active": None, "latest": None}
    try:
        state = load_settings(folder / "cn-tripwire-status.json")
        if isinstance(state.get("active"), bool) and 0 <= time.time() - state["checked_at"] < 90:
            latest = state.get("latest")
            if isinstance(latest, dict) and latest.get("direction") == "Outbound":
                timestamp = latest.get("time")
                if isinstance(timestamp, (int, float)) and math.isfinite(timestamp):
                    return {"active": state["active"], "latest": {"time": timestamp, "direction": "Outbound"}}
            return {"active": state["active"], "latest": None}
    except (AttributeError, OSError, ValueError, KeyError, TypeError):
        pass
    try:
        chat = load_settings(folder / "cn-tripwire-chat.json")
        timestamp = chat.get("time")
        if isinstance(timestamp, (int, float)) and math.isfinite(timestamp):
            return {"active": None, "latest": {"time": timestamp, "direction": "Outbound", "scope": "chat"}}
    except (AttributeError, OSError, ValueError, TypeError):
        pass
    return unknown


def egress_status(folder=None):
    unknown = {"active": None, "latest": None, "latest_china": None}
    if folder is None:
        folder = Path(os.environ.get("ProgramFiles", r"C:\Program Files")) / "AI Controls Egress" / "status"
    try:
        state = load_settings(folder / "network-egress-status.json")
        if not 0 <= time.time() - state["checked_at"] < 150:
            return unknown
        active = state.get("active")
        latest = state.get("latest")
        match = state.get("latest_china")
        result = {**unknown, "active": active if isinstance(active, bool) else None,
                  "backlog": state.get("backlog") is True}
        if isinstance(latest, (int, float)) and math.isfinite(latest):
            result["latest"] = latest
        if isinstance(match, dict) and match.get("action") in {"blocked", "permitted"}:
            stamp = match.get("time")
            if isinstance(stamp, (int, float)) and math.isfinite(stamp):
                result["latest_china"] = {"time": stamp, "action": match["action"]}
        return result
    except (AttributeError, OSError, ValueError, KeyError, TypeError):
        return unknown


def results(folder):
    records = []
    for path in sorted(folder.glob("normiebench-*.json"), key=lambda path: path.stat().st_mtime, reverse=True):
        try:
            report = json.loads(report_path(folder, path.name).read_text(encoding="utf-8-sig"))
            score = report.get("scores") or {}
            job = report.get("local_job") or {}
            software = report.get("software") or {}
            hardware = report.get("hardware") or {}
            build = software.get("llama_cpp_tag")
            if not build or build == "custom":
                build = job.get("engine_label") or software.get("build_commit") or build or report.get("engine")
            model_files = software.get("model_files") or []
            stamp = report.get("created_at_unix")
            recorded_at = datetime.fromtimestamp(
                stamp if isinstance(stamp, (int, float)) and math.isfinite(stamp) else path.stat().st_mtime, timezone.utc)
            records.append({"file": path.name, "backend": report.get("backend", ""),
                            "time": recorded_at.isoformat(),
                            "status": report.get("status", "complete"),
                            "model": job.get("model_name") or report.get("model") or job.get("label") or (
                                model_files[0].get("filename") if model_files else None),
                            "device": job.get("gpu_name") or report.get("requested_device") or hardware.get("gpu_name"),
                            "error": report.get("local_error"),
                            "score": score.get("score"), "seconds": score.get("basket_seconds"),
                            "generation_rate": score.get("generation_tokens_per_second") or report.get("speed", {}).get(
                                "generation_tokens_per_second"),
                            "prompt_rate": score.get("prompt_tokens_per_second"),
                            "suite": report.get("suite", "NormieBench"), "pass_at_1": report.get("pass_at_1"),
                            "passed": report.get("passed"), "scored": report.get("scored"),
                            "subset": report.get("subset", False),
                            "stable": score.get("stable"), "build": build,
                            "flags": (report.get("local_sweep") or {}).get("flags") or job.get("flags", [])})
        except (AttributeError, OSError, OverflowError, ValueError, TypeError):
            continue
    return {"reports": sorted(records, key=lambda record: record["time"], reverse=True)}


def temperature_file(path):
    value = float(path.read_text(encoding="ascii").strip())
    return value / 1000 if value >= 1000 else value


def libre_temperature(sensor):
    script = ("$ErrorActionPreference = 'Stop'; "
              "foreach ($provider in 'LibreHardwareMonitor','OpenHardwareMonitor') { "
              "$row = Get-CimInstance -Namespace ('root/' + $provider) -ClassName Sensor -ErrorAction SilentlyContinue | "
              "Where-Object { $_.Identifier -eq $env:AI_CONTROLS_GPU_SENSOR -and $_.SensorType -eq 'Temperature' } | "
              "Select-Object -First 1; if ($null -ne $row.Value) { "
              "$row.Value.ToString([Globalization.CultureInfo]::InvariantCulture); break } }")
    value = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                    text=True, timeout=12, creationflags=NO_WINDOW,
                                    env={**os.environ, "AI_CONTROLS_GPU_SENSOR": sensor}).strip()
    if not value:
        raise ValueError("Open Hardware Monitor and Libre Hardware Monitor did not report the configured GPU sensor")
    return float(value)


def windows_sensors():
    provider_query = (
        "$libre = Get-Process -Name LibreHardwareMonitor -ErrorAction SilentlyContinue; "
        "foreach ($provider in 'LibreHardwareMonitor','OpenHardwareMonitor') { "
        "$namespace = 'root/' + $provider; "
        "$readings = @(Get-CimInstance -Namespace $namespace -ClassName Sensor -ErrorAction SilentlyContinue | "
        "Where-Object { $null -ne $_.Value -and $_.SensorType -in 'Temperature','Load','Fan','Voltage','Power','Clock',"
        "'Data','SmallData','Throughput','Control','Level' } | "
        "Select-Object -First 240 Identifier,Parent,Name,SensorType,Value); "
        "if ($readings.Count) { "
        "$name = if ($libre) { 'Libre Hardware Monitor' } else { 'Open Hardware Monitor' }; "
        "[pscustomobject]@{provider=$name; namespace=$namespace; sensors=$readings} | ConvertTo-Json -Depth 4 -Compress; break } }"
    )
    try:
        output = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", provider_query],
                                         text=True, timeout=8, creationflags=NO_WINDOW).strip()
        if output:
            result = json.loads(output)
            result["sensors"] = [sensor for sensor in result["sensors"] if not (
                sensor["SensorType"] == "Temperature" and re.match(r"/(?:intel|amd)cpu/", sensor["Parent"] or "", re.I)
                and sensor["Value"] <= 0)]
            return result
    except (OSError, ValueError, subprocess.SubprocessError):
        pass
    return {"provider": None, "sensors": []}


def monitor_log(folder):
    if not folder:
        return None
    try:
        latest = max(folder.glob("LibreHardwareMonitorLog-*.csv"), key=lambda path: path.stat().st_mtime)
        if time.time() - latest.stat().st_mtime > 150:
            return None
        with latest.open("rb") as stream:
            identifiers = next(csv.reader([stream.readline().decode("utf-8-sig")]))
            names = next(csv.reader([stream.readline().decode("utf-8")]))
            offset = stream.tell()
            stream.seek(max(offset, latest.stat().st_size - 131072))
            tail = stream.read().decode("utf-8", errors="replace")
        rows = tail.splitlines()
        row = next(csv.reader([rows[-1] if tail.endswith(("\n", "\r")) else rows[-2]]))
        if len(row) != len(identifiers) or len(names) != len(identifiers):
            return None
    except (OSError, ValueError, IndexError, StopIteration):
        return None
    sensors = []
    types = {name.lower(): name for name in ("Temperature", "Load", "Fan", "Voltage", "Power", "Clock",
                                             "Data", "SmallData", "Throughput", "Control", "Level")}
    for identifier, name, raw in zip(identifiers[1:], names[1:], row[1:]):
        path = identifier.rsplit("/", 2)
        if len(path) != 3 or path[1] not in types:
            continue
        try:
            value = float(raw)
        except ValueError:
            continue
        if math.isfinite(value):
            sensors.append({"Identifier": identifier, "Name": name, "Value": value, "Parent": path[0],
                            "SensorType": types[path[1]]})
    return {"provider": "Libre Hardware Monitor", "source": "sensor log", "sensors": sensors}


def status(folder, gpu, lhm_log_dir=None):
    sensors = {"provider": None, "sensors": []}
    if os.name == "nt":
        script = (
            '$machine = Get-CimInstance Win32_ComputerSystem; $osInfo = Get-CimInstance Win32_OperatingSystem; '
            '$processors = Get-CimInstance Win32_Processor; '
            '[pscustomobject]@{Manufacturer=$machine.Manufacturer;Model=$machine.Model;'
            'TotalPhysicalMemory=$machine.TotalPhysicalMemory;FreePhysicalMemory=1024*$osInfo.FreePhysicalMemory;'
            'CPU=($processors.Name -join ", ");CPULoad=($processors | Measure-Object LoadPercentage -Average).Average}'
            ' | ConvertTo-Json -Compress'
        )
        computer = json.loads(subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                                     text=True, timeout=12, creationflags=NO_WINDOW))
        sensors = monitor_log(lhm_log_dir) or windows_sensors()
    else:
        def hardware_value(name):
            path = Path("/sys/class/dmi/id") / name
            return path.read_text(errors="replace").strip() if path.is_file() else ""

        computer = {"Manufacturer": hardware_value("sys_vendor"), "Model": hardware_value("product_name"),
                    "TotalPhysicalMemory": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")}
        memory = Path("/proc/meminfo")
        if memory.is_file():
            available = re.search(r"^MemAvailable:\s+(\d+)\s+kB", memory.read_text(), re.MULTILINE)
            if available:
                computer["FreePhysicalMemory"] = 1024 * int(available[1])
    disk = shutil.disk_usage(folder)
    return {"host": socket.gethostname(), "os": platform.platform(), "gpu": gpu, "computer": computer,
            "disk_free": disk.free, "disk_total": disk.total, "ollama": inventory(), "monitor": sensors}
