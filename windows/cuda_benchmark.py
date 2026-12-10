"""Run local NormieBench CUDA trials with GPU temperature monitoring."""

from argparse import Namespace
import csv
import json
from pathlib import Path
import platform
import re
import subprocess
import sys
import tempfile
import time


RUNNER = Path(__file__).resolve().parent.parent / "normiebench" / "runner"
sys.path.insert(0, str(RUNNER))
from normiebench import PROFILE, DEVICE, DEVICE_MEMORY, engine_env, plan, samples_for, save, scores, shapes
from result_document import document


NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def gpu_status(index):
    data = subprocess.check_output([
        "nvidia-smi", "--id", str(index),
        "--query-gpu=name,temperature.gpu,memory.total,memory.used,utilization.gpu,power.draw,fan.speed,uuid,pci.bus_id,driver_version",
        "--format=csv,noheader,nounits",
    ], text=True, timeout=10, creationflags=NO_WINDOW)
    name, temperature, memory, used, load, watts, fan, uuid, pci, driver = next(csv.reader(data.splitlines()))

    def number(value):
        try:
            return float(value)
        except ValueError:
            return None

    return {"gpu": name.strip(), "temperature": number(temperature),
            "gpu_memory_bytes": int(memory) * 1024**2, "gpu_used_bytes": int(used) * 1024**2,
            "gpu_load_percent": number(load), "gpu_watts": number(watts), "gpu_fan_percent": number(fan),
            "gpu_id": uuid.strip(), "pci": pci.strip(), "gpu_driver": driver.strip()}


def devices(engine):
    result = subprocess.run([str(engine), "--offline", "--list-devices"],
                            env=engine_env([str(engine.parent)]), capture_output=True,
                            text=True, check=True, timeout=120, creationflags=NO_WINDOW)
    listing = result.stdout + result.stderr
    known = {device: {"gpu": name, "gpu_memory_bytes": int(memory) * 1024**2}
             for device, name, memory in DEVICE_MEMORY.findall(listing)}
    return {name: known.get(name, {"gpu": name}) for name in sorted(set(DEVICE.findall(listing)))}


def visible_cuda(engine):
    return [name for name in devices(engine) if name.upper().startswith("CUDA")]


def build_label(engine):
    result = subprocess.run([str(engine), "--offline", "--version"], env=engine_env([str(engine.parent)]),
                            capture_output=True, text=True, timeout=15, creationflags=NO_WINDOW)
    version = re.search(r"\bbuild\s+(\d+)\s*,\s*commit\s+([0-9a-f]+)", result.stdout + result.stderr, re.I)
    if version:
        return f"b{version[1]} ({version[2]})"
    return "Configured build"


class CooldownLimitReached(RuntimeError):
    """The job has already used its allowed GPU cooldowns."""


class ThermalMonitor:
    max_cooldowns = 10

    def __init__(self, index, ceiling, resume, stop=None, sensor=None):
        if not 45 <= resume < ceiling <= 95:
            raise ValueError("Set a GPU resume threshold below the stop temperature")
        self.index = index
        self.ceiling = ceiling
        self.resume = resume
        self.stop = stop
        self.sensor = sensor or (lambda: gpu_status(self.index)["temperature"])
        self.peak = 0
        self.cooldowns = 0
        self.cooling = False
        self.limit_reached = False

    def temperature(self):
        if self.stop is not None and self.stop.is_set():
            raise RuntimeError("CUDA benchmark stopped")
        current = self.sensor()
        if current is None or not 0 < current < 150:
            raise ValueError("GPU temperature sensor returned an invalid value")
        self.peak = max(self.peak, current)
        return current

    def cool(self, update):
        if self.cooldowns >= self.max_cooldowns:
            self.limit_reached = True
            raise CooldownLimitReached(f"The GPU reached {self.ceiling} °C after {self.max_cooldowns} cooldowns")
        self.cooldowns += 1
        self.cooling = True
        try:
            update(f"Cooling GPU to {self.resume} °C · cooldown {self.cooldowns} of {self.max_cooldowns}")
            while self.temperature() > self.resume:
                if self.stop is None:
                    time.sleep(5)
                else:
                    self.stop.wait(5)
        finally:
            self.cooling = False
        update(f"GPU cooled to {self.resume} °C or below · resuming the benchmark")

    def summary(self):
        return {"peak_c": self.peak, "stop_c": self.ceiling, "resume_c": self.resume,
                "cooldowns": self.cooldowns, "max_cooldowns": self.max_cooldowns,
                "cooling": self.cooling, "limit_reached": self.limit_reached}

    def run(self, command, env, update):
        while True:
            if self.temperature() >= self.ceiling:
                self.cool(update)
            with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as error:
                process = subprocess.Popen(command, env=env, stdout=output, stderr=error,
                                           stdin=subprocess.DEVNULL, creationflags=NO_WINDOW)
                hot = False
                deadline = time.monotonic() + 600
                try:
                    while process.poll() is None:
                        if self.temperature() >= self.ceiling:
                            hot = True
                            break
                        if time.monotonic() >= deadline:
                            raise TimeoutError("CUDA benchmark trial exceeded ten minutes")
                        time.sleep(2)
                finally:
                    if process.poll() is None:
                        process.kill()
                    process.wait()
                if not hot:
                    if process.returncode:
                        error.seek(0)
                        hint = error.read().decode("utf-8", errors="replace")[-1200:]
                        raise RuntimeError(f"CUDA benchmark exited with status {process.returncode}: {hint}")
                    output.seek(0)
                    return json.load(output)
            self.cool(update)


