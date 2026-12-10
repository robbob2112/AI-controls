"""Read installed AI components and cache checks of their public release channels."""

from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
from threading import Lock, Thread
import time
from urllib.request import Request, urlopen


CHECK_INTERVAL = 24 * 60 * 60
RETRY_INTERVAL = 60 * 60
RELEASES = {
    "ollama": "https://api.github.com/repos/ollama/ollama/releases/latest",
    "llama.cpp": "https://api.github.com/repos/ggml-org/llama.cpp/releases/latest",
}
OLLAMA_ASSETS = {"windows": "OllamaSetup.exe", "linux": "ollama-linux-amd64.tar.zst"}
DRIVER_PACKAGES = ("kernel-core", "mesa-vulkan-drivers", "intel-level-zero-gpu")
WINDOWS_DRIVER_CHECK = """
$ErrorActionPreference = 'Stop'
$searcher = (New-Object -ComObject Microsoft.Update.Session).CreateUpdateSearcher()
$updates = $searcher.Search(\"Type='Driver' and IsInstalled=0 and IsHidden=0\").Updates
$display = @($updates | Where-Object DriverClass -EQ 'Display' | Select-Object Title,DriverHardwareID)
ConvertTo-Json -InputObject $display -Compress
"""


def bounded_json(request, timeout=6):
    with urlopen(request, timeout=timeout) as response:
        body = response.read(2_000_001)
    if len(body) > 2_000_000:
        raise ValueError("Version response is larger than expected")
    return json.loads(body)


def github_release(component):
    request = Request(RELEASES[component], headers={"Accept": "application/vnd.github+json",
                                                   "User-Agent": "AI Controls version check"})
    release = bounded_json(request)
    version = release.get("tag_name", "")
    if release.get("draft") or release.get("prerelease") or not re.fullmatch(r"(?:v?\d+(?:\.\d+){1,3}|b\d{1,8})", version):
        raise ValueError("Release feed returned an unsupported tag")
    result = {"version": version}
    if component == "ollama":
        result["assets"] = {}
        for system, name in OLLAMA_ASSETS.items():
            artifact = next((asset for asset in release.get("assets", []) if asset.get("name") == name), None)
            expected = f"https://github.com/ollama/ollama/releases/download/{version}/{name}"
            if artifact and artifact.get("browser_download_url") == expected:
                digest = artifact.get("digest", "")
                size = artifact.get("size", 0)
                if re.fullmatch(r"sha256:[0-9a-f]{64}", digest) and type(size) is int and 0 < size <= 8_000_000_000:
                    result["assets"][system] = {"name": name, "url": expected,
                                                "sha256": digest[7:], "size": size}
    if component == "llama.cpp" and version.startswith("v"):
        pointer = next((asset for asset in release.get("assets", []) if asset.get("name") == "nightly-tag.txt"), None)
        if pointer:
            expected_url = f"https://github.com/ggml-org/llama.cpp/releases/download/{version}/nightly-tag.txt"
            if pointer.get("browser_download_url") != expected_url:
                raise ValueError("Unexpected llama.cpp release pointer location")
            with urlopen(expected_url, timeout=6) as response:
                body = response.read(128)
            digest = "sha256:" + hashlib.sha256(body).hexdigest()
            build = body.decode("ascii").strip()
            if digest != pointer.get("digest") or not re.fullmatch(r"b\d{1,8}", build):
                raise ValueError("Unverified llama.cpp release pointer")
            result["build"] = build
    return result


def installed_ollama(port):
    if not port:
        return None
    try:
        return bounded_json(f"http://127.0.0.1:{port}/api/version", timeout=2).get("version")
    except (OSError, ValueError, AttributeError):
        return None


def version_order(version):
    version = version.removeprefix("v")
    if re.fullmatch(r"\d+(?:\.\d+){1,3}", version):
        return "release", tuple(int(part) for part in version.split("."))
    if re.fullmatch(r"b\d{1,8}", version):
        return "build", (int(version[1:]),)
    return None, ()


def comparison(installed, available):
    if not installed or not available:
        return "Unavailable"
    current_channel, current = version_order(installed)
    latest_channel, latest = version_order(available)
    if current_channel is None or current_channel != latest_channel:
        return "Different release channel"
    size = max(len(current), len(latest))
    current = current + (0,) * (size - len(current))
    latest = latest + (0,) * (size - len(latest))
    if current == latest:
        return "Current"
    return "Update available" if current < latest else "Installed version is newer"


def row(key, layer, label, installed, **details):
    return {"id": key, "layer": layer, "label": label, "installed": installed, **details}


def llama_available(installed, published):
    return published.get("build", published.get("version")) if installed and installed.startswith("b") else published.get("version")


