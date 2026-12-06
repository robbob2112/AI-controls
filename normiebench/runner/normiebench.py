"""Local NormieBench runner. Engine and GGUF assets must already be present."""
import argparse
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
from statistics import median
import subprocess
import sys
import tempfile
import threading
import time
from datetime import datetime, timezone
from uuid import uuid4

from local_models import installed
from result_document import ROW_DEFAULTS, choose_mode, crash, document, encode, print_result

PROFILE = json.loads((Path(__file__).parent / "profiles" / "universal-v7.json").read_text(encoding="utf-8"))
TUNING = {
    "-b": "batch", "-ub": "micro-batch", "-ctk": "key-cache-type",
    "-ctv": "value-cache-type", "-fa": "flash-attention", "-t": "threads",
    "-ngl": "gpu-layers", "-lm": "model-load-mode",
}
DEVICE = re.compile(r"(?:CUDA|Vulkan|ROCm|HIP|SYCL|Metal)[0-9]+", re.I)
DEVICE_MEMORY = re.compile(
    rf"^\s*({DEVICE.pattern}):\s+(.+?)\s+\((\d+) MiB, \d+ MiB free\)\s*$",
    re.IGNORECASE | re.MULTILINE,
)
SYCL_TUNING = {"GGML_SYCL_ENABLE_GRAPH", "GGML_SYCL_ENABLE_XMX"}


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def shapes():
    return [(item["prompt_tokens"], item["generated_tokens"])
            for item in PROFILE["diagnostics"] + PROFILE["workloads"]]


def measured_args():
    args = []
    for prompt, generated in shapes():
        if not generated:
            args.extend(("-p", str(prompt)))
        elif not prompt:
            args.extend(("-n", str(generated)))
        else:
            args.extend(("-pg", f"{prompt},{generated}"))
    return [*args, "-r", str(PROFILE["repetitions"])]


def samples_for(rows, expected, repetitions):
    samples = {}
    for row in rows:
        shape = row["n_prompt"], row["n_gen"]
        values = row["samples_ns"]
        if shape in samples or len(values) != repetitions:
            raise ValueError("Engine returned duplicate workloads or an unexpected sample count")
        if any(type(n) not in (int, float) or not math.isfinite(n) or n <= 0 for n in values):
            raise ValueError("Engine returned an invalid duration")
        samples[shape] = values
    if set(samples) != set(expected):
        raise ValueError("Engine did not return the approved workload")
    return samples


def scores(rows, accelerated):
    samples = samples_for(rows, shapes(), PROFILE["repetitions"])
    score_profile = PROFILE["score"]
    def variation(values):
        mid = median(values)
        return 100 * 1.4826 * median(abs(value - mid) for value in values) / mid

    scenarios = []
    baskets = []
    for row in PROFILE["workloads"]:
        prompt, generated = row["prompt_tokens"], row["generated_tokens"]
        values = samples[prompt, generated]
        baskets.append(values)
        seconds = median(values) / 1e9
        reference = (prompt / score_profile["reference_prompt_tokens_per_second"]
                     + generated / score_profile["reference_generation_tokens_per_second"])
        scenarios.append((row["name"], prompt, generated, seconds, reference))
    basket = sum(item[3] for item in scenarios)
    reference_basket = sum(item[4] for item in scenarios)
    totals = [sum(repetition) for repetition in zip(*baskets, strict=True)]
    cv = variation(totals)
    spread = 100 * (max(totals) - min(totals)) / median(totals)
    track = "accelerated" if accelerated else "cpu"
    return {
        "score": round(1000 * reference_basket / basket, 2),
        "basket_seconds": round(basket, 2),
        "reference_basket_seconds": round(reference_basket, 2),
        "prompt_tokens_per_second": round(2048e9 / median(samples[2048, 0]), 2),
        "generation_tokens_per_second": round(128e9 / median(samples[0, 128]), 2),
        "scenarios": [{"name": name, "prompt_tokens": prompt, "generated_tokens": generated,
                       "measured_seconds": round(seconds, 2), "reference_seconds": round(reference, 2),
                       "score": round(1000 * reference / seconds, 2)}
                      for name, prompt, generated, seconds, reference in scenarios],
        "basket_cv_percent": round(cv, 2),
        "basket_range_percent": round(spread, 2),
        "max_row_cv_percent": round(max(variation(n) for n in samples.values()), 2),
        "stable": cv <= score_profile["publishable_max_basket_cv_percent"][track]
        and spread <= score_profile["publishable_max_basket_range_percent"][track],
    }


