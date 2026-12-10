"""Generate standardized answers locally and grade them in an offline container."""

import gzip
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
import hashlib
from itertools import cycle
import json
import os
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tempfile
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, Request, build_opener
from uuid import uuid4

from cuda_benchmark import NO_WINDOW, engine_env
import local_workloads

SUITES = {
    "humaneval": ("HumanEval+", "v0.1.10", "HumanEvalPlus-v0.1.10.jsonl", 164,
                  "272720b90ac375502c8ed23cd791c2a93dfb22a911641a494da74a426c09f101"),
    "mbpp": ("MBPP+", "v0.2.0", "MbppPlus-v0.2.0.jsonl", 378,
             "af43697e8791c4c149bdfd6b489d8b5412507551ac20e28a439f650b8225db63"),
    "bigcodebench": ("BigCodeBench Instruct", "v0.1.4", "bigcodebench-v0.1.4.jsonl", 1140,
                     "ceaf3652bfdc2f445ce5c5dd2585a7b024f68c9aaaa70a2b9a91fcde5edad2e3"),
    "livecodebench": ("LiveCodeBench", "release_v6", "lcb-release-v6", 1055, None),
    **{key: (name, version, None, count, None) for key, (name, version, count) in local_workloads.PROFILES.items()},
}
LIVE_COMMIT = "28fef95ea8c9f7a547c8329f2cd3d32b92c1fa24"
BIGCODE_BOSTON_TASK = "BigCodeBench/101"
BIGCODE_BOSTON_SHA256 = "1df1f5ccfcd1cb9e8f9eaa2c871bb3355eafdde755267bcd593f817b21b92a7b"
LIVE_FILES = {
    "test.jsonl": "2bd02b38beb48e8c46b5b9987095d999ff38cd8efc255ea5d58974317c48f63f",
    "test2.jsonl": "095df7c5daf15f882c51a9deb84085cff1e073495a5dbcf95015a564d485f3a3",
    "test3.jsonl": "28ed26cc83363ce3f1fe2d5fad9f8393077beb1907b167a31bd3b32f80801b79",
    "test4.jsonl": "d711138ddaebfcf5f8ec6a4283ee677298c0f5c5d374a235af92aaf0584510da",
    "test5.jsonl": "7f77571c2a6df0c2a72a3277650309f67e01e0008e18117e624633df53f81214",
    "test6.jsonl": "bb4c364f71921c4495a6ad15abe1a927350b720009f4933e2e71f8af0f6fd1f5",
}
OPTIONS = {"context": (512, 65536, 8192), "max_tokens": (1, 8192, 1024),
           "seed": (0, 2147483647, 42), "limit": (0, 1140, 0), "duration": (1, 86400, 10)}
HTTP = build_opener(ProxyHandler({}))


def suite_catalog(requirements=None):
    reasons = requirements if requirements is not None else dict.fromkeys(
        SUITES, "Configure the offline grader and benchmark fixtures in the Windows setup."
    )
    return {key: {"name": name, "version": version, "tasks": count, "unavailable": reasons.get(key)}
            for key, (name, version, _, count, _) in SUITES.items()}


def settings(values):
    if not isinstance(values, dict) or values.keys() - (OPTIONS.keys() | {"temperature", "request_count"}):
        raise ValueError("Choose supported coding suite settings")
    result = {}
    for name, (low, high, default) in OPTIONS.items():
        value = values.get(name, default)
        if type(value) is not int or not low <= value <= high:
            raise ValueError(f"{name} must be between {low} and {high}")
        result[name] = value
    if "request_count" in values:
        count = values["request_count"]
        if type(count) is not int or count < 1:
            raise ValueError("Number of requests must be a positive whole number")
        result["request_count"] = count
    value = values.get("temperature", 0)
    if type(value) not in (int, float) or not 0 <= value <= 2:
        raise ValueError("Temperature must be between 0 and 2")
    return {**result, "temperature": value}


def api(port, path, payload=None):
    request = Request(f"http://127.0.0.1:{port}{path}",
                      json.dumps(payload).encode() if payload is not None else None,
                      {"Content-Type": "application/json"})
    with HTTP.open(request, timeout=180 if payload else 2) as response:
        return json.load(response)