def model_rows(models, ollama_port):
    rows = []
    for model in models:
        name = model.get("name", "")
        digest = model.get("digest", "").removeprefix("sha256:")
        if not name or not re.fullmatch(r"[0-9a-fA-F]{64}", digest):
            continue
        rows.append(row(f"model:{name}", "Model file", name, digest,
                        status="Installed from a pinned digest"))
        if not ollama_port:
            continue
        try:
            show = bounded_json(Request(f"http://127.0.0.1:{ollama_port}/api/show",
                                        data=json.dumps({"model": name}).encode(),
                                        headers={"Content-Type": "application/json"}), timeout=3)
            template = show.get("template", "")
        except (OSError, ValueError, AttributeError):
            template = ""
        if isinstance(template, str) and template:
            fingerprint = hashlib.sha256(template.encode()).hexdigest()
            rows.append(row(f"template:{name}", "Template", name, fingerprint,
                            status="Bundled with the installed model"))
    return rows


def windows_powershell(query, timeout):
    result = subprocess.run(("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", query),
                            capture_output=True, text=True, check=True, timeout=timeout,
                            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return json.loads(result.stdout or "[]")


def driver_releases():
    if os.name == "nt":
        updates = windows_powershell(WINDOWS_DRIVER_CHECK, 180)
        return {"updates": updates}
    result = subprocess.run(("dnf", "--quiet", "--cacheonly", "check-update", *DRIVER_PACKAGES),
                            capture_output=True, text=True, timeout=25, env=os.environ | {"LC_ALL": "C"})
    if result.returncode not in {0, 100}:
        raise ValueError("The package manager could not check its cached repositories")
    available = {}
    for line in result.stdout.splitlines():
        fields = line.split()
        if len(fields) >= 2 and fields[0].rsplit(".", 1)[0] in DRIVER_PACKAGES:
            available[fields[0].rsplit(".", 1)[0]] = fields[1]
    return {"updates": available}


def matching_driver(installed, offers):
    hardware = installed["DeviceID"].upper().split("\\")[:2]
    versions = []
    if len(hardware) < 2:
        return None
    for offer in offers:
        identity = str(offer.get("DriverHardwareID", "")).upper().split("\\")
        if len(identity) != 2 or hardware[0] != identity[0] or not (hardware[1] + "&").startswith(identity[1] + "&"):
            continue
        match = re.search(r"(?:^|\s)(\d+(?:\.\d+){2,3})\s*$", offer.get("Title", ""))
        if match and comparison(installed["DriverVersion"], match[1]) == "Update available":
            versions.append(match[1])
    return max(versions, key=lambda version: version_order(version)[1], default=None)


def driver_rows(releases):
    rows = []
    if os.name == "nt":
        query = ("Get-CimInstance Win32_PnPSignedDriver -Filter \"DeviceClass='DISPLAY'\" | "
                 "Select-Object DeviceID,DeviceName,DriverVersion,DriverProviderName | ConvertTo-Json -Compress")
        drivers = windows_powershell(query, 10)
        for entry in drivers if isinstance(drivers, list) else [drivers]:
            identity = hashlib.sha256(entry["DeviceID"].encode()).hexdigest()[:16]
            available = matching_driver(entry, releases.get("updates", []))
            rows.append(row(f"driver:{identity}", "GPU driver", entry["DeviceName"], entry["DriverVersion"],
                            latest=available, status="Windows Update offers a newer driver" if available
                            else releases.get("error", f"Installed · {entry['DriverProviderName']}")))
        return rows
    for card in sorted(Path("/sys/class/drm").glob("card[0-9]*")):
        if not re.fullmatch(r"card\d+", card.name):
            continue
        device = card / "device"
        driver = device / "driver"
        if not driver.exists():
            continue
        module = driver.resolve().name
        identifier = device.resolve().name
        rows.append(row(f"driver:{identifier}", "GPU driver", f"{module} · {identifier}", platform.release(),
                        latest=releases.get("updates", {}).get("kernel-core"), status="Part of the running Linux kernel"))
    for package in DRIVER_PACKAGES[1:]:
        result = subprocess.run(("rpm", "-q", "--queryformat", "%{VERSION}-%{RELEASE}", package),
                                capture_output=True, text=True, timeout=6)
        if result.returncode:
            continue
        available = releases.get("updates", {}).get(package)
        rows.append(row(f"driver-package:{package}", "GPU driver", package, result.stdout.strip(), latest=available,
                        status="Update available from the OS repository" if available else releases.get("error", "Installed")))
    return rows


class VersionChecks:
    def __init__(self):
        self.lock = Lock()
        self.checked = None
        self.followup = 0
        self.results = {}
        self.busy = False

    def start(self):
        Thread(target=self.run, daemon=True, name="AI stack version checks").start()

    def run(self):
        while True:
            with self.lock:
                self.busy = True
            self.fetch()
            time.sleep(max(1, self.followup - time.time()))

    def fetch(self):
        checked = time.time()
        latest = {}
        for component in RELEASES:
            try:
                latest[component] = github_release(component) | {"checked_at": checked}
            except (OSError, ValueError, AttributeError):
                latest[component] = {"error": "Release channel check failed"}
        try:
            latest["drivers"] = driver_releases() | {"checked_at": checked}
        except (OSError, ValueError, subprocess.SubprocessError):
            latest["drivers"] = {"error": "OS driver update check unavailable"}
        failed = any(item.get("error") for item in latest.values())
        with self.lock:
            self.results = {name: self.results.get(name, {}) | value if value.get("error") else value
                            for name, value in latest.items()}
            self.followup = checked + (RETRY_INTERVAL if failed else CHECK_INTERVAL)
            self.checked = checked
            self.busy = False

    def status(self):
        with self.lock:
            return self.results.copy(), self.checked, self.busy


@lru_cache(maxsize=16)
def executable_version(executable, _mtime):
    result = subprocess.run((executable, "--version"), capture_output=True, text=True,
                            timeout=10, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    match = re.search(r"^version:\s*(\S+)[^\n]*(?:\n|$)", result.stdout + "\n" + result.stderr, re.M)
    return match[1] if match else None


def runner_row(key, label, executable, published, custom=False):
    try:
        installed = executable_version(str(executable), executable.stat().st_mtime_ns)
    except (OSError, subprocess.SubprocessError):
        installed = None
    available = llama_available(installed, published)
    return row(key, "Runner", label, installed, latest=available,
               status="Custom build channel" if custom else published.get("error") or comparison(installed, available),
               source="https://github.com/ggml-org/llama.cpp/releases")


def configured_runners(latest):
    location = Path(os.environ.get("AI_CONTROLS_STACK_RUNNERS", "/etc/hal-controls/stack-runners.json"))
    try:
        engines = json.loads(location.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        engines = {"system-llama": {"label": "llama.cpp · system build", "executable": "/usr/local/bin/llama-bench",
                                    "custom": True}}
    rows = []
    published = latest.get("llama.cpp", {})
    for key, engine in engines.items():
        executable = Path(engine["executable"])
        if "recorded_version" not in engine:
            rows.append(runner_row(key, engine["label"], executable, published, custom=engine.get("custom", False)))
            continue
        try:
            installed = engine["recorded_version"] if executable.stat().st_mtime_ns == engine["modified_ns"] else None
        except OSError:
            installed = None
        rows.append(row(key, "Runner", engine["label"], installed, latest=published.get("version"),
                        status="Custom build channel" if installed else "Installed version requires a new local probe",
                        source="https://github.com/ggml-org/llama.cpp/releases"))
    return rows


def snapshot(checks, ports, models, extra_rows):
    latest, checked, busy = checks.status()
    ollama = ports.get("ollama")
    version = installed_ollama(ollama)
    published = latest.get("ollama", {})
    rows = [row("ollama", "Runner", "Ollama", version, latest=published.get("version"),
                status=published.get("error") or comparison(version, published.get("version")),
                source="https://github.com/ollama/ollama/releases")]
    rows += extra_rows(latest)
    rows += [row(f"port:{key}", "Port", key.replace("-", " ").capitalize(), str(port),
                 status="Configured loopback port") for key, port in ports.items() if port]
    rows += model_rows(models(), ollama)
    rows.append(row("python", "Tool", "Python", platform.python_version(), status="Running interpreter"))
    try:
        rows += driver_rows(latest.get("drivers", {}))
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        rows.append(row("driver:unavailable", "GPU driver", "Graphics driver", None, status="Detection unavailable"))
    stamp = datetime.fromtimestamp(checked, timezone.utc).isoformat() if checked else None
    return {"components": rows, "checking": busy, "checked_at": stamp}


def download_artifact(artifact, directory):
    target = Path(directory) / artifact["name"]
    digest = hashlib.sha256()
    size = 0
    with urlopen(artifact["url"], timeout=30) as stream, target.open("xb") as out:
        while chunk := stream.read(1024 * 1024):
            size += len(chunk)
            if size > artifact["size"]:
                raise ValueError("The installer was larger than the published release")
            digest.update(chunk)
            out.write(chunk)
    if size != artifact["size"] or digest.hexdigest() != artifact["sha256"]:
        raise ValueError("The installer did not match the release checksum")
    return target