def engine_env(library_dirs=(), tuning=None):
    system = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR")
    env = {key: os.environ[key] for key in system if key in os.environ}
    if library_dirs:
        key = "PATH" if os.name == "nt" else "LD_LIBRARY_PATH"
        env[key] = os.pathsep.join([*library_dirs, *([env[key]] if key in env else [])])
    return env | (tuning or {})


def execute(command, timeout, library_dirs, tuning=None):
    completed = subprocess.run(command, stdin=subprocess.DEVNULL, capture_output=True,
                               encoding="utf-8", errors="replace", timeout=timeout,
                               env=engine_env(library_dirs, tuning))
    if completed.returncode:
        error = RuntimeError(f"Benchmark engine exited with status {completed.returncode}")
        error.local_stderr = completed.stderr[-12000:]
        raise error
    return completed


def drm_samples(pid):
    """Read per-process device evidence where the Linux DRM driver exposes it."""
    samples = {}
    directory = Path("/proc") / str(pid) / "fdinfo"
    try:
        entries = list(directory.iterdir())
    except OSError:
        return samples
    for entry in entries:
        try:
            content = entry.read_text()
        except OSError:
            continue
        pci = re.search(r"^drm-pdev:\s+(\S+)", content, re.M)
        if not pci:
            continue
        device = samples.setdefault(pci[1], {"resident_vram_kib": 0, "engine_counters": {}})
        resident = re.findall(r"^drm-resident-vram\d*:\s+(\d+) KiB$", content, re.M)
        device["resident_vram_kib"] += sum(int(value) for value in resident)
        client = re.search(r"^drm-client-id:\s+(\S+)", content, re.M)
        for name, value in re.findall(r"^(drm-(?:engine|cycles)-[^:]+):\s+(\d+)", content, re.M):
            key = f"{client[1] if client else entry.name}/{name}"
            device["engine_counters"][key] = int(value)
    return samples


def measured(command, library_dirs, observe, tuning):
    if not observe or not sys.platform.startswith("linux"):
        return execute(command, 21600, library_dirs, tuning).stdout, {}
    stop = threading.Event()
    evidence = {}
    with subprocess.Popen(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                          stderr=subprocess.PIPE, encoding="utf-8", errors="replace",
                          env=engine_env(library_dirs, tuning)) as process:
        def observe_devices():
            while not stop.is_set():
                for pci, sample in drm_samples(process.pid).items():
                    record = evidence.setdefault(pci, {"peak_resident_vram_kib": 0, "engine_counters": {}})
                    record["peak_resident_vram_kib"] = max(
                        record["peak_resident_vram_kib"], sample["resident_vram_kib"])
                    for key, value in sample["engine_counters"].items():
                        record["engine_counters"][key] = max(value, record["engine_counters"].get(key, 0))
                stop.wait(0.2)

        monitor = threading.Thread(target=observe_devices, daemon=True)
        monitor.start()
        try:
            stdout, stderr = process.communicate(timeout=21600)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise
        finally:
            stop.set()
            monitor.join()
        if process.returncode:
            error = RuntimeError(f"Benchmark engine exited with status {process.returncode}")
            error.local_stderr = stderr[-12000:]
            raise error
    return stdout, evidence


def model_identity(model):
    parts = [model]
    match = re.fullmatch(r"(.+)-(\d{5})-of-(\d{5})\.gguf", model.name, re.I)
    if match:
        stem, index, total = match.groups()
        if int(index) != 1 or not 2 <= int(total) <= 128:
            raise ValueError("Select the first shard of a split GGUF")
        parts = [model.with_name(f"{stem}-{n:05d}-of-{total}.gguf")
                 for n in range(1, int(total) + 1)]
    result = []
    for part in parts:
        with part.open("rb") as stream:
            if stream.read(4) != b"GGUF":
                raise ValueError("The selected file is not a GGUF model")
            stream.seek(0)
            sha = hashlib.file_digest(stream, "sha256").hexdigest()
            size = os.fstat(stream.fileno()).st_size
        result.append({"filename": part.name, "bytes": size, "sha256": sha})
    return result