def available_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def terminate(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


class EvalPlus:
    def __init__(self, fixtures, image, distro, bigcode_image=None, live_source=None, fixed_fixtures=None):
        if not re.fullmatch(r"(?:docker\.io/)?ganler/evalplus@sha256:[a-f0-9]{64}", image):
            raise ValueError("Use the official EvalPlus container pinned to its published digest")
        if os.name == "nt" and not distro:
            raise ValueError("Select the WSL distribution where Docker is installed")
        self.fixtures = fixtures.resolve(strict=True)
        self.image = image
        self.bigcode_image = bigcode_image
        self.live_source = live_source.resolve(strict=True) if live_source else None
        self.live_data = self.fixtures / SUITES["livecodebench"][2]
        self.fixed_fixtures = fixed_fixtures.resolve(strict=True) if fixed_fixtures else None
        self.docker = ["wsl.exe", "--distribution", distro, "--exec", "docker"] if os.name == "nt" else ["docker"]
        self.distro = distro
        if bigcode_image and not re.fullmatch(
            r"(?:docker\.io/)?bigcodebench/bigcodebench-evaluate@sha256:[a-f0-9]{64}", bigcode_image,
        ):
            raise ValueError("Use the official BigCodeBench grader pinned to its published digest")
        for image_ref in (image, bigcode_image):
            if image_ref:
                subprocess.run([*self.docker, "image", "inspect", image_ref, "--format", "{{.Id}}"], check=True,
                               capture_output=True, timeout=15, creationflags=NO_WINDOW)

    def available(self):
        return {key: {name: value for name, value in suite.items() if name != "unavailable"}
                for key, suite in self.catalog().items() if not suite["unavailable"]}

    def catalog(self):
        reasons = {}
        for key, (_, _, filename, _, _) in SUITES.items():
            if key == "livecodebench":
                if not self.live_source:
                    reasons[key] = "Configure the pinned LiveCodeBench grader checkout."
                elif not all((self.live_data / item).is_file() for item in LIVE_FILES):
                    reasons[key] = "Install all six pinned LiveCodeBench dataset files."
            elif key in local_workloads.PROFILES:
                if not self.fixed_fixtures or not all((self.fixed_fixtures / item).is_file()
                                                      for item in local_workloads.FILES):
                    reasons[key] = "Install and configure the fixed workload fixtures."
            elif not (self.fixtures / (filename + ".gz")).is_file():
                reasons[key] = f"Install {filename}.gz in the benchmark fixtures folder."
            elif key == "bigcodebench" and not self.bigcode_image:
                reasons[key] = "Configure the pinned BigCodeBench grader image."
        return suite_catalog(reasons)

    def live_tasks(self, limit):
        command = ["git", "-C", str(self.live_source), "--no-optional-locks"]
        revision = subprocess.check_output([*command, "rev-parse", "HEAD"], text=True,
                                           timeout=10, creationflags=NO_WINDOW).strip()
        changes = subprocess.check_output([*command, "status", "--porcelain", "--untracked-files=all", "--", "lcb_runner"],
                                          text=True, timeout=10, creationflags=NO_WINDOW)
        if revision != LIVE_COMMIT or changes.strip():
            raise ValueError("Use the reviewed, clean LiveCodeBench grader checkout")
        tasks = []
        for filename, expected in LIVE_FILES.items():
            path = self.live_data / filename
            with path.open("rb") as source:
                if hashlib.file_digest(source, "sha256").hexdigest() != expected:
                    raise ValueError(f"LiveCodeBench fixture digest mismatch: {filename}")
            if len(tasks) >= limit:
                continue
            with path.open(encoding="utf-8") as source:
                for line in source:
                    row = json.loads(line)
                    tasks.append({"task_id": row["question_id"], "question": row["question_content"],
                                  "starter_code": row.get("starter_code", ""), "entry_point": ""})
                    if len(tasks) >= limit:
                        break
        if len(tasks) != limit or len({task["task_id"] for task in tasks}) != limit:
            raise ValueError("The LiveCodeBench fixture is incomplete or contains duplicate task IDs")
        return tasks

    def dataset(self, suite, output):
        _, _, filename, count, digest = SUITES[suite]
        source = self.fixtures / (filename + ".gz")
        if suite != "bigcodebench" and hashlib.sha256(source.read_bytes()).hexdigest() != digest:
            raise ValueError("The installed coding benchmark fixture does not match the pinned release")
        with gzip.open(source, "rb") as compressed, output.open("wb") as target:
            shutil.copyfileobj(compressed, target)
        if suite == "bigcodebench" and hashlib.sha256(output.read_bytes()).hexdigest() != digest:
            raise ValueError("The installed BigCodeBench fixture does not match the pinned release")
        rows = [json.loads(line) for line in output.read_text(encoding="utf-8").splitlines()]
        if len(rows) != count or len({row["task_id"] for row in rows}) != count:
            raise ValueError("The coding benchmark fixture does not contain the expected tasks")
        return rows

    def mount_path(self, directory):
        if os.name != "nt":
            return str(directory)
        return subprocess.check_output(["wsl.exe", "--distribution", self.distro, "--exec", "wslpath",
                                        "-a", directory.as_posix()], text=True, timeout=10, creationflags=NO_WINDOW).strip()

    def grade(self, trial, suite, version, subset, stop, *, boston_fixture=None):
        identifier = "ai-controls-evalplus-" + uuid4().hex[:16]
        identity = "65534:65534" if os.name == "nt" else f"{os.getuid()}:{os.getgid()}"
        command = [*self.docker, "run", "--rm", "--name", identifier, "--pull=never",
                   "--network=none", "--read-only", "--cap-drop=ALL", "--security-opt=no-new-privileges",
                   "--user", identity,
                   "--pids-limit=128", "--memory=8g", "--cpus=4", "--tmpfs=/tmp:rw,nodev,nosuid,size=1g",
                   "--env=HOME=/tmp", "--env=XDG_CACHE_HOME=/work/cache", "--env=EVALPLUS_MAX_MEMORY_BYTES=8589934592",
                   "--volume", f"{self.mount_path(trial)}:/work", "--workdir=/work"]
        if suite == "livecodebench":
            command += ["--volume", f"{self.mount_path(self.live_source / 'lcb_runner')}:/official/lcb_runner:ro",
                        "--volume", f"{self.mount_path(self.live_data)}:/dataset:ro", "--env=PYTHONPATH=/official"]
        if boston_fixture is not None:
            command += ["--mount", f"type=bind,source={self.mount_path(boston_fixture)},target=/boston-data,readonly"]
        command += ["--entrypoint=python3", self.bigcode_image if suite == "bigcodebench" else self.image,
                    "grade.py", suite, version, str(subset).lower()]
        with (trial / "evaluation.log").open("wb") as log:
            process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT, creationflags=NO_WINDOW)
            deadline = time.monotonic() + 3600
            try:
                while process.poll() is None:
                    if stop.wait(1) or time.monotonic() > deadline:
                        raise RuntimeError("Standardized grading stopped or exceeded its time limit")
            finally:
                if process.poll() is None:
                    subprocess.run([*self.docker, "stop", "--time", "3", identifier], capture_output=True,
                                   timeout=12, creationflags=NO_WINDOW)
                    terminate(process)
        if process.returncode:
            detail = (trial / "evaluation.log").read_text(encoding="utf-8", errors="replace")[-2200:]
            raise RuntimeError(f"Offline grader failed: {detail.strip()}")
        return json.loads((trial / "graded.json").read_text(encoding="utf-8"))

    def run(self, reports, suite, model, engine, device, flags, threads, config, monitor, progress):
        name, version, filename, total, _ = SUITES[suite]
        limit = min(config["limit"], total) if config["limit"] else total
        server = engine.with_name("llama-server" + engine.suffix)
        if not server.is_file():
            raise ValueError("A matching llama-server is required for this coding suite")
        with tempfile.TemporaryDirectory(prefix="coding-suite-", dir=reports) as temporary:
            trial = Path(temporary).resolve()
            boston_fixture = None
            fixtures = trial / "cache" / "evalplus"
            fixtures.mkdir(parents=True)
            if suite in local_workloads.PROFILES:
                tasks = local_workloads.tasks(self.fixed_fixtures, suite)[:limit]
                (trial / "workload.json").write_text(json.dumps(tasks), encoding="utf-8")
            elif suite == "livecodebench":
                tasks = self.live_tasks(limit)
            else:
                dataset_file = trial / "dataset.jsonl" if suite == "bigcodebench" else fixtures / filename
                tasks = self.dataset(suite, dataset_file)[:limit]
                if suite == "bigcodebench" and any(task["task_id"] == BIGCODE_BOSTON_TASK for task in tasks):
                    boston_fixture = self.fixtures / "bigcodebench-boston.txt"
                    if (not boston_fixture.is_file()
                            or hashlib.sha256(boston_fixture.read_bytes()).hexdigest() != BIGCODE_BOSTON_SHA256):
                        raise ValueError("Install the checksum-verified CMU Boston data fixture for BigCodeBench/101")
            shutil.copyfile(Path(__file__).with_name("standardized_grade.py"), trial / "grade.py")
            with (trial / "responses.jsonl").open("w", encoding="utf-8") as stream:
                self.generate(tasks, stream, server, model, device, flags, threads, config, monitor, progress,
                              duration=config["duration"] if suite == "timed" else None)
            progress("Grading generated answers in the offline container")
            result = self.grade(trial, suite, version, limit != total, monitor.stop, boston_fixture=boston_fixture)
        scored = result["scored"]
        return {"runner": "AI Controls standardized coding benchmark", "suite": name, "dataset_version": version,
                "model": model.name, "backend": device.rstrip("0123456789").lower(), "status": "complete",
                "scored": scored, "passed": result["passed"], "pass_at_1": 100 * result["passed"] / scored if scored else None,
                "subset": limit != total or (suite == "timed" and result.get("coverage", 0) < total),
                "settings": config, "publication": "local-only",
                **({"offline_fixtures": {BIGCODE_BOSTON_TASK: BIGCODE_BOSTON_SHA256}} if boston_fixture else {}),
                **{key: result[key] for key in ("coverage", "quality", "speed", "completed_requests") if key in result}}

    @staticmethod
    def generate(tasks, stream, server, model, device, flags, threads, config, monitor, progress, duration=None):
        port = available_port()
        options = {"-t": str(threads), "-ngl": "99", "-b": "512", "-ub": "512",
                   "-fa": "off", "-ctk": "f16", "-ctv": "f16"}
        options.update(dict(flag.split("=", 1) for flag in flags))
        command = [str(server), "--offline", "-m", str(model), "--host", "127.0.0.1", "--port", str(port),
                   "--device", device, "-c", str(config["context"]), "-np", "1",
                   *[part for option in options.items() for part in option]]
        process = None
        deadline = None
        start = None

        def cool():
            nonlocal process, start, deadline
            paused = time.monotonic()
            if process is not None:
                terminate(process)
                process = None
            monitor.cool(progress)
            if deadline is not None:
                cooling_seconds = time.monotonic() - paused
                start += cooling_seconds
                deadline += cooling_seconds

        try:
            with ThreadPoolExecutor(max_workers=1) as worker:
                for index, task in enumerate(cycle(tasks) if duration else tasks, 1):
                    if duration and config.get("request_count") is not None and index > config["request_count"]:
                        return
                    if deadline and time.monotonic() >= deadline:
                        return
                    if "question" in task:
                        starter = task["starter_code"]
                        prompt = task["question"] + (f"\n\nUse this starter code:\n```python\n{starter}\n```"
                                                     if starter else "\n\nRead from standard input and write to standard output.")
                        prompt += "\nReturn the answer in a Python code block."
                    elif "kind" in task:
                        prompt = task["prompt"]
                    else:
                        prompt = "Complete this Python function. Return Python code only.\n\n" + (
                            task.get("instruct_prompt") or task["prompt"])
                    payload = {"model": model.name, "stream": False, "messages": [{"role": "user", "content": prompt}],
                               "temperature": config["temperature"], "seed": config["seed"],
                               "max_tokens": min(task.get("max_tokens", config["max_tokens"]), config["max_tokens"])}
                    while True:
                        if monitor.temperature() >= monitor.ceiling:
                            cool()
                        if process is None:
                            process = subprocess.Popen(command, env=engine_env([str(server.parent)]), stdin=subprocess.DEVNULL,
                                                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=NO_WINDOW)
                            if not EvalPlus.wait_ready(process, port, monitor):
                                cool()
                                continue
                        if duration and deadline is None:
                            start = time.monotonic()
                            deadline = start + duration
                        progress(f"Timed workload · {int(time.monotonic() - start)} of {duration}s · request {index}"
                                 if duration else f"Generating answer {index} of {len(tasks)}")
                        work = worker.submit(api, port, "/v1/chat/completions", payload)
                        response = None
                        try:
                            while not work.done():
                                try:
                                    response = work.result(timeout=2)
                                    break
                                except FutureTimeout:
                                    if work.done():
                                        break
                                    if deadline and time.monotonic() >= deadline:
                                        terminate(process)
                                        return
                                    if monitor.temperature() >= monitor.ceiling:
                                        cool()
                                        break
                            if process:
                                response = work.result()
                        except (OSError, RuntimeError, ValueError):
                            if process:
                                terminate(process)
                            raise
                        if response is not None:
                            break
                    answer = response["choices"][0]["message"]["content"] or ""
                    stream.write(json.dumps({"task_id": task["task_id"], "entry_point": task["entry_point"],
                                             "solution": answer, "timings": response.get("timings", {})}) + "\n")
        finally:
            if process:
                terminate(process)

    @staticmethod
    def wait_ready(process, port, monitor):
        for _ in range(120):
            if monitor.temperature() >= monitor.ceiling:
                return False
            if process.poll() is not None:
                raise RuntimeError("The selected llama-server failed to load the model")
            try:
                if api(port, "/health").get("status") == "ok":
                    return True
            except URLError:
                pass
            time.sleep(1)
        raise RuntimeError("The local coding benchmark model did not become ready")
