"""Serve the local AI Controls pages on Windows and Linux."""

import argparse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from ipaddress import IPv4Address, IPv4Network
import json
from pathlib import Path
import socket
from subprocess import SubprocessError
import threading
from urllib.parse import urlsplit

import cuda_benchmark
import local_controls
from local_models import installed


@dataclass
class Benchmarks:
    options: argparse.Namespace
    lock: threading.Lock = field(default_factory=threading.Lock)
    stopping: threading.Event = field(default_factory=threading.Event)
    current: dict = field(default_factory=lambda: {"status": "idle"})
    result: dict | None = None
    thread: threading.Thread | None = None

    def __post_init__(self):
        devices = cuda_benchmark.devices(self.options.engine)
        backend = self.options.backend
        if backend == "auto":
            backend = "cuda" if any(name.upper().startswith("CUDA") for name in devices) else "vulkan"
        prefix = {"cuda": "CUDA", "vulkan": "Vulkan"}[backend]
        self.device = f"{prefix}{self.options.gpu}"
        if self.device not in devices:
            raise ValueError(f"{self.device} is unavailable in the supplied {prefix} engine")
        self.device_details = devices[self.device]
        self.backend = backend
        self.options.reports.mkdir(parents=True, exist_ok=True)

    @property
    def defaults_file(self):
        return self.options.reports / f"windows-{self.backend}-model-defaults.json"

    def temperature(self):
        if self.options.temperature_file:
            return local_controls.temperature_file(self.options.temperature_file)
        if self.options.lhm_sensor:
            return local_controls.libre_temperature(self.options.lhm_sensor)
        if self.backend == "cuda":
            return cuda_benchmark.gpu_status(self.options.gpu)["temperature"]
        raise ValueError("Configure a temperature sensor before running a Vulkan benchmark")

    def gpu(self):
        measured = dict(self.device_details)
        if self.backend == "cuda":
            measured.update(cuda_benchmark.gpu_status(self.options.gpu))
            return measured
        try:
            measured["temperature"] = self.temperature()
        except (OSError, ValueError, SubprocessError):
            measured["temperature"] = None
        return measured

    def defaults(self):
        if not self.defaults_file.exists():
            return {}
        return json.loads(self.defaults_file.read_text(encoding="utf-8"))

    def inventory(self):
        return installed(self.options.models_dir)

    def state(self):
        models = [{"id": name, "label": name if name.startswith("ollama:") else path.name}
                  for name, path in self.inventory().items()]
        gpu = self.gpu()
        with self.lock:
            return {"host": socket.gethostname(), "models": models, "device": self.device, "backend": self.backend,
                    "gpu": gpu, "threads": self.options.threads, "current": self.current.copy(), "result": self.result,
                    "defaults": self.defaults()}

    def start(self, model, optimize, settings=None):
        if type(optimize) is not bool:
            raise ValueError("Choose benchmark or optimization sweep")
        path = self.inventory().get(model)
        if not path:
            raise ValueError("Select an installed GGUF model")
        self.temperature()
        with self.lock:
            if self.current["status"] == "running":
                raise ValueError("A benchmark is already running")
            flags = self.defaults().get(model, []) if settings is None else local_controls.benchmark_flags(settings)
            self.current = {"status": "running", "model": model, "message": "Preparing the local engine"}
            self.result = None
            self.thread = threading.Thread(target=self.benchmark, args=(path, optimize, flags), daemon=True)
            self.thread.start()
        return {"started": True}

    def benchmark(self, path, optimize, flags):
        def progress(message):
            with self.lock:
                self.current["message"] = message

        options = self.options
        try:
            monitor = cuda_benchmark.ThermalMonitor(options.gpu, options.stop_temp, options.resume_temp,
                                                    self.stopping, self.temperature)
            report = cuda_benchmark.run(options.engine, path, self.device, options.gpu, options.threads,
                                        monitor, progress, optimize=optimize, saved_flags=flags, hardware=self.gpu())
            saved = cuda_benchmark.save(options.reports, report)
            with self.lock:
                self.current.update(status="complete", message="Report saved locally")
                self.result = {"report": saved.name, "scores": report["scores"],
                               "sweep": report["local_sweep"], "optimized": optimize}
        except (OSError, ValueError, RuntimeError, SubprocessError, KeyError, TypeError) as error:
            with self.lock:
                self.current.update(status="failed", message=str(error))

    def save_settings(self, model):
        with self.lock:
            if (model != self.current.get("model") or not self.result or not self.result["optimized"]):
                raise ValueError("Complete an optimization sweep for this model first")
            entries = self.defaults()
            entries[model] = self.result["sweep"]["flags"]
            cuda_benchmark.save(self.options.reports, entries, self.defaults_file.name)
        return {"saved": True}

    def save_manual_settings(self, model, settings):
        if model not in self.inventory():
            raise ValueError("Select an installed GGUF model")
        flags = local_controls.benchmark_flags(settings)
        with self.lock:
            entries = self.defaults()
            entries[model] = flags
            cuda_benchmark.save(self.options.reports, entries, self.defaults_file.name)
        return {"saved": True}