def tuning_values(settings, accelerated):
    values = {
        "-ngl": "99" if accelerated else "0", "-t": str(settings.threads),
        "-b": str(PROFILE["engine"]["batch"]), "-ub": str(PROFILE["engine"]["micro_batch"]),
        "-ctk": "f16", "-ctv": "f16", "-fa": "off", "-lm": "mmap",
    }
    environment = {}
    for item in settings.flag:
        name, separator, value = item.partition("=")
        if name in SYCL_TUNING:
            if not separator or value not in {"0", "1"} or not any(
                    gpu.lower().startswith("sycl") for gpu in settings.gpu):
                raise ValueError("SYCL graph/XMX tuning requires a SYCL device and a 0 or 1 value")
            environment[name] = value
            continue
        if name not in TUNING or not separator or not re.fullmatch(r"[A-Za-z0-9_.-]+", value):
            raise ValueError("Unsupported engine flag or value")
        if name in {"-ngl", "-t", "-b", "-ub"} and (
            not value.isdecimal() or not (0 if name == "-ngl" else 1) <= int(value) <= 65536
        ):
            raise ValueError(f"Invalid value for {name}")
        values[name] = value
    if (int(values["-ngl"]) > 0) != accelerated:
        raise ValueError("GPU layers must agree with the selected devices")
    if int(values["-ub"]) > int(values["-b"]):
        raise ValueError("Micro-batch cannot exceed batch")
    return values, environment


def plan(settings):
    engine = settings.engine.resolve(strict=True)
    model = settings.model.resolve(strict=True)
    devices = settings.gpu
    library_dirs = [str(path.resolve(strict=True)) for path in getattr(settings, "library_dir", [])]
    if settings.threads < 1 or any(not Path(path).is_dir() for path in library_dirs):
        raise ValueError("Use a positive thread count and existing library directories")
    if len(devices) > 2 or len(set(devices)) != len(devices) or any(not DEVICE.fullmatch(g) for g in devices):
        raise ValueError("Select up to two distinct engine GPU identifiers")
    if len(devices) == 2 and devices[0].rstrip("0123456789").lower() != devices[1].rstrip("0123456789").lower():
        raise ValueError("Both GPUs must use the same engine backend")
    if settings.split and len(devices) != 2:
        raise ValueError("A tensor split requires two selected GPUs")
    split = settings.split or "1/1"
    if len(devices) == 2 and not re.fullmatch(r"[1-9][0-9]{0,2}/[1-9][0-9]{0,2}", split):
        raise ValueError("Use two positive integer split weights, such as 1/1")
    values, environment = tuning_values(settings, bool(devices))
    device_args = ["-dev", "/".join(devices) if devices else "none"]
    if len(devices) == 2:
        device_args.extend(("-sm", settings.split_mode, "-ts", split))
    command = [str(engine), "-m", str(model)]
    for key, value in values.items():
        command.extend((key, value))
    command.extend((*device_args, "-o", "json"))
    warmup = PROFILE["warmup"]["accelerated" if devices else "cpu"]
    warmup_shape = warmup["prompt_tokens"], warmup["generated_tokens"]
    warmup_args = ["-p", "0", "-n", str(warmup["plus_generation_row_tokens"]),
                   "-pg", f"{warmup_shape[0]},{warmup_shape[1]}", "-r", "1"]
    return {
        "suite": "NormieBench", "profile": PROFILE["profile_id"], "mode": "local report only",
        "engine_sha256": digest(engine), "model_files": model_identity(model),
        "requested_devices": devices, "split": split if len(devices) == 2 else None,
        "settings": values, "custom_flags": settings.flag, "workloads": shapes(),
        "library_dirs": library_dirs,
        "repetitions": PROFILE["repetitions"], "score_definition": PROFILE["score"],
        "device_command": [str(engine), "--list-devices"] if devices else None,
        "warmup_command": command + warmup_args, "measured_command": command + measured_args(),
        **({"tuning_environment": environment} if environment else {}),
    }


def verify_devices(rows, devices):
    if not devices:
        if any(int(row.get("n_gpu_layers", 0)) != 0 for row in rows):
            raise ValueError("CPU run reported unexpected accelerator offload")
        return
    for row in rows:
        observed = set(re.findall(DEVICE, str(row.get("devices", ""))))
        if int(row.get("n_gpu_layers", 0)) <= 0 or observed != set(devices):
            raise ValueError("Engine did not report the selected GPUs and accelerator offload")