def flags(candidate):
    batch, cache, flash = candidate
    return [f"-b={batch}", f"-ub={min(batch, 512)}", f"-ctk={cache}", f"-ctv={cache}", f"-fa={flash}"]


def run(engine, model, device, index, threads, monitor, progress, *, optimize, saved_flags=(), hardware=None):
    listing = devices(engine)
    if device not in listing:
        raise ValueError("The selected engine does not expose the configured GPU")
    backend = device.rstrip("0123456789").lower()
    initial = hardware or (gpu_status(index) if backend == "cuda" else listing[device])
    args = Namespace(engine=engine, model=model, gpu=[device], library_dir=[], split=None,
                     split_mode="layer", threads=threads, flag=list(saved_flags))
    approved = plan(args)
    env = engine_env([str(engine.parent)])
    size = sum(part["bytes"] for part in approved["model_files"])
    if initial.get("gpu_memory_bytes") and size >= initial["gpu_memory_bytes"]:
        raise ValueError("The model is too large for full offload on the selected CUDA GPU")
    started = time.monotonic()

    def measure(chosen, repetitions):
        args.flag = chosen
        current = plan(args)
        if (current["engine_sha256"], current["model_files"]) != (
                approved["engine_sha256"], approved["model_files"]):
            raise ValueError("The engine or model changed after the run started")
        command = current["measured_command"][:-1] + [str(repetitions), "--offline"]
        rows = monitor.run(command, env, progress)
        samples_for(rows, shapes(), repetitions)
        for row in rows:
            settings = current["settings"]
            if (backend.upper() not in row["backends"].upper() or row["n_gpu_layers"] < 1
                    or row["type_k"] != settings["-ctk"] or row["type_v"] != settings["-ctv"]
                    or row["n_batch"] != int(settings["-b"]) or row["n_ubatch"] != int(settings["-ub"])
                    or bool(row["flash_attn"]) != (settings["-fa"] == "on")):
                raise ValueError("The engine did not apply the requested GPU settings")
        return rows

    progress(f"Warming up {backend.upper()} and checking GPU temperature")
    monitor.run(approved["warmup_command"] + ["--offline"], env, progress)
    screen = []
    attempts = []
    if optimize:
        candidates = [(batch, cache, flash) for batch in (128, 256, 512, 1024, 2048)
                      for cache, flash in (("f16", "off"), ("f16", "on"),
                                           ("q8_0", "on"), ("q4_0", "on"))]
        for number, candidate in enumerate(candidates, 1):
            progress(f"Screening configuration {number} of {len(candidates)}")
            try:
                rows = measure(flags(candidate), 1)
                seconds = sum(row["samples_ns"][0] for row in rows if row["n_prompt"] and row["n_gen"]) / 1e9
                screen.append((seconds, candidate))
            except CooldownLimitReached:
                raise
            except (RuntimeError, ValueError, TimeoutError) as exc:
                if monitor.stop is not None and monitor.stop.is_set():
                    raise
                attempts.append({"flags": flags(candidate), "error": str(exc)})
        finalists = [flags(candidate) for _, candidate in sorted(screen)[:3]]
    else:
        finalists = [list(saved_flags)]
    confirmed = []
    for number, chosen in enumerate(finalists, 1):
        progress(f"Verifying configuration {number} of {len(finalists)} with three repetitions")
        rows = measure(chosen, PROFILE["repetitions"])
        result = scores(rows, accelerated=True)
        attempts.append({"flags": chosen, "scores": result})
        if result["stable"]:
            confirmed.append((result["score"], chosen, rows, result))
    if not confirmed:
        raise RuntimeError("No configuration produced a stable benchmark result")
    _, chosen, rows, result = max(confirmed, key=lambda item: item[0])
    hardware = {**initial, "os": platform.system(), "os_version": platform.release(), "kernel": platform.version(),
                "arch": "x86_64", "physical_cores": threads}
    report = document(PROFILE, rows, result, approved["model_files"], hardware,
                      {"total_ms": int((time.monotonic() - started) * 1000)}, backend=backend,
                      devices=[int(re.search(r"\d+$", device)[0])], created_at=int(time.time()))
    report["local_sweep"] = {"flags": chosen, "screen": screen, "trials": attempts, "thermal": monitor.summary()}
    return report
