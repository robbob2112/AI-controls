"""Host status, saved reports, and local model runtime controls."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import platform
import re
import shutil
import socket
import subprocess
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

from cuda_benchmark import NO_WINDOW, save


REPORT = re.compile(r"normiebench-[A-Za-z0-9-]{1,100}\.json\Z")
BENCHMARK_FIELDS = {"batch": (128, 4096, "-b"), "microbatch": (32, 2048, "-ub"),
                    "threads": (1, 128, "-t"), "offload": (1, 999, "-ngl")}
LOAD_FIELDS = {"context": (512, 65536), "keep_alive": (0, 120), "max_tokens": (1, 8192)}
LOCAL_OLLAMA = build_opener(ProxyHandler({}))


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


def ollama(path, body=None, timeout=5):
    request = Request(f"http://127.0.0.1:11434/api/{path}",
                      data=json.dumps(body).encode() if body is not None else None,
                      headers={"Content-Type": "application/json"})
    try:
        with LOCAL_OLLAMA.open(request, timeout=timeout) as response:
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


def model_action(action, model, data, settings_path):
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
            or any(not isinstance(item, dict) or item.get("role") not in {"user", "assistant"}
                   or not isinstance(item.get("content"), str) for item in messages)):
        raise ValueError("Enter a local chat message")
    request["messages"] = [{"role": item["role"], "content": item["content"]} for item in messages]
    return {"message": ollama("chat", request, timeout=240)["message"]}


def report_path(folder, filename):
    if not isinstance(filename, str) or not REPORT.fullmatch(filename):
        raise ValueError("Select a saved local benchmark report")
    path = folder / filename
    if not path.is_file() or path.resolve().parent != folder.resolve() or path.stat().st_size > 8 * 1024 * 1024:
        raise ValueError("Local report was not found")
    return path


def results(folder):
    records = []
    for path in sorted(folder.glob("normiebench-*.json"), key=lambda path: path.stat().st_mtime, reverse=True):
        try:
            report = json.loads(report_path(folder, path.name).read_text(encoding="utf-8-sig"))
            score = report.get("scores", {})
            records.append({"file": path.name, "backend": report.get("backend", ""),
                            "time": datetime.fromtimestamp(path.stat().st_mtime, timezone.utc).isoformat(),
                            "score": score.get("score"), "seconds": score.get("basket_seconds"),
                            "stable": score.get("stable"), "build": report.get("software", {}).get("build_commit") or report.get("engine"),
                            "flags": report.get("local_sweep", {}).get("flags", [])})
        except (OSError, ValueError, TypeError):
            continue
    return {"reports": records}


def temperature_file(path):
    value = float(path.read_text(encoding="ascii").strip())
    return value / 1000 if value >= 1000 else value


def libre_temperature(sensor):
    script = ("$ErrorActionPreference = 'Stop'; "
              "Get-CimInstance -Namespace root/LibreHardwareMonitor -ClassName Sensor | "
              "Where-Object { $_.Identifier -eq $env:AI_CONTROLS_GPU_SENSOR -and $_.SensorType -eq 'Temperature' } | "
              "ForEach-Object { $_.Value.ToString([Globalization.CultureInfo]::InvariantCulture) }")
    value = subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                    text=True, timeout=12, creationflags=NO_WINDOW,
                                    env={**os.environ, "AI_CONTROLS_GPU_SENSOR": sensor}).strip()
    if not value:
        raise ValueError("LibreHardwareMonitor did not report the configured GPU sensor")
    return float(value)


def status(folder, gpu):
    if os.name == "nt":
        script = ('Get-CimInstance Win32_ComputerSystem | '
                  'Select-Object Manufacturer,Model,TotalPhysicalMemory | ConvertTo-Json -Compress')
        computer = json.loads(subprocess.check_output(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                                                     text=True, timeout=12, creationflags=NO_WINDOW))
    else:
        def hardware_value(name):
            path = Path("/sys/class/dmi/id") / name
            return path.read_text(errors="replace").strip() if path.is_file() else ""

        computer = {"Manufacturer": hardware_value("sys_vendor"), "Model": hardware_value("product_name"),
                    "TotalPhysicalMemory": os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES")}
    return {"host": socket.gethostname(), "os": platform.platform(), "gpu": gpu, "computer": computer,
            "disk_free": shutil.disk_usage(folder).free, "ollama": inventory()}