def run(settings, approved):
    started = time.monotonic()
    if plan(settings) != approved:
        raise ValueError("Engine or model changed after approval")
    devices = approved["requested_devices"]
    libraries = approved["library_dirs"]
    tuning = approved.get("tuning_environment", {})
    inventory = {}
    if devices:
        found = execute(approved["device_command"], 30, libraries, tuning)
        listing = found.stdout + "\n" + found.stderr
        available = set(DEVICE.findall(listing))
        if not set(devices) <= available:
            raise ValueError("The engine did not discover all approved GPUs")
        inventory = {device: {"name":name, "memory_mib":int(memory)}
                     for device, name, memory in DEVICE_MEMORY.findall(listing) if device in devices}
    setup = time.monotonic()
    execute(approved["warmup_command"], 1200, libraries, tuning)
    warmed = time.monotonic()
    for attempt in (1, 2):
        stdout, evidence = measured(approved["measured_command"], libraries, devices, tuning)
        rows = json.loads(stdout)
        verify_devices(rows, devices)
        result = scores(rows, bool(devices))
        if result["stable"]:
            break
    finished = time.monotonic()
    allowed_fields = ROW_DEFAULTS.keys() | {"samples_ns", "samples_ts"}
    workloads = [{key: row[key] for key in allowed_fields if key in row} for row in rows]
    return {"workloads": workloads, "scores": result, "gpu_activity_by_pci": evidence,
            "device_inventory": inventory,
            "timings": {"setup_ms": int((setup-started)*1000), "download_ms": 0,
                        "warmup_ms": int((warmed-setup)*1000), "benchmark_ms": int((finished-warmed)*1000),
                        "benchmark_attempts": attempt, "total_ms": int((finished-started)*1000)}}


