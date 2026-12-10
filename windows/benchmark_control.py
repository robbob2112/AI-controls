"""Serve the local AI Controls pages on Windows and Linux."""

import argparse
from contextlib import closing
from dataclasses import dataclass, field
from datetime import datetime
from hashlib import sha256
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
import json
from pathlib import Path
import re
import socket
import ssl
import subprocess
from subprocess import SubprocessError
import sys
import threading
import time
from urllib.parse import urlsplit
from uuid import uuid4

import cuda_benchmark
import chat_internet
from hardware_history import History
import hardware_inventory
import local_controls
import lan_auth
import shared_chat
import shared_model_control
import model_catalog
import model_fit
import standardized
from local_models import installed

INSTALL_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(INSTALL_ROOT / "libexec"))
import ai_stack_versions
from stack_updates import OllamaUpdates


@dataclass
class Benchmarks:
    options: argparse.Namespace
    lock: threading.Lock = field(default_factory=threading.Lock)
    stopping: threading.Event = field(default_factory=threading.Event)
    shutdown: threading.Event = field(default_factory=threading.Event)
    current: dict = field(default_factory=lambda: {"status": "idle"})
    result: dict | None = None
    thread: threading.Thread | None = None
    pending: list = field(default_factory=list)
    reservation_file: Path | None = None
    maintenance: threading.Event = field(default_factory=threading.Event)

    def __post_init__(self):
        devices = cuda_benchmark.devices(self.options.engine)
        backend = self.options.backend
        if backend == "auto":
            backend = "cuda" if any(name.upper().startswith("CUDA") for name in devices) else "vulkan"
        prefix = {"cuda": "CUDA", "vulkan": "Vulkan"}[backend]
        self.device = f"{prefix}{self.options.gpu}"
        gpu_name = getattr(self.options, "gpu_name", None)
        if gpu_name:
            targets = {device: detail["gpu"] for device, detail in devices.items() if device.startswith(prefix)}
            matches = [device for device, name in targets.items() if gpu_name.casefold() in name.casefold()]
            if len(matches) != 1:
                choices = ", ".join(f"{device}: {name}" for device, name in targets.items())
                raise ValueError(f"Choose a GPU name matching one {prefix} device. Detected: {choices or 'none'}")
            self.device = matches[0]
            self.options.gpu = int(self.device.removeprefix(prefix))
        if self.device not in devices:
            raise ValueError(f"{self.device} is unavailable in the supplied {prefix} engine")
        self.device_details = devices[self.device]
        self.backend = backend
        self.gpu_weight_limit = model_fit.capacity(self.device_details.get("gpu_memory_bytes"))
        self.engines = {backend: (self.options.engine, self.device, self.device_details)}
        if self.options.vulkan_engine:
            if backend != "cuda":
                raise ValueError("A secondary Vulkan engine requires a primary CUDA engine")
            engine = self.options.vulkan_engine.resolve(strict=True)
            targets = [(name, detail) for name, detail in cuda_benchmark.devices(engine).items()
                       if name.lower().startswith("vulkan") and detail["gpu"] == self.device_details["gpu"]]
            if len(targets) != 1:
                raise ValueError("The Vulkan engine must expose the same NVIDIA GPU as the primary CUDA engine")
            target, details = targets[0]
            self.engines["vulkan"] = (engine, target, details)
        vulkan = self.options.vulkan_engine or (self.options.engine if backend == "vulkan" else None)
        if vulkan:
            for target, details in cuda_benchmark.devices(vulkan).items():
                if target.startswith("Vulkan") and details["gpu"] != self.device_details["gpu"]:
                    key = "vulkan-" + sha256(details["gpu"].encode()).hexdigest()[:12]
                    if key in self.engines:
                        raise ValueError("Cannot distinguish two Vulkan adapters with the same name")
                    self.engines[key] = (vulkan, target, details)
        self.builds = {backend: {"default": (*target, cuda_benchmark.build_label(target[0]))}
                       for backend, target in self.engines.items()}
        for entry in self.options.alternate_engine:
            label, separator, name = entry.partition("=")
            if not separator or not label.strip() or len(label) > 70:
                raise ValueError("Set alternate engines as a label, an equals sign, and a reviewed executable path")
            engine = Path(name).resolve(strict=True)
            discovered = cuda_benchmark.devices(engine)
            matched = False
            for backend, (default, _, info) in self.engines.items():
                if engine == default:
                    continue
                devices_on_card = [(device, detail) for device, detail in discovered.items()
                                   if device.lower().startswith(backend) and detail["gpu"] == info["gpu"]]
                if len(devices_on_card) == 1:
                    identifier = sha256(str(engine).encode()).hexdigest()[:16]
                    self.builds[backend][identifier] = (engine, *devices_on_card[0], label.strip())
                    matched = True
            if not matched:
                raise ValueError("An alternate engine must expose the configured GPU on an installed backend")
        self.options.reports.mkdir(parents=True, exist_ok=True)
        self.history = History(self.options.reports)
        self.evalplus = (standardized.EvalPlus(self.options.evalplus_fixtures, self.options.evalplus_image,
                                               self.options.evalplus_distro, self.options.bigcodebench_image,
                                               self.options.livecodebench_source, self.options.fixed_fixtures)
                         if self.options.evalplus_fixtures else None)
        records = local_controls.load_settings(self.options.reports / "benchmark-queue.json")
        self.pending = records.get("pending", []) if isinstance(records, dict) else []

    def defaults_file(self, backend=None):
        return self.options.reports / f"windows-{backend or self.backend}-model-defaults.json"

    def temperature(self):
        value = self.read_temperature()
        if value is None or not 0 < value < 150:
            raise ValueError("GPU temperature sensor returned an invalid value")
        return value

    def read_temperature(self):
        if self.options.temperature_file:
            return local_controls.temperature_file(self.options.temperature_file)
        if self.options.lhm_sensor:
            logged = local_controls.monitor_log(self.options.lhm_log_dir)
            if logged:
                sensor = next((item for item in logged["sensors"] if item["Identifier"] == self.options.lhm_sensor
                               and item["SensorType"] == "Temperature"), None)
                if sensor:
                    return sensor["Value"]
            return local_controls.libre_temperature(self.options.lhm_sensor)
        if self.backend == "cuda":
            return cuda_benchmark.gpu_status(self.options.gpu)["temperature"]
        raise ValueError("Configure a temperature sensor before running a Vulkan benchmark")

    def gpu(self, backend=None):
        measured = dict(self.engines[backend or self.backend][2])
        if self.backend == "cuda":
            stats = cuda_benchmark.gpu_status(self.options.gpu)
            if backend and backend != self.backend:
                stats.pop("gpu_memory_bytes")
            measured.update(stats)
            if not (self.options.temperature_file or self.options.lhm_sensor):
                value = stats["temperature"]
                measured["temperature"] = value if value is not None and 0 < value < 150 else None
                return measured
        try:
            measured["temperature"] = self.temperature()
        except (OSError, ValueError, SubprocessError):
            measured["temperature"] = None
        return measured

    def short_test(self, model, backend):
        if not isinstance(backend, str) or not isinstance(model, str) or backend not in self.engines or model not in self.inventory():
            raise ValueError("Choose a detected adapter and an installed model")
        engine, device, details = self.engines[backend]
        with self.lock:
            if self.current.get("status") == "running" or self.pending or self.maintenance.is_set():
                raise ValueError("Wait for the active benchmark or update to finish")
            self.current.update(status="running", message="Running 32-token GPU test", model=model)
        try:
            path = self.inventory()[model]
            measured = subprocess.run([str(engine), "-m", str(path), "-dev", device,
                                       "-ngl", "99", "-p", "32", "-n", "32", "-r", "1", "-o", "json"],
                                      env=cuda_benchmark.engine_env([str(engine.parent)]),
                                      capture_output=True, text=True, timeout=180, check=True,
                                      creationflags=cuda_benchmark.NO_WINDOW)
            rows = json.loads(measured.stdout)
            prompt = next(row["avg_ts"] for row in rows if row["n_prompt"] == 32)
            generation = next(row["avg_ts"] for row in rows if row["n_gen"] == 32)
            result = {"suite":"32-token GPU test", "model":model, "gpu":details["gpu"],
                      "device":device, "prompt_tokens_per_s":prompt, "generation_tokens_per_s":generation,
                      "backend":backend.split("-")[0], "requested_device":details["gpu"],
                      "scores":{"prompt_tokens_per_second":prompt, "generation_tokens_per_second":generation},
                      "samples":rows, "created_at_unix":time.time()}
            filename = "normiebench-short-" + uuid4().hex + ".json"
            cuda_benchmark.save(self.options.reports, result, filename)
            return {**result, "report":filename}
        finally:
            with self.lock:
                self.current.update(status="idle", message="Ready")

    def defaults(self, backend=None):
        file = self.defaults_file(backend)
        if not file.exists():
            return {}
        return json.loads(file.read_text(encoding="utf-8"))

    def inventory(self):
        models = {}
        for name, path in installed(self.options.models_dir).items():
            try:
                if 0 < model_fit.weights_bytes(path) <= self.gpu_weight_limit:
                    models[name] = path
            except OSError:
                continue
        return models

    def model_inventory(self):
        runtime = local_controls.inventory()
        runtime["models"] = [item for item in runtime["models"] if 0 < item.get("size", 0) <= self.gpu_weight_limit]
        split = []
        if self.options.split_models:
            hardware = self.host_status()
            free = hardware["computer"].get("FreePhysicalMemory")
            split = model_fit.split_inventory(self.options.split_models, self.gpu_weight_limit, free)
        return {**runtime, "local_files": sorted({path.name for name, path in self.inventory().items()
                                                 if not name.startswith("ollama:")}),
                "split_models": split, "gpu_weight_limit": self.gpu_weight_limit,
                "settings": local_controls.load_settings(self.options.reports / "windows-model-load.json")}

    def stack_components(self, latest):
        published = latest.get("llama.cpp", {})
        rows = []
        for backend, builds in self.builds.items():
            for name, build in builds.items():
                identifier = f"llama:{backend}:{name}"
                label = f"llama.cpp · {backend.upper()} · {name}"
                version = build[3]
                channel_version = version.split(" ", 1)[0]
                available = ai_stack_versions.llama_available(channel_version, published)
                rows.append(ai_stack_versions.row(identifier, "Runner", label, version, latest=available,
                            status=published.get("error") or ai_stack_versions.comparison(channel_version, available),
                            source="https://github.com/ggml-org/llama.cpp/releases"))
        for name, model in installed(self.options.models_dir).items():
            if not name.startswith("ollama:"):
                try:
                    size = model.stat().st_size
                except OSError:
                    continue
                rows.append(ai_stack_versions.row(f"file:{model.name}", "Model file", model.name,
                                                  str(size) + " bytes", status="Local GGUF file"))
        return rows

    def state(self):
        models = [{"id": name, "label": name if name.startswith("ollama:") else path.name}
                  for name, path in self.inventory().items()]
        gpu = self.gpu()
        with self.lock:
            return {"host": socket.gethostname(), "models": models, "device": self.device, "backend": self.backend,
                    "gpu": gpu, "threads": self.options.threads, "current": self.current.copy(), "result": self.result,
                    "defaults": self.defaults(), "pending": list(self.pending),
                    "engines": {name: {"device": device, "gpu": detail["gpu"], "defaults": self.defaults(name),
                                       "builds": [{"id": key, "label": build[3], "device": build[1]}
                                                  for key, build in self.builds[name].items()]}
                                for name, (_, device, detail) in self.engines.items()},
                    "workloads": cuda_benchmark.PROFILE["diagnostics"] + cuda_benchmark.PROFILE["workloads"],
                    "repetitions": cuda_benchmark.PROFILE["repetitions"],
                    "coding_suite_catalog": self.evalplus.catalog() if self.evalplus else standardized.suite_catalog(),
                    "coding_suites": self.evalplus.available() if self.evalplus else {}}

    def monitor_host(self):
        while not self.shutdown.is_set():
            try:
                self.history.record(self.host_status())
            except (OSError, ValueError, SubprocessError):
                pass
            self.shutdown.wait(60)

    def host_status(self):
        return local_controls.status(self.options.reports, self.gpu(), self.options.lhm_log_dir)

    def start(self, model, optimize, settings=None, *, placement="now", earliest="", cooldown=0, backend=None,
              suite="normiebench", coding_settings=None, engine_build="default"):
        if type(optimize) is not bool:
            raise ValueError("Choose benchmark or optimization sweep")
        path = self.inventory().get(model)
        if not path:
            raise ValueError("Select an installed GGUF model")
        if placement not in ("now", "start", "end"):
            raise ValueError("Choose a supported queue placement")
        if type(cooldown) is not int or not 0 <= cooldown <= 30:
            raise ValueError("Cooldown must be 0 to 30 minutes")
        if backend is not None and (not isinstance(backend, str) or
                                    (backend not in self.engines and not (backend == "all" and optimize))):
            raise ValueError("Choose an installed backend")
        if not isinstance(suite, str):
            raise ValueError("Choose an installed test suite")
        if suite != "normiebench":
            if optimize or not self.evalplus or suite not in self.evalplus.available():
                raise ValueError("Choose a configured coding suite without a NormieBench sweep")
            coding_settings = standardized.settings({} if coding_settings is None else coding_settings)
        targets = ([key for key, (_, _, card) in self.engines.items() if card["gpu"] == self.device_details["gpu"]]
                   if backend == "all" else [backend or self.backend])
        if not isinstance(engine_build, str) or any(engine_build not in self.builds[target] for target in targets):
            raise ValueError("Choose an installed build for the selected backend")
        if not isinstance(earliest, str):
            raise ValueError("Choose a valid start time")
        scheduled = datetime.fromisoformat(earliest).timestamp() if earliest else 0
        if any(self.engines[target][2]["gpu"] != self.device_details["gpu"] for target in targets):
            raise ValueError("Use the short test on adapters without a configured temperature sensor")
        self.temperature()
        with self.lock:
            if len(self.pending) + len(targets) > 50:
                raise ValueError("The benchmark queue already has 50 tests")
            label = model.removeprefix("ollama:") if model.startswith("ollama:") else path.name
            jobs = [{"id": uuid4().hex, "model": model, "label": label, "backend": target, "optimize": optimize,
                     "engine_build": engine_build, "engine_label": self.builds[target][engine_build][3],
                     "gpu_name": self.builds[target][engine_build][2]["gpu"],
                     "flags": self.defaults(target).get(model, []) if settings is None else local_controls.benchmark_flags(settings),
                     "earliest": scheduled, "cooldown": cooldown, "suite": suite,
                     "coding_settings": coding_settings} for target in targets]
            pending = self.pending + jobs if placement == "end" else jobs + self.pending
            self.write_queue(pending)
        return {"started": True, "queued": True, "id": jobs[0]["id"], "jobs": len(jobs)}

    def write_queue(self, pending):
        cuda_benchmark.save(self.options.reports, {"pending": pending}, "benchmark-queue.json")
        self.pending = pending

    def write_reservation(self, running):
        if self.reservation_file is not None:
            cuda_benchmark.save(self.reservation_file.parent,
                                {"running": running, "expires": time.time() + 86400 if running else 0},
                                self.reservation_file.name)

    def schedule(self):
        while not self.shutdown.wait(1):
            with self.lock:
                if self.maintenance.is_set() or self.current.get("status") == "running" or (self.thread and self.thread.is_alive()):
                    continue
                job = next((entry for entry in self.pending if entry["earliest"] <= time.time()), None)
                if not job:
                    continue
                try:
                    self.write_reservation(True)
                    self.write_queue([entry for entry in self.pending if entry["id"] != job["id"]])
                except OSError as error:
                    self.current = {"status": "idle", "message": f"Queued benchmark will retry: {error}"}
                    continue
                self.stopping.clear()
                self.current = {**job, "status": "running",
                                "backend": job.get("backend", self.backend), "message": "Preparing the local engine",
                                "started": time.time()}
                self.result = None
                self.thread = threading.Thread(target=self.benchmark, args=(job,), daemon=True)
                self.thread.start()

    def change_queue(self, identifier, action):
        with self.lock:
            if action == "stop" and self.current.get("id") == identifier and self.current["status"] == "running":
                self.stopping.set()
                return {"updated": True}
            pending = list(self.pending)
            index = next((i for i, entry in enumerate(pending) if entry["id"] == identifier), None)
            if index is None:
                raise ValueError("The test is no longer pending")
            if action == "remove":
                pending.pop(index)
            elif action in ("up", "down"):
                other = index + (-1 if action == "up" else 1)
                if 0 <= other < len(pending):
                    pending[index], pending[other] = pending[other], pending[index]
            else:
                raise ValueError("Choose a supported queue action")
            self.write_queue(pending)
            return {"updated": True}

    def benchmark(self, job):
        def progress(message):
            with self.lock:
                self.current["message"] = message
                self.current["progress_at"] = time.time()
                if monitor is not None:
                    self.current["thermal"] = monitor.summary()

        options = self.options
        suite = job.get("suite", "normiebench")
        backend = job.get("backend", self.backend)
        monitor = None
        try:
            path = self.inventory().get(job["model"])
            if not path:
                raise ValueError("The queued model is no longer installed")
            build_id = job.get("engine_build", "default")
            if build_id not in self.builds[backend]:
                raise ValueError("The queued llama.cpp build is no longer installed")
            engine, device, gpu_details, label = self.builds[backend][build_id]
            gpu_name = gpu_details["gpu"]
            if job.get("gpu_name", gpu_name) != gpu_name:
                raise ValueError("The queued GPU differs from the configured GPU. Queue the test again for the intended adapter.")
            if gpu_name != self.device_details["gpu"]:
                raise ValueError("A matching sensor is required for a sustained benchmark on this adapter")
            initial = self.temperature()
            monitor = cuda_benchmark.ThermalMonitor(options.gpu, options.stop_temp, options.resume_temp,
                                                    self.stopping, self.temperature)
            if suite == "normiebench":
                report = cuda_benchmark.run(engine, path, device, options.gpu, options.threads,
                                            monitor, progress, optimize=job["optimize"],
                                            saved_flags=job["flags"], hardware=self.gpu(backend))
            else:
                if not self.evalplus:
                    raise ValueError("The queued coding suite is no longer configured")
                report = self.evalplus.run(options.reports, suite, path, engine, device, job["flags"], options.threads,
                                           job["coding_settings"], monitor, progress)
            report["local_job"] = {key: job[key] for key in ("label", "optimize", "flags", "cooldown")}
            if job["model"].startswith("ollama:"):
                report["local_job"]["model_name"] = job["model"].removeprefix("ollama:")
            report["local_job"]["suite"] = suite
            report["local_job"].update(engine_build=build_id, engine_label=label, gpu_name=gpu_name, device=device)
            if suite != "normiebench":
                report["thermal"] = monitor.summary()
            saved = cuda_benchmark.save(options.reports, report)
            with self.lock:
                self.result = {"report": saved.name, "scores": report.get("scores"),
                               "sweep": report.get("local_sweep"), "optimized": job["optimize"], "backend": backend,
                               "coding": ({key: report[key] for key in ("suite", "scored", "passed", "pass_at_1", "subset")}
                                          if suite != "normiebench" else None)}
            if job["cooldown"]:
                deadline = time.monotonic() + 60 * job["cooldown"]
                while (time.monotonic() < deadline and not self.stopping.is_set()
                       and self.temperature() > initial):
                    progress(f"Cooling GPU toward its starting temperature of {initial} °C")
                    self.stopping.wait(5)
            with self.lock:
                self.current.update(status="complete", message="Report saved locally", thermal=monitor.summary())
        except (OSError, ValueError, RuntimeError, SubprocessError, KeyError, TypeError) as error:
            failed = "stopped" if self.stopping.is_set() else "failed"
            model = job["model"].removeprefix("ollama:") if job["model"].startswith("ollama:") else job["label"]
            details = {"status": failed, "backend": backend, "model": model,
                       "created_at_unix": time.time(), "engine": job.get("engine_label"),
                       "suite": standardized.SUITES[suite][0] if suite in standardized.SUITES else "NormieBench",
                       "local_error": str(error), "publication": "local-only",
                       "local_job": {"label": model, "flags": job.get("flags", []), "gpu_name": job.get("gpu_name")}}
            if monitor is not None:
                details["thermal"] = monitor.summary()
            try:
                path = cuda_benchmark.save(options.reports, details, f"normiebench-{failed}-{job['id']}.json")
                details["report"] = path.name
            except OSError:
                pass
            with self.lock:
                self.current.update(status=failed, message=str(error), report=details.get("report"),
                                    thermal=details.get("thermal"))
        finally:
            try:
                self.write_reservation(False)
            except OSError as error:
                print(f"Could not clear the benchmark reservation: {error}", flush=True)

    def save_settings(self, model):
        with self.lock:
            if (model != self.current.get("model") or not self.result or not self.result["optimized"]):
                raise ValueError("Complete an optimization sweep for this model first")
            backend = self.result["backend"]
            entries = self.defaults(backend)
            entries[model] = self.result["sweep"]["flags"]
            cuda_benchmark.save(self.options.reports, entries, self.defaults_file(backend).name)
        return {"saved": True}

    def save_manual_settings(self, model, settings, backend=None):
        if model not in self.inventory():
            raise ValueError("Select an installed GGUF model")
        flags = local_controls.benchmark_flags(settings)
        if backend is not None and (not isinstance(backend, str) or backend not in self.engines):
            raise ValueError("Choose an installed backend")
        with self.lock:
            entries = self.defaults(backend)
            entries[model] = flags
            cuda_benchmark.save(self.options.reports, entries, self.defaults_file(backend).name)
        return {"saved": True}

    def save_report_settings(self, name):
        path = local_controls.report_path(self.options.reports, name)
        report = json.loads(path.read_text(encoding="utf-8-sig"))
        backend = report.get("backend")
        job = report.get("local_job", {})
        if backend not in self.engines or not job.get("optimize") or report["scores"].get("stable") is not True:
            raise ValueError("Choose a stable local optimization report for an installed backend")
        gpu_name = job.get("gpu_name")
        if gpu_name and gpu_name != self.engines[backend][2]["gpu"]:
            raise ValueError("This optimization report belongs to a different GPU. Run a sweep for the configured adapter.")
        choices = [model for model, weight in self.inventory().items() if weight.name == job.get("label")]
        if len(choices) != 1:
            raise ValueError("The report model is missing or its name is ambiguous")
        flags = report["local_sweep"]["flags"]
        values = dict(flag.split("=", 1) for flag in flags)
        fields = {"-b": "batch", "-ub": "microbatch", "-t": "threads", "-ngl": "offload"}
        settings = {fields[flag]: int(values[flag]) for flag in fields.keys() & values.keys()}
        settings.update(kv=values.get("-ctk", "f16"), flash=values.get("-fa", "off"))
        return self.save_manual_settings(choices[0], settings, backend)


