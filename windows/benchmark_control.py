"""Start the local AI Controls benchmark page on Windows."""

import argparse
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import socket
from subprocess import SubprocessError
import threading

import cuda_benchmark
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
        self.device = f"CUDA{self.options.gpu}"
        devices = cuda_benchmark.visible_cuda(self.options.engine)
        if self.device not in devices:
            raise ValueError(f"{self.device} is unavailable in the supplied CUDA engine")
        self.options.reports.mkdir(parents=True, exist_ok=True)

    @property
    def defaults_file(self):
        return self.options.reports / "windows-cuda-model-defaults.json"

    def defaults(self):
        if not self.defaults_file.exists():
            return {}
        return json.loads(self.defaults_file.read_text(encoding="utf-8"))

    def inventory(self):
        return installed(self.options.models_dir)

    def state(self):
        models = [{"id": name, "label": name if name.startswith("ollama:") else path.name}
                  for name, path in self.inventory().items()]
        gpu = cuda_benchmark.gpu_status(self.options.gpu)
        with self.lock:
            return {"host": socket.gethostname(), "models": models, "device": self.device,
                    "gpu": gpu, "current": self.current.copy(), "result": self.result,
                    "defaults": self.defaults()}

    def start(self, model, optimize):
        if type(optimize) is not bool:
            raise ValueError("Choose benchmark or optimization sweep")
        path = self.inventory().get(model)
        if not path:
            raise ValueError("Select an installed GGUF model")
        with self.lock:
            if self.current["status"] == "running":
                raise ValueError("A benchmark is already running")
            flags = self.defaults().get(model, [])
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
                                                    self.stopping)
            report = cuda_benchmark.run(options.engine, path, self.device, options.gpu, options.threads,
                                        monitor, progress, optimize=optimize, saved_flags=flags)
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


class Page(BaseHTTPRequestHandler):
    def reply(self, status, payload, media_type="application/json; charset=utf-8"):
        body = json.dumps(payload).encode() if isinstance(payload, dict) else payload
        self.send_response(status)
        self.send_header("Content-Type", media_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.end_headers()
        self.wfile.write(body)

    def allowed(self):
        host = self.headers.get("Host", "")
        port = self.server.server_port
        origin = self.headers.get("Origin")
        return host in {f"127.0.0.1:{port}", f"localhost:{port}"} and (
            origin is None or origin == f"http://{host}")

    def do_GET(self):
        if not self.allowed():
            self.reply(403, {"error": "Use the local benchmark address"})
            return
        assets = {"/": ("benchmark_control.html", "text/html; charset=utf-8"),
                  "/benchmark-control.js": ("benchmark_control.js", "text/javascript; charset=utf-8")}
        if self.path in assets:
            filename, media_type = assets[self.path]
            self.reply(200, Path(__file__).with_name(filename).read_bytes(), media_type)
        elif self.path == "/api/state":
            try:
                self.reply(200, self.server.benchmarks.state())
            except (OSError, ValueError, SubprocessError) as error:
                self.reply(503, {"error": str(error)})
        else:
            self.reply(404, {"error": "Route not found"})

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
                result = benchmarks.start(data["model"], data.get("optimize", False))
            elif self.path == "/api/save":
                result = benchmarks.save_settings(data["model"])
            else:
                self.reply(404, {"error": "Route not found"})
                return
            self.reply(200, result)
        except (OSError, ValueError) as error:
            self.reply(400, {"error": str(error)})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", required=True, type=Path)
    parser.add_argument("--models-dir", action="append", type=Path, default=[])
    parser.add_argument("--reports", type=Path, default=Path("benchmark-reports"))
    parser.add_argument("--threads", type=int, required=True)
    parser.add_argument("--gpu", type=int, default=0)
    parser.add_argument("--stop-temp", type=int, default=83)
    parser.add_argument("--resume-temp", type=int, default=74)
    parser.add_argument("--port", type=int, default=8765)
    options = parser.parse_args()
    if not 1 <= options.threads <= 128 or options.gpu < 0:
        parser.error("Use a valid thread count and GPU index")
    options.engine = options.engine.resolve(strict=True)
    with ThreadingHTTPServer(("127.0.0.1", options.port), Page) as server:
        server.benchmarks = Benchmarks(options)
        print(f"AI Controls on {socket.gethostname()}: http://127.0.0.1:{server.server_port}/", flush=True)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            server.benchmarks.stopping.set()
            if server.benchmarks.thread:
                server.benchmarks.thread.join(timeout=20)


if __name__ == "__main__":
    main()