def save(directory, report, filename=None):
    directory.mkdir(parents=True, exist_ok=True)
    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    file = directory / (filename or f"normiebench-{timestamp}-{uuid4().hex[:10]}.json")
    descriptor, temp_name = tempfile.mkstemp(dir=directory, prefix=".normiebench-")
    temporary = Path(temp_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(report, output, indent=2, allow_nan=False)
            output.write("\n")
        temporary.replace(file)
    finally:
        temporary.unlink(missing_ok=True)
    return file


def hardware_summary():
    hardware = {"os": platform.system(), "kernel": platform.release(),
                "arch": platform.machine(), "logical_cpus": os.cpu_count()}
    try:
        cpuinfo = Path("/proc/cpuinfo").read_text(encoding="utf-8")
        model = re.search(r"^model name\s*:\s*(.+)$", cpuinfo, re.MULTILINE)
        if model:
            hardware["cpu"] = model.group(1).strip()
        cores = set(re.findall(r"^physical id\s*:\s*(\d+).*?^core id\s*:\s*(\d+)",
                              cpuinfo, re.MULTILINE | re.DOTALL))
        if cores:
            hardware["physical_cores"] = len(cores)
        memory = Path("/proc/meminfo").read_text(encoding="utf-8")
        total = re.search(r"^MemTotal:\s+(\d+) kB", memory, re.MULTILINE)
        if total:
            hardware["memory_kib"] = int(total.group(1))
        hardware["os"] = platform.freedesktop_os_release().get("PRETTY_NAME", hardware["os"])
    except OSError:
        if platform.processor():
            hardware["cpu"] = platform.processor()
    return hardware


def select_devices(settings):
    if settings.device == "cpu" or settings.backend == "cpu":
        if settings.gpu:
            raise ValueError("CPU mode cannot use --gpu")
        return
    if settings.gpu or settings.hal_report:
        return
    result = execute([str(settings.engine.resolve()), "--list-devices"], 30,
                     [str(path) for path in settings.library_dir])
    devices = DEVICE.findall(result.stdout + "\n" + result.stderr)
    choices = [name for name in dict.fromkeys(devices) if settings.backend == "auto"
               or name.rstrip("0123456789").lower() == settings.backend]
    if settings.gpu_index < len(choices):
        settings.gpu = [choices[settings.gpu_index]]
    elif settings.device == "gpu" or settings.backend != "auto" or settings.gpu_index:
        raise ValueError("The requested GPU index was not found in this engine")


def original_report(report, device_policy):
    plan = report["plan"]
    gpu = plan["requested_devices"]
    backend = gpu[0].rstrip("0123456789").lower() if gpu else "cpu"
    if backend == "hip":
        backend = "rocm"
    indices = [int(re.search(r"\d+$", name)[0]) for name in gpu]
    return document(
        PROFILE, report["workloads"], report["scores"], plan["model_files"], report["hardware"],
        report["timings"], backend=backend, devices=indices, requested_device=device_policy,
        created_at=int(datetime.fromisoformat(report["started_at"]).timestamp()),
    )


def main():
    if sys.argv[1:2] == ["--reference"]:
        from prepare_public import main as reference_main

        del sys.argv[1]
        return reference_main()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path)
    model = parser.add_mutually_exclusive_group()
    model.add_argument("--model", type=Path)
    model.add_argument("--installed-model")
    parser.add_argument("--list-models", action="store_true")
    parser.add_argument("--models-dir", type=Path, action="append", default=[])
    parser.add_argument("--gpu", action="append", default=[], help="Exact llama-bench device ID")
    parser.add_argument("--device", choices=("auto", "cpu", "gpu"), default="auto")
    parser.add_argument("--backend", choices=("auto", "cpu", "cuda", "rocm", "sycl", "vulkan", "metal"), default="auto")
    parser.add_argument("--gpu-index", type=int, choices=range(65), default=0, metavar="INDEX")
    parser.add_argument("--single-gpu", action="store_true")
    parser.add_argument("--split")
    parser.add_argument("--split-mode", choices=("layer", "row", "tensor"), default="layer")
    parser.add_argument("--threads", type=int, default=os.cpu_count() or 1)
    parser.add_argument("--library-dir", type=Path, action="append", default=[])
    parser.add_argument("--flag", action="append", default=[], help="Example --flag=-fa=on")
    parser.add_argument("--reports", "--cache-dir", type=Path, default=Path("normiebench-reports"))
    parser.add_argument("--mode", choices=("local", "submit"))
    parser.add_argument("--no-submit", action="store_true")
    parser.add_argument("--json", action="store_true")
    parser.add_argument("--hal-report", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--preview", action="store_true")
    parser.add_argument("--approved-plan", help="SHA-256 of a previously reviewed plan")
    settings = parser.parse_args()
    if settings.list_models or settings.installed_model:
        inventory = installed(settings.models_dir)
        if settings.list_models:
            print(json.dumps({name: str(path) for name, path in inventory.items()}, indent=2))
            return 0
        settings.model = inventory.get(settings.installed_model)
        if settings.model is None:
            parser.error("The selected model is unavailable. Check --list-models.")
    if settings.engine is None or settings.model is None:
        parser.error("Select --engine and provide --model or --installed-model")
    if settings.single_gpu and len(settings.gpu) > 1:
        parser.error("--single-gpu cannot be combined with multiple device IDs")
    mode = choose_mode("local" if settings.no_submit or settings.preview or settings.hal_report else settings.mode)
    report = {"runner": "NormieBench Python", "started_at": datetime.now(timezone.utc).isoformat(),
              "publication": "local-only", "status": "failed", "hardware": hardware_summary()}
    stage = "plan"
    try:
        select_devices(settings)
        approved = plan(settings)
        content = json.dumps(approved, indent=2, sort_keys=True)
        plan_id = hashlib.sha256(content.encode()).hexdigest()
        print(content)
        print("Plan SHA-256", plan_id, flush=True)
        if settings.preview:
            return 0
        if settings.approved_plan != plan_id:
            if settings.approved_plan or not sys.stdin.isatty() or input("Type RUN to approve this plan: ") != "RUN":
                print("Run only starts with approval of this exact plan.", file=sys.stderr)
                return 2
        report["plan"] = approved
        report["plan_sha256"] = plan_id
        stage = "benchmark"
        report.update(run(settings, approved))
        report["original_result"] = original_report(report, settings.device)
        report["status"] = "completed"
    except (OSError, ValueError, TypeError, KeyError, RuntimeError, subprocess.TimeoutExpired) as error:
        report["failure"] = {"stage": stage, "type": type(error).__name__}
        report["local_error"] = str(error)
        if getattr(error, "local_stderr", None):
            report["local_engine_stderr"] = error.local_stderr
    output = report if settings.hal_report else (
        report["original_result"] if report["status"] == "completed"
        else crash(stage, report["hardware"], settings.backend)
    )
    filename = "last-result.json" if not settings.hal_report and report["status"] == "completed" else None
    path = save(settings.reports, output, filename)
    print(f"Local report {path}")
    if report["status"] == "completed":
        print_result(report["original_result"], path)
        if settings.json:
            print(encode(report["original_result"]).decode("utf-8"))
        if mode == "submit":
            print("This report is local-only. Use --reference with the required engine and model for public submission.")
        return 0
    print(report["local_error"], file=sys.stderr)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