class Page(BaseHTTPRequestHandler):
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
        return host in hosts and (origin is None or origin == f"http://{host}")

    def do_GET(self):
        if not self.allowed():
            self.reply(403, {"error": "Use an allowed AI Controls address"})
            return
        path = urlsplit(self.path).path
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
        if path == "/dashboard.css":
            css = Path(__file__).resolve().parents[1] / "dashboard" / "style.css"
            self.reply(200, css.read_bytes(), "text/css; charset=utf-8")
            return
        if path in assets:
            filename, media_type = assets[path]
            body = Path(__file__).with_name(filename).read_bytes()
            if path in routes:
                body = body.replace(b"{{PAGE}}", routes[path].encode("ascii"))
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
                   "/api/status": lambda: local_controls.status(folder, benchmarks.gpu()),
                   "/api/results": lambda: local_controls.results(folder),
                   "/api/models": lambda: {**local_controls.inventory(),
                       "settings": local_controls.load_settings(folder / "windows-model-load.json")}}
        if path not in actions:
            self.reply(404, {"error": "Route not found"})
            return
        try:
            self.reply(200, actions[path]())
        except (OSError, ValueError, SubprocessError) as error:
            self.reply(503, {"error": str(error)})

    def do_POST(self):
        if not self.allowed() or self.headers.get_content_type() != "application/json":
            self.reply(403, {"error": "Use the local benchmark page to submit JSON"})
            return
        try:
            length = int(self.headers.get("Content-Length", 0))
            if not 0 < length <= 8192:
                raise ValueError("Invalid request size")
            data = json.loads(self.rfile.read(length))
            if not isinstance(data, dict) or not isinstance(data.get("model"), str):
                raise ValueError("Select an installed model")
            benchmarks = self.server.benchmarks
            if self.path == "/api/run":
                result = benchmarks.start(data["model"], data.get("optimize", False), data.get("settings"))
            elif self.path == "/api/save":
                result = benchmarks.save_settings(data["model"])
            elif self.path == "/api/save-manual":
                result = benchmarks.save_manual_settings(data["model"], data.get("settings"))
            elif self.path in {"/api/model-preset", "/api/model-load", "/api/model-unload", "/api/model-chat"}:
                result = local_controls.model_action(self.path.removeprefix("/api/model-"), data["model"], data,
                    benchmarks.options.reports / "windows-model-load.json")
            else:
                self.reply(404, {"error": "Route not found"})
                return
            self.reply(200, result)
        except (OSError, ValueError, SubprocessError) as error:
            self.reply(400, {"error": str(error)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--models-dir", action="append", type=Path, default=[])
    parser.add_argument("--reports", type=Path, default=Path("benchmark-reports"))
    parser.add_argument("--threads", type=int, required=True)
    parser.add_argument("--gpu", type=int, default=0)
    parser.add_argument("--backend", choices=("auto", "cuda", "vulkan"), default="auto")
    sensors = parser.add_mutually_exclusive_group()
    sensors.add_argument("--temperature-file", type=Path)
    sensors.add_argument("--lhm-sensor", help="Exact LibreHardwareMonitor GPU temperature sensor Identifier")
    parser.add_argument("--stop-temp", type=int, default=83)
    parser.add_argument("--resume-temp", type=int, default=74)
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--lan-address", type=IPv4Address, help="This host's private IPv4 address")
    parser.add_argument("--lan-subnet", type=IPv4Network, help="Allowed IPv4 client subnet in CIDR notation")
    options = parser.parse_args()
    if not 1 <= options.threads <= 128 or options.gpu < 0:
        parser.error("Use a valid thread count and GPU index")
    if not 0 < options.resume_temp < options.stop_temp:
        parser.error("Set positive temperatures with the resume point below the stop point")
    if options.lan_address or options.lan_subnet:
        if (not options.lan_address or not options.lan_subnet or options.lan_address not in options.lan_subnet
                or not any(options.lan_subnet.subnet_of(IPv4Network(private_range))
                           for private_range in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16"))):
            parser.error("Pass both the private LAN address and its allowed IPv4 subnet")
    options.engine = options.engine.resolve(strict=True)
    listen = "0.0.0.0" if options.lan_address else "127.0.0.1"
    with ThreadingHTTPServer((listen, options.port), Page) as server:
        server.benchmarks = Benchmarks(options)
        address = options.lan_address or listen
        print(f"AI Controls on {socket.gethostname()}: http://{address}:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.benchmarks.stopping.set()
            if server.benchmarks.thread:
                server.benchmarks.thread.join(timeout=20)


if __name__ == "__main__":
    main()