class Page(BaseHTTPRequestHandler):
    def setup(self):
        if getattr(self.server, "scheme", "http") == "https":
            self.request.settimeout(20)
        super().setup()

    def local_chat_client(self):
        client = IPv4Address(self.client_address[0])
        return client.is_loopback or client == self.server.benchmarks.options.lan_address

    def shared_chat_client(self):
        login = getattr(self.server, "login", None)
        return login.authorized(self) if login is not None else self.local_chat_client()

    def require_login(self):
        login = getattr(self.server, "login", None)
        return login is not None and login.intercept(self)

    def update_operator(self):
        login = getattr(self.server, "login", None)
        if login is not None:
            return login.authorized(self)
        port = self.server.server_port
        return (IPv4Address(self.client_address[0]).is_loopback and
                self.headers.get("Host") in {f"127.0.0.1:{port}", f"localhost:{port}"})

    def reply(self, status, payload, media_type="application/json; charset=utf-8"):
        body = json.dumps(payload).encode() if isinstance(payload, dict) else payload
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        origin = self.headers.get("Origin")
        options = self.server.benchmarks.options
        client = IPv4Address(self.client_address[0])
        hosts = {f"127.0.0.1:{port}", f"localhost:{port}"} if client.is_loopback else set()
        if options.lan_subnet and (client.is_loopback or client in options.lan_subnet):
            hosts.add(f"{options.lan_address}:{port}")
        scheme = getattr(self.server, "scheme", "http")
        return host in hosts and (origin is None or origin == f"{scheme}://{host}")

    def do_GET(self):
        if not self.allowed():
            self.reply(403, {"error": "Use an allowed AI Controls address"})
            return
        if self.require_login():
            return
        if shared_chat.dispatch(self) or shared_model_control.dispatch(self):
            return
        url = urlsplit(self.path)
        path = url.path
        routes = {"/status": "status", "/results": "results", "/models": "models", "/chat": "chat",
                  "/llama/benchmark-results": "results", "/llama/model-control": "models", "/llama/": "chat"}
        view = ("local_controls.html", "text/html; charset=utf-8")
        assets = {path: view for path in routes} | {
            "/": ("benchmark_control.html", "text/html; charset=utf-8"),
            "/llama/benchmark-control": ("benchmark_control.html", "text/html; charset=utf-8"),
            "/benchmark-control.js": ("benchmark_control.js", "text/javascript; charset=utf-8"),
            "/local-controls.js": ("local_controls.js", "text/javascript; charset=utf-8"),
            "/controls.css": ("controls.css", "text/css; charset=utf-8"),
        }
        benchmarks = self.server.benchmarks
        folder = benchmarks.options.reports
        version_assets = {"/versions": ("ai-stack-versions.html", "text/html; charset=utf-8"),
                          "/ai-stack-versions.js": ("ai-stack-versions.js", "text/javascript; charset=utf-8"),
                          "/ai-stack-versions.css": ("ai-stack-versions.css", "text/css; charset=utf-8")}
        if path in version_assets:
            filename, media = version_assets[path]
            self.reply(200, (INSTALL_ROOT / "share" / filename).read_bytes(), media)
            return
        if path == "/api/stack-versions":
            ports = {"dashboard": self.server.server_port, "ollama": 11434}
            info = ai_stack_versions.snapshot(self.server.versions, ports,
                       lambda: local_controls.inventory()["models"], benchmarks.stack_components)
            updater = getattr(self.server, "stack_updater", None)
            if updater and self.update_operator():
                info["update"] = updater.status()
                if updater.candidate() and info["components"][0]["status"] == "Update available":
                    info["components"][0]["update_available"] = True
            self.reply(200, info)
            return
        if path == "/dashboard.css":
            css = Path(__file__).resolve().parents[1] / "dashboard" / "style.css"
            self.reply(200, css.read_bytes(), "text/css; charset=utf-8")
            return
        if path == "/api/history":
            window = url.query.removeprefix("hours=")
            if window not in {"1", "6", "24", "168"}:
                self.reply(400, {"error": "Choose a supported history window"})
                return
            self.reply(200, {"samples": benchmarks.history.read(int(window)), "sensors": benchmarks.history.sensors()})
            return
        if path == "/api/hardware-inventory":
            self.reply(200, hardware_inventory.snapshot(benchmarks.host_status(), benchmarks.history.sensors()))
            return
        if path == "/api/chat-preferences":
            local = self.local_chat_client()
            try:
                preferences, instructions = local_controls.chat_preferences(folder) if local else ([], "")
                self.reply(200, {"local": local, "count": len(preferences), "has_instructions": bool(instructions)})
            except (OSError, ValueError) as error:
                self.reply(503, {"error": str(error)})
            return
        if path == "/api/cn-tripwire":
            self.reply(200, local_controls.tripwire_status(folder))
            return
        if path == "/api/egress-status":
            self.reply(200, local_controls.egress_status())
            return
        if path == "/api/chat-internet":
            local = self.local_chat_client()
            try:
                if local:
                    chat_internet.prefixes(folder)
                self.reply(200, {"available": local, "reason": None if local else "Web access is available directly on this host."})
            except (OSError, ValueError) as error:
                self.reply(200, {"available": False, "reason": str(error)})
            return
        if path in assets:
            filename, media_type = assets[path]
            body = Path(__file__).with_name(filename).read_bytes()
            if path in routes:
                body = body.replace(b"{{PAGE}}", routes[path].encode("ascii"))
            if path == "/status":
                try:
                    peer = local_controls.load_settings(folder / "cn-tripwire-peer.json").get("url", "")
                    target = urlsplit(peer)
                    if (target.scheme in {"http", "https"} and IPv4Address(target.hostname).is_private
                            and not target.username and not target.password and target.path == "/api/cn-tripwire"
                            and not target.query and not target.fragment):
                        body = body.replace(b'data-peer=""', f'data-peer="{escape(peer, quote=True)}"'.encode("ascii"))
                except (AttributeError, OSError, ValueError, TypeError):
                    pass
            self.reply(200, body, media_type)
            return
        if path.startswith("/reports/"):
            try:
                report = local_controls.report_path(folder, path.removeprefix("/reports/"))
                self.reply(200, report.read_bytes())
            except (OSError, ValueError) as error:
                self.reply(404, {"error": str(error)})
            return
        actions = {"/api/state": benchmarks.state,
                   "/api/status": benchmarks.host_status,
                   "/api/model-download": self.server.downloads.state,
                   "/api/results": lambda: local_controls.results(folder),
                   "/api/models": benchmarks.model_inventory}
        if path not in actions:
            self.reply(404, {"error": "Route not found"})
            return
        try:
            self.reply(200, actions[path]())
        except (OSError, ValueError, SubprocessError) as error:
            self.reply(503, {"error": str(error)})

    def do_POST(self):
        if not self.allowed():
            self.reply(403, {"error": "Use an allowed AI Controls address"})
            return
        if self.require_login():
            return
        if self.headers.get_content_type() != "application/json":
            self.reply(403, {"error": "Use the local benchmark page to submit JSON"})
            return
        if self.server.benchmarks.maintenance.is_set() and self.path != "/api/stack-update":
            self.reply(409, {"error": "Wait for the Ollama update to finish."})
            return
        if shared_chat.dispatch(self) or shared_model_control.dispatch(self):
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            cap = 2_850_000 if self.path == "/api/model-chat" else 8192
            if not 0 < length <= cap:
                raise ValueError("Invalid request size")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict):
                raise ValueError("Provide a JSON object")
            benchmarks = self.server.benchmarks
            if self.path == "/api/stack-update":
                updater = getattr(self.server, "stack_updater", None)
                origin = f"{getattr(self.server, 'scheme', 'http')}://{self.headers.get('Host', '')}"
                if not updater or not self.update_operator() or self.headers.get("Origin") != origin:
                    self.reply(403, {"error": "Sign in as an update operator on this host."})
                    return
                if data.get("id") != "ollama":
                    raise ValueError("Select an available Ollama release")
                self.reply(202, updater.start(data.get("version")))
                return
            if self.path == "/api/chat-internet":
                if not self.local_chat_client():
                    self.reply(403, {"error": "Web access is available directly on this host."})
                    return
                self.reply(200, chat_internet.lookup(data, benchmarks.options.reports))
                return
            if self.path == "/api/model-search":
                self.reply(200, model_catalog.search(data, benchmarks.gpu_weight_limit))
                return
            if self.path == "/api/model-card":
                self.reply(200, model_catalog.card(data))
                return
            if self.path == "/api/gpu-short":
                self.reply(200, benchmarks.short_test(data.get("model"), data.get("backend")))
                return
            if self.path == "/api/queue":
                self.reply(200, benchmarks.change_queue(data.get("id"), data.get("action")))
                return
            if self.path == "/api/save-report":
                self.reply(200, benchmarks.save_report_settings(data.get("report")))
                return
            if not isinstance(data.get("model"), str):
                raise ValueError("Select an installed model")
            if self.path == "/api/model-download":
                result = self.server.downloads.start(data, benchmarks.gpu_weight_limit)
            elif self.path == "/api/model-remove":
                with benchmarks.lock:
                    if benchmarks.current["status"] == "running" or self.server.downloads.busy():
                        raise ValueError("Wait for the active benchmark or download to finish")
                    result = model_catalog.remove(data["model"])
            elif self.path == "/api/run":
                result = benchmarks.start(data["model"], data.get("optimize", False), data.get("settings"),
                                          placement=data.get("placement", "now"), earliest=data.get("earliest", ""),
                                          cooldown=data.get("cooldown", 0), backend=data.get("backend"),
                                          suite=data.get("suite", "normiebench"), coding_settings=data.get("coding_settings"),
                                          engine_build=data.get("engine_build", "default"))
            elif self.path == "/api/save":
                result = benchmarks.save_settings(data["model"])
            elif self.path == "/api/save-manual":
                result = benchmarks.save_manual_settings(data["model"], data.get("settings"), data.get("backend"))
            elif self.path in {"/api/model-preset", "/api/model-load", "/api/model-unload", "/api/model-chat",
                               "/api/model-stop"}:
                result = local_controls.model_action(self.path.removeprefix("/api/model-"), data["model"], data,
                    benchmarks.options.reports / "windows-model-load.json", self.client_address[0],
                    use_global_preferences=self.local_chat_client())
            else:
                self.reply(404, {"error": "Route not found"})
                return
            self.reply(200, result)
        except (OSError, ValueError, SubprocessError) as error:
            self.reply(400, {"error": str(error)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--open-browser", action="store_true")
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--vulkan-engine", type=Path, help="Optional Vulkan engine for the same NVIDIA GPU")
    parser.add_argument("--alternate-engine", action="append", default=[], help="Additional reviewed build as LABEL=PATH")
    parser.add_argument("--evalplus-fixtures", type=Path, help="Directory containing the official EvalPlus datasets")
    parser.add_argument("--evalplus-image", help="Official EvalPlus Docker image pinned by digest")
    parser.add_argument("--evalplus-distro", help="WSL distribution running the Docker daemon on Windows")
    parser.add_argument("--bigcodebench-image", help="Official BigCodeBench grader pinned by digest")
    parser.add_argument("--livecodebench-source", type=Path, help="Reviewed LiveCodeBench grader checkout")
    parser.add_argument("--fixed-fixtures", type=Path, help="Reviewed fixed and timed workload fixtures")
    parser.add_argument("--models-dir", action="append", type=Path, default=[])
    parser.add_argument("--split-models", type=Path, help="Local registry of reviewed split GPU and CPU GGUF placements")
    parser.add_argument("--reports", type=Path, default=Path("benchmark-reports"))
    parser.add_argument("--threads", type=int, required=True)
    gpu = parser.add_mutually_exclusive_group()
    gpu.add_argument("--gpu", type=int, default=0)
    gpu.add_argument("--gpu-name", help="Unique substring of the detected GPU name")
    parser.add_argument("--backend", choices=("auto", "cuda", "vulkan"), default="auto")
    sensors = parser.add_mutually_exclusive_group()
    sensors.add_argument("--temperature-file", type=Path)
    sensors.add_argument("--lhm-sensor", help="Exact LibreHardwareMonitor GPU temperature sensor Identifier")
    parser.add_argument("--lhm-log-dir", type=Path, help="Libre Hardware Monitor directory containing its sensor CSV log")
    parser.add_argument("--stop-temp", type=int, default=83)
    parser.add_argument("--resume-temp", type=int, default=74)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--lan-address", type=IPv4Address, help="This host's private IPv4 address")
    parser.add_argument("--lan-subnet", type=IPv4Network, help="Allowed IPv4 client subnet in CIDR notation")
    parser.add_argument("--shared-chat", action="store_true", help="Preview the shared chat on this Windows host")
    parser.add_argument("--tls-cert", type=Path)
    parser.add_argument("--tls-key", type=Path)
    parser.add_argument("--lan-login", type=Path, help="AI Controls LAN password verifier")
    parser.add_argument("--workspace-wsl", help="WSL distribution hosting the shared workspace broker")
    parser.add_argument("--allow-stack-updates", action="store_true", help="Allow signed Ollama updates from the Versions page")
    options = parser.parse_args()
    if not 1 <= options.threads <= 128 or options.gpu < 0:
        parser.error("Use a valid thread count and GPU index")
    if not 0 < options.resume_temp < options.stop_temp:
        parser.error("Set positive temperatures with the resume point below the stop point")
    if bool(options.evalplus_fixtures) != bool(options.evalplus_image):
        parser.error("Configure both the EvalPlus fixtures directory and grading image")
    if options.lan_address or options.lan_subnet:
        if (not options.lan_address or not options.lan_subnet or options.lan_address not in options.lan_subnet
                or not any(options.lan_subnet.subnet_of(IPv4Network(private_range))
                           for private_range in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))):
            parser.error("Pass both the private LAN address and its allowed IPv4 subnet")
    options.engine = options.engine.resolve(strict=True)
    security = (options.tls_cert, options.tls_key, options.lan_login)
    if any(security) and not (all(security) and options.shared_chat):
        parser.error("Use --shared-chat, --tls-cert, --tls-key and --lan-login together")
    if options.shared_chat and options.lan_address and not all(security):
        parser.error("Shared chat on the LAN requires --tls-cert, --tls-key and --lan-login")
    if options.workspace_wsl and not options.shared_chat:
        parser.error("The WSL workspace broker requires --shared-chat")
    listen = "0.0.0.0" if options.lan_address else "127.0.0.1"
    with ThreadingHTTPServer((listen, options.port), Page) as server:
        server.benchmarks = Benchmarks(options)
        server.downloads = model_catalog.Downloads()
        server.versions = ai_stack_versions.VersionChecks()
        if options.lan_login:
            context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
            context.minimum_version = ssl.TLSVersion.TLSv1_2
            context.load_cert_chain(options.tls_cert, options.tls_key)
            server.socket = context.wrap_socket(server.socket, server_side=True, do_handshake_on_connect=False)
            server.scheme = "https"
            server.login = lan_auth.Login(options.lan_login)
        if options.shared_chat:
            if options.lan_login:
                server.benchmarks.reservation_file = options.reports / "shared-chat-benchmark-reservation.json"
                server.benchmarks.write_reservation(False)
            server.shared_chat = shared_chat.start(options.reports, server.server_port,
                                                  server.benchmarks.reservation_file, options.workspace_wsl)
        if options.allow_stack_updates:
            def runtime_idle():
                with server.benchmarks.lock:
                    if server.benchmarks.current.get("status") == "running" or server.benchmarks.pending:
                        return False
                runtime = getattr(server, "shared_chat", None)
                if runtime is not None:
                    with closing(runtime.db()) as database:
                        if database.execute("SELECT 1 FROM turns WHERE state IN ('queued','running','stopping') LIMIT 1").fetchone():
                            return False
                return not ai_stack_versions.bounded_json("http://127.0.0.1:11434/api/ps", timeout=3).get("models")

            server.stack_updater = OllamaUpdates(server.versions, runtime_idle, server.benchmarks.maintenance)
        scheduler = threading.Thread(target=server.benchmarks.schedule, daemon=True)
        scheduler.start()
        server.versions.start()
        threading.Thread(target=server.benchmarks.monitor_host, daemon=True).start()
        address = options.lan_address or listen
        scheme = getattr(server, "scheme", "http")
        print(f"AI Controls on {socket.gethostname()}: {scheme}://{address}:{server.server_port}/", flush=True)
        try:
            if options.open_browser:
                import webbrowser
                webbrowser.open(f"{scheme}://127.0.0.1:{server.server_port}/")
            server.serve_forever()
        except KeyboardInterrupt:
            server.benchmarks.shutdown.set()
            server.benchmarks.stopping.set()
            if server.benchmarks.thread:
                server.benchmarks.thread.join(timeout=20)


if __name__ == "__main__":
    main()
