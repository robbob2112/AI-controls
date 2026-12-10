"""HAL benchmark-control adapter. Runs the Python runner with no external network."""
import argparse
from dataclasses import dataclass
from functools import lru_cache
import hashlib
from itertools import product
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import threading
import time
import uuid

ROOT = Path("/opt/normiebench")
REPORTS = Path("/var/lib/hal-benchmarks/normiebench")
ENGINE = Path("/opt/llama.cpp/bin/llama-bench")
VULKAN_ENGINE = ROOT / "engines/vulkan/bin/llama-bench"
CATALOG = Path("/opt/hal-dashboard")
PINNED = Path("/scratch/b65-model-testing/normiebench-qwen25-7b")
PINNED_NAME = "NormieBench Qwen2.5-7B-Instruct Q4_K_M"
LIBRARIES = tuple(map(Path, (
    "/opt/intel/oneapi/2026.1/lib", "/opt/intel/oneapi/dnnl/2026.0/lib",
    "/opt/llama.cpp/local",
)))
# Existing HAL assignments, paired by PCI identity with the site hardware inventory.
ARC = {"0000:04:00.0": "SYCL0", "0000:09:00.0": "SYCL1"}
REPORT = re.compile(r"normiebench-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{10}\.json")
EVALPLUS = Path("/scratch/b65-model-testing/standardized/evalplus/bin/python")
MODEL_DEFAULTS = ROOT / "model-benchmark-defaults.json"
CODING_DEFAULTS = {"batch": 512, "microbatch": 256, "context": 8192, "temperature": 0,
                   "seed": 42, "max_tokens": 1024, "flash": "on", "kv": "f16"}
LOCK = threading.Lock()
PROCESS = None
GROUP = None


class QueuedBenchmarkFailure(RuntimeError):
    def __init__(self, reports, status):
        super().__init__(f"Local benchmark worker returned status {status}. See the saved report.")
        self.reports = reports


def import_path(path):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))


def model_defaults():
    if not MODEL_DEFAULTS.exists():
        return {}
    return json.loads(MODEL_DEFAULTS.read_text(encoding="utf-8"))


def defaults_key(data):
    return json.dumps([data.get("suite", "normiebench"), data.get("model"), data.get("backend")],
                      ensure_ascii=False, separators=(",", ":"))


def write_model_defaults(entries):
    descriptor, name = tempfile.mkstemp(dir=MODEL_DEFAULTS.parent, prefix=".benchmark-defaults-")
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8") as output:
            json.dump(entries, output, ensure_ascii=False, allow_nan=False, indent=2)
        os.replace(name, MODEL_DEFAULTS)
    finally:
        Path(name).unlink(missing_ok=True)


def store_defaults(data, available_models, current_gpus, controller):
    import_path(ROOT / "runner")
    import evalplus_local
    import normiebench

    suite = data.get("suite", "normiebench")
    backend = data.get("backend")
    legacy = suite in {"hourly","fixed"}
    if legacy:
        models = {item["name"] for item in controller.installed_models() if item.get("benchmark")}
        gpu = data.get("gpu")
        targets = ("b65", "b65-1") if gpu == "compare" else (gpu,)
        profiles = [controller.PROFILE_MAP.get((target, backend, suite)) for target in targets]
        if not all(profiles):
            raise ValueError("Choose a supported GPU and backend")
    else:
        models = available_models
    if data.get("model") not in models or backend not in {"cpu","sycl","vulkan","littlebit"}:
        raise ValueError("Choose an installed model and backend")
    if not legacy and suite != "normiebench" and suite not in evalplus_local.runnable_suites():
        raise ValueError("Choose an available benchmark suite")
    if not legacy and suite != "normiebench" and backend not in {"cpu","sycl"}:
        raise ValueError("Choose CPU or SYCL for a coding suite")
    key = defaults_key(data)
    with LOCK:
        entries = model_defaults()
        if data["op"] == "normiebench-reset-defaults":
            entries.pop(key, None)
        else:
            before = entries.get(key, {})
            if legacy:
                tune = data.get("tuning", {})
                if not isinstance(tune, dict):
                    raise ValueError("Expected advanced tuning settings")
                tuning = before.get("tuning", {}) | tune
                for profile, target in zip(profiles, targets):
                    controller.tuning.validate(tuning, profile, target)
                entries[key] = {"tuning":tuning}
            elif suite == "normiebench":
                selected = settings(data, available_models, current_gpus)
                flags = merge_flags(before.get("flags", []), selected.flag)
                selected.flag = flags
                normiebench.tuning_values(selected, bool(selected.gpu))
                entries[key] = {"flags":flags}
                entries[key].update({key: before[key] for key in ("gpus", "split", "split_mode")
                                     if key in before})
            else:
                selected = settings(data, available_models, current_gpus)
                base = dict(CODING_DEFAULTS, threads=selected.threads)
                tuning = coding_tuning(data.get("tuning", {}), base | before.get("tuning", {}))
                entries[key] = {"tuning": {key: value for key, value in tuning.items() if base[key] != value}}
        write_model_defaults(entries)
    return {"model_defaults":entries}


def merge_flags(base, explicit):
    return list({value.partition("=")[0]:value for value in base + explicit}.values())


def plan_fingerprint(plan):
    return hashlib.sha256(json.dumps(plan, indent=2, sort_keys=True).encode()).hexdigest()


def optimization_plan(model, available_models, current_gpus):
    if model not in available_models:
        raise ValueError("Choose an installed model")
    import_path(ROOT / "runner")
    from normiebench import digest, model_identity

    def card_bytes(gpu):
        return gpu.get("vram_bytes") or 0
    cards = [gpu for gpu in current_gpus if gpu["id"] in ARC
             and {"vulkan", "sycl"} <= gpu["engine_ids"].keys()]
    cards.sort(key=lambda gpu: (-card_bytes(gpu), gpu["id"]))
    if not cards:
        raise ValueError("No GPU supports both Vulkan and SYCL in the installed engines")
    model_path = available_models[model]
    weights = model_identity(model_path)
    required = sum(shard["bytes"] for shard in weights) + 2 * 1024**3
    selected = cards[:1] if required <= card_bytes(cards[0]) else cards[:2]
    if required > sum(map(card_bytes, selected)):
        raise ValueError("The model exceeds the available GPU memory for a Vulkan and SYCL sweep")
    backends = {"vulkan": digest(VULKAN_ENGINE), "sycl": digest(ENGINE)}
    return {"model": model, "gpus": [gpu["id"] for gpu in selected],
            "gpu_names": [gpu["display_name"] for gpu in selected],
            "weights": weights, "engines": backends, "threads": physical_cores(),
            "matrix": {"batch / microbatch": [[128, 128], [256, 256], [512, 256],
                                                [512, 512], [1024, 512], [2048, 512]],
                       "KV cache": ["f16", "q8_0", "q4_0"], "Flash Attention": ["off", "on"]},
            "followup": ["CPU threads", "GPU offload", "model load mode", "SYCL graphs and XMX"]
                        + (["split mode", "split weights"] if len(selected) == 2 else [])}


def sweep_record(identifier):
    if not isinstance(identifier, str) or not re.fullmatch(r"[0-9a-f]{32}", identifier):
        raise ValueError("Choose a saved optimization sweep")
    return REPORTS / f"optimization-{identifier}.json"


def sweep_variants(plan):
    matrix = plan["matrix"]
    for (batch, microbatch), cache, flash in product(*matrix.values()):
        if flash == "off" and cache != "f16":
            continue
        yield {"flags": [f"-b={batch}", f"-ub={microbatch}", f"-ctk={cache}",
                         f"-ctv={cache}", f"-fa={flash}"]}


def followup_variants(winner, threads, backend, split):
    flags = winner["flags"]
    changes = [f"-t={max(1, threads // 2)}", "-ngl=24", "-lm=none", "-lm=dio"]
    if backend == "sycl":
        changes += [f"GGML_SYCL_ENABLE_{name}={value}"
                    for name, value in product(("GRAPH", "XMX"), (0, 1))]
    for flag in changes:
        yield {"flags": merge_flags(flags, [flag])}
    if split:
        for mode in ("row", "tensor"):
            yield {"flags": flags, "split_mode": mode}
        for ratio in ("2/1", "1/2"):
            yield {"flags": flags, "split": ratio}


def execute_sweep(data, plan, available_models, current_gpus, controller):
    import_path(ROOT / "runner")
    import normiebench

    path = sweep_record(data["sweep_id"])
    record = controller.worker.read_json(path)
    reports = []
    record["status"] = "running"
    controller.worker.write_json(path, record)

    def evaluate(backend, variant):
        request = {"model": plan["model"], "backend": backend, "gpus": plan["gpus"], **variant}
        row = {"request": request}
        try:
            selected = settings(request, available_models, current_gpus)
            approved = normiebench.plan(selected)
            if (approved["engine_sha256"] != plan["engines"][backend]
                    or approved["model_files"] != plan["weights"]):
                raise ValueError("The benchmark engine or model changed after approval")
            names = queue_reports(sandbox(selected, plan_fingerprint(approved)))
            if not names:
                raise ValueError("The engine returned no benchmark report")
            report = controller.worker.read_json(REPORTS / names[-1])
            row.update(report=names[-1], score=report["scores"]["score"],
                       stable=report["scores"]["stable"])
            reports.extend(names)
        except (OSError, ValueError, KeyError, QueuedBenchmarkFailure) as error:
            row["error"] = str(error)
        record["trials"].append(row)
        if row.get("stable") and row["score"] > record["winners"].get(backend, {}).get("score", -1):
            record["winners"][backend] = row
        controller.worker.write_json(path, record)

    try:
        for backend in plan["engines"]:
            for variant in sweep_variants(plan):
                evaluate(backend, variant)
            winner = record["winners"].get(backend)
            if winner:
                for variant in followup_variants(winner["request"], plan["threads"], backend,
                                                 len(plan["gpus"]) == 2):
                    evaluate(backend, variant)
    except (Exception, KeyboardInterrupt):
        record["status"] = "interrupted"
        controller.worker.write_json(path, record)
        raise
    record["status"] = "complete" if record["winners"] else "no stable result"
    controller.worker.write_json(path, record)
    return {"reports": reports}


def optimization_dispatch(data, available_models, current_gpus, controller, queue_worker):
    operation = data["op"]
    if operation == "normiebench-optimize-save":
        record = controller.worker.read_json(sweep_record(data.get("sweep_id")))
        if record["status"] != "complete" or not record["winners"]:
            raise ValueError("Wait for a completed sweep with a stable result")
        if data.get("model") != record["model"]:
            raise ValueError("Select the model tested by this sweep before saving")
        import_path(ROOT / "runner")
        import normiebench

        winners = {}
        for row in record["winners"].values():
            request = row["request"]
            selected = settings(request, available_models, current_gpus)
            normiebench.tuning_values(selected, True)
            saved = {"flags": selected.flag}
            if len(selected.gpu) == 2:
                saved.update(gpus=request["gpus"], split=selected.split, split_mode=selected.split_mode)
            winners[defaults_key(request)] = saved
        with LOCK:
            entries = model_defaults() | winners
            write_model_defaults(entries)
        return {"model_defaults": entries}
    try:
        plan = optimization_plan(data.get("model"), available_models, current_gpus)
        fingerprint = plan_fingerprint(plan)
        if operation == "normiebench-optimize-run" and data.get("fingerprint") != fingerprint:
            raise ValueError("Review the current optimization plan before starting")
    except (OSError, ValueError) as error:
        if queue_worker and operation == "normiebench-optimize-run":
            path = sweep_record(data.get("sweep_id"))
            if path.is_file():
                record = controller.worker.read_json(path)
                record.update(status="failed", error=str(error))
                controller.worker.write_json(path, record)
        raise
    if operation == "normiebench-optimize-preview":
        count = sum(1 for _ in sweep_variants(plan)) * len(plan["engines"])
        return {"plan": plan, "count": count, "fingerprint": fingerprint, "sweep_id": uuid.uuid4().hex}
    if operation != "normiebench-optimize-run":
        raise ValueError("Unknown optimization operation")
    if queue_worker:
        return execute_sweep(data, plan, available_models, current_gpus, controller)
    path = sweep_record(data.get("sweep_id"))
    with LOCK:
        if path.exists():
            record = controller.worker.read_json(path)
            if fingerprint != record["fingerprint"]:
                raise ValueError("This identifier belongs to a different sweep")
            return {"message": "This sweep is already queued or complete."}
        controller.worker.write_json(path, {"model": plan["model"], "status": "queued",
                                            "fingerprint": fingerprint, "trials": [], "winners": {}})
        try:
            return queue_suite({**data, "gpus": plan["gpus"], "suite": "Optimize settings",
                                "placement": "end"}, controller)
        except Exception:
            path.unlink(missing_ok=True)
            raise


def models(controller, inventory=None):
    from ai_model_catalog import NATIVE_PREFIX, native_models, native_weight
    presets = {NATIVE_PREFIX + item["id"]: item for item in native_models() if "id" in item}
    results = {}
    if inventory is None:
        inventory = controller.installed_models()
    for model in inventory:
        if not model.get("benchmark"):
            continue
        name = model["name"]
        try:
            if name in presets:
                weight = native_weight(presets[name])
                if weight:
                    results[name] = weight[0]
            elif model.get("source") == "Ollama":
                digest = controller.model_weight(name, model["digest"])
                results[name] = Path("/data/ollama/models/blobs") / ("sha256-" + digest)
        except (OSError, ValueError, KeyError, StopIteration):
            continue
    pinned = PINNED / "qwen2.5-7b-instruct-q4_k_m-00001-of-00002.gguf"
    second = PINNED / "qwen2.5-7b-instruct-q4_k_m-00002-of-00002.gguf"
    if pinned.is_file() and second.is_file():
        results[PINNED_NAME] = pinned
    return results


def gpus():
    import_path(CATALOG)
    import hardware_inventory
    discovered = []
    vulkan = vulkan_devices()
    vram = vulkan_memory(int(time.monotonic()) // 60)
    for gpu in hardware_inventory.status()["gpus"]:
        if not gpu.get("present"):
            continue
        address = gpu["id"]
        engine_id = ARC.get(address)
        if (gpu.get("vendor_id"), gpu.get("device_id")) != ("0x8086", "0xe222"):
            engine_id = None
        display_name = f"Intel Arc Pro B65-{engine_id[-1]}" if engine_id else gpu["model"]
        device_ids = {}
        if engine_id:
            device_ids["sycl"] = engine_id
        if address in vulkan:
            device_ids["vulkan"] = vulkan[address]
        measured = vram.get(vulkan.get(address)) if engine_id else gpu.get("vram_bytes")
        discovered.append({**gpu, "display_name": display_name, "engine_id": engine_id,
                           "engine_ids": device_ids, "vram_bytes": measured or gpu.get("vram_bytes")})
    return discovered


def vulkan_devices():
    probe = VULKAN_ENGINE.with_name("device-pci")
    if not VULKAN_ENGINE.is_file() or not probe.is_file():
        return {}
    try:
        output = subprocess.run(isolated_worker() + [
            "--setenv", "LD_LIBRARY_PATH", str(probe.parent), str(probe)
        ], capture_output=True, check=True, text=True, timeout=6).stdout
    except (OSError, subprocess.SubprocessError):
        return {}
    return dict((address, name) for name, address in
                re.findall(r"^(Vulkan\d+) ([0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7])$", output, re.MULTILINE))


@lru_cache(maxsize=2)
def vulkan_memory(minute):
    try:
        result = subprocess.run(isolated_worker() + [
            "--setenv", "LD_LIBRARY_PATH", str(VULKAN_ENGINE.parent),
            str(VULKAN_ENGINE), "--list-devices",
        ], capture_output=True, text=True, check=True, timeout=8)
    except (OSError, subprocess.SubprocessError):
        return {}
    return {device: int(mib) * 1024**2 for device, mib in re.findall(
        r"^\s*(Vulkan\d+): .*\((\d+) MiB,", result.stdout + result.stderr, re.MULTILINE)}


def engine_builds(backend):
    if backend == "vulkan":
        return {"default": (VULKAN_ENGINE, (VULKAN_ENGINE.parent,), "Configured Vulkan build")}
    choices = {"default": (ENGINE, LIBRARIES, "Configured HAL build")}
    configured = os.environ.get("AI_CONTROLS_ALT_SYCL_ENGINE")
    alternative = Path(configured).resolve() if configured else None
    if alternative and alternative.is_file() and alternative != ENGINE.resolve():
        choices["local-sycl"] = (alternative, (alternative.parent, *LIBRARIES[:2]), "Local SYCL build")
    return choices


def settings(data, available_models, available_gpus):
    model = available_models.get(data.get("model"))
    if model is None:
        raise ValueError("Choose an installed, compatible model")
    selected = data.get("gpus", [])
    if not isinstance(selected, list) or len(selected) > 2:
        raise ValueError("Choose CPU or at most two discovered GPUs")
    backend = data.get("backend") or ("sycl" if selected else "cpu")
    if backend not in {"cpu", "sycl", "vulkan"} or (backend == "cpu") != (not selected):
        raise ValueError("Choose a backend compatible with the selected GPUs")
    discovered = {gpu["id"]: gpu["engine_ids"][backend] for gpu in available_gpus
                  if backend in gpu["engine_ids"]}
    if any(item not in discovered for item in selected):
        raise ValueError("Those GPUs are unavailable in this local engine")
    flags = data.get("flags", [])
    if not isinstance(flags, list) or len(flags) > 12 or not all(isinstance(flag, str) for flag in flags):
        raise ValueError("Enter one supported flag per line")
    count = physical_cores()
    build = data.get("engine_build", "default")
    choices = engine_builds(backend)
    if not isinstance(build, str) or build not in choices:
        raise ValueError("Choose a reviewed engine build for this backend")
    engine, libraries, _ = choices[build]
    return argparse.Namespace(engine=engine, model=model, gpu=[discovered[pci] for pci in selected],
                              split=data.get("split") or None, split_mode=data.get("split_mode", "layer"),
                              threads=count, flag=flags, library_dir=libraries)


def isolated_worker():
    return ["/usr/sbin/runuser", "-u", "benchmark", "--", "/usr/bin/bwrap", "--unshare-net",
            "--unshare-pid", "--die-with-parent", "--new-session", "--clearenv",
            "--setenv", "PATH", "/usr/bin:/bin", "--ro-bind", "/", "/",
            "--tmpfs", "/run", "--tmpfs", "/tmp", "--tmpfs", "/home", "--tmpfs", "/root",
            "--tmpfs", "/var", "--dev", "/dev", "--dev-bind", "/dev/dri", "/dev/dri", "--proc", "/proc"]


def sandbox(selected, fingerprint):
    command = isolated_worker() + [
               "--bind", str(REPORTS), str(REPORTS), "--chdir", str(ROOT),
               "/usr/bin/python3", str(ROOT / "runner/normiebench.py"),
               "--engine", str(selected.engine), "--model", str(selected.model),
               "--threads", str(selected.threads), "--reports", str(REPORTS),
               "--hal-report",
               "--approved-plan", fingerprint, "--split-mode", selected.split_mode]
    if selected.split:
        command.extend(("--split", selected.split))
    for gpu in selected.gpu:
        command.extend(("--gpu", gpu))
    for directory in selected.library_dir:
        command.extend(("--library-dir", str(directory)))
    command.extend("--flag=" + flag for flag in selected.flag)
    return command


def queue_suite(data, controller):
    if not controller.mutable():
        raise ValueError("The HAL queue worker is not ready")
    placement = data["placement"]
    if placement not in {"now", "start", "end"}:
        raise ValueError("Choose NOW, START of queue or END of queue")
    ids = data.get("gpus", [])
    gpu = "both" if len(ids) == 2 else {
        "0000:04:00.0": "b65", "0000:09:00.0": "b65-1"
    }.get(ids[0] if ids else "", "cpu")
    pair = uuid.uuid4().hex
    request = {key: data[key] for key in (
        "op", "suite", "model", "backend", "engine_build", "gpus", "flags", "compare",
        "split", "split_mode", "tuning", "fingerprint", "sweep_id"
    ) if key in data}
    spec = {"version":1, "kind":"benchmark", "profile":"local-suite", "pair_id":pair,
            "model":data["model"], "gpu":gpu, "request":request,
            "timeout_seconds":21600 if data["op"] != "normiebench-run" else 7200,
            "label":data.get("suite", "NormieBench") + " · " + data["model"]}
    if "fan_percent" in data:
        spec["fan_percent"] = data["fan_percent"]
    if placement != "now" and data.get("not_before"):
        spec["not_before"] = data["not_before"]
    controller.worker.validate(spec)
    jobs = [(controller.Q.pending / f"new-local-suite-{pair[:10]}.json", spec)]
    if gpu != "cpu" and data.get("cooldown_seconds", 0):
        cooldown = {"version":1,"kind":"cooldown","gpu":gpu,"pair_id":pair,
                    "target_c":"previous-start","timeout_seconds":data["cooldown_seconds"]}
        if "not_before" in spec:
            cooldown["not_before"] = spec["not_before"]
        controller.worker.validate(cooldown)
        jobs.append((controller.Q.pending / f"new-local-cooldown-{pair[:10]}.json", cooldown))
    with controller.worker.schedule_lock(controller.Q.root):
        controller.recover_rewrite()
        existing = controller.groups()
        ordered = existing + [jobs] if placement == "end" else [jobs] + existing
        controller.rewrite(ordered)
    return {"message":"Added the reviewed local benchmark to HAL’s queue.", "pair_id":pair}


def dispatch(data, controller, queue_worker=False):
    global PROCESS, GROUP
    operation = data["op"]
    if operation == "normiebench-optimize-status":
        path = sweep_record(data.get("sweep_id"))
        if not path.is_file():
            raise ValueError("This optimization sweep could not be found")
        return {"optimization": controller.worker.read_json(path)}
    if operation in {"normiebench-report","normiebench-submit-public"}:
        name = data.get("name", "")
        if not isinstance(name, str) or not REPORT.fullmatch(name):
            raise ValueError("Choose a saved NormieBench report")
        path = REPORTS / name
        if path.resolve(strict=True) != path or path.stat().st_size > 500000:
            raise ValueError("Invalid report file")
        report = json.loads(path.read_text(encoding="utf-8"))
        if operation == "normiebench-submit-public":
            if not report.get("public_payload_sha256"):
                raise ValueError("Choose a result with a reviewed public payload")
            import_path(ROOT / "runner")
            from public_submission import submit

            return submit(report, path, data.get("approval"), data.get("sha256"))
        review = None
        if report.get("runner") == "NormieBench Python":
            import_path(ROOT / "runner")
            from review_upload import payload_bytes

            body = payload_bytes(report)
            review = {"body":body.decode("ascii"),"sha256":hashlib.sha256(body).hexdigest(),
                      "receiver":"compatible Python report receiver"}
        if report.get("public_payload_sha256"):
            import_path(ROOT / "runner")
            from public_submission import reviewed_payload

            body, signature = reviewed_payload(report, path)
            review = {"body":body.decode("ascii"),"sha256":signature,
                      "receiver":"https://normiebench.com/results"}
        return {"report": report, "review": review}
    current_gpus = gpus()
    if operation == "normiebench-gpus":
        return {"gpus": current_gpus}
    inventory = controller.installed_models()
    available_models = models(controller, inventory)
    if operation.startswith("normiebench-optimize-"):
        return optimization_dispatch(data, available_models, current_gpus, controller, queue_worker)
    if operation == "normiebench-state":
        import_path(ROOT / "runner")
        import evalplus_local
        from normiebench import PROFILE

        threads = physical_cores()
        engine = PROFILE["engine"]
        files = sorted((path.name for path in REPORTS.glob("normiebench-*.json") if REPORT.fullmatch(path.name)),
                       reverse=True)
        unavailable_models = {
            model["name"]: (
                "LittleBit uses its own CPU runner"
                if model.get("source") == "LittleBit"
                else "This runner needs a usable local GGUF model file"
            )
            for model in inventory
            if model["name"] not in available_models
        }
        return {"models": sorted(available_models), "gpus": current_gpus,
                "unavailable_models": unavailable_models,
                "model_files": {name: path.resolve().name for name, path in available_models.items()},
                "backends": ["sycl", "cpu", *(["vulkan"] if any(
                    "vulkan" in gpu["engine_ids"] for gpu in current_gpus) else [])],
                "engine_builds": {backend: [{"id": key, "label": info[2]} for key, info in engine_builds(backend).items()]
                                  for backend in ("sycl", "cpu", "vulkan")},
                "runnable_standard_suites": evalplus_local.runnable_suites() if EVALPLUS.is_file() else [],
                "normiebench_defaults": {"threads":threads, "batch":engine["batch"],
                                         "microbatch":engine["micro_batch"], "flash":"off", "kv":"f16",
                                         "load_mode":"mmap"},
                "coding_defaults": dict(CODING_DEFAULTS, threads=threads),
                "model_defaults": model_defaults(),
                "reports": files[:100], "active": active()}
    if operation in {"normiebench-save-defaults", "normiebench-reset-defaults"}:
        return store_defaults(data, available_models, current_gpus, controller)
    if operation in {"normiebench-standard-preview", "normiebench-standard-run"}:
        return standard_dispatch(data, available_models, current_gpus, controller, queue_worker)
    selected = settings(data, available_models, current_gpus)
    key = defaults_key(dict(data, suite="normiebench"))
    saved = model_defaults().get(key, {})
    selected.flag = merge_flags(saved.get("flags", []), selected.flag)
    if saved.get("gpus") == data.get("gpus") and len(selected.gpu) == 2 and not selected.split:
        selected.split = saved.get("split")
        if selected.split_mode == "layer":
            selected.split_mode = saved.get("split_mode", "layer")
    if selected.split_mode not in ("layer", "row", "tensor"):
        raise ValueError("Choose a supported split mode")
    import_path(ROOT / "runner")
    import normiebench
    compare = data.get("compare", False)
    if type(compare) is not bool or (compare and (len(selected.gpu) != 2 or selected.split)):
        raise ValueError("Separate comparison requires two selected GPUs and no split")
    runs = [argparse.Namespace(**(vars(selected) | {"gpu": [gpu]}))
            for gpu in selected.gpu] if compare else [selected]
    previews = [normiebench.plan(run) for run in runs]
    fingerprints = [plan_fingerprint(preview) for preview in previews]
    fingerprint = plan_fingerprint(fingerprints) if compare else fingerprints[0]
    if operation == "normiebench-preview":
        plans = {"plans": previews} if compare else {"plan": previews[0]}
        return {**plans, "fingerprint": fingerprint, "model": data["model"], "gpus": data.get("gpus", [])}
    if operation != "normiebench-run" or data.get("fingerprint") != fingerprint:
        raise ValueError("Review and approve the exact plan before starting")
    if queue_worker:
        reports = []
        for run, verified in zip(runs, fingerprints):
            reports.extend(queue_reports(sandbox(run, verified)))
        return {"reports":reports}
    if "placement" in data:
        return queue_suite(data, controller)
    with LOCK:
        if active():
            raise ValueError("A NormieBench run is already active")
        if controller.running():
            raise ValueError("The HAL benchmark queue is already running a benchmark")
        if compare:
            GROUP = threading.Thread(target=run_group, args=(list(zip(runs, fingerprints)),), daemon=True)
            GROUP.start()
        else:
            PROCESS = launch(selected, fingerprint, "w")
    return {"message": "Started locally with an isolated network namespace."}


def active():
    return bool((GROUP and GROUP.is_alive()) or (PROCESS and PROCESS.poll() is None))


def queue_reports(command):
    process = subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                             stderr=subprocess.STDOUT, text=True)
    print(process.stdout, flush=True)
    reports = [Path(match).name for match in re.findall(
        r"/var/lib/hal-benchmarks/normiebench/normiebench-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{10}\.json",
        process.stdout)]
    if process.returncode:
        raise QueuedBenchmarkFailure(reports, process.returncode)
    return reports


def physical_cores():
    cores = subprocess.check_output(["/usr/bin/lscpu", "-p=CORE,SOCKET"], text=True, timeout=3)
    return len({line for line in cores.splitlines() if line and not line.startswith("#")})


def launch(selected, fingerprint, mode):
    with (REPORTS / "last-run.log").open(mode, encoding="utf-8") as log:
        return subprocess.Popen(sandbox(selected, fingerprint), stdout=log, stderr=subprocess.STDOUT,
                                stdin=subprocess.DEVNULL, start_new_session=True)


def run_group(runs):
    for index, (run, fingerprint) in enumerate(runs):
        launch(run, fingerprint, "w" if index == 0 else "a").wait()


def coding_tuning(tune, defaults):
    limits = {"threads": (1, 128), "batch": (1, 2048), "microbatch": (1, 1024),
              "context": (2048, 32768), "temperature": (0, 1), "seed": (0, 2**31-1),
              "max_tokens": (1, 16384)}
    if not isinstance(tune, dict) or any(key not in defaults for key in tune):
        raise ValueError("Unsupported coding suite tuning")
    for key, value in tune.items():
        if key == "flash" and value not in ("on", "off"):
            raise ValueError("Flash Attention requires on or off")
        if key == "kv" and value not in ("f16", "q8_0", "q4_0"):
            raise ValueError("Unsupported KV cache type")
        if key in limits and (type(value) not in (int, float) or not limits[key][0] <= value <= limits[key][1]
                              or (key != "temperature" and type(value) is not int)):
            raise ValueError(f"Invalid value for {key}")
    tuning = defaults | tune
    if tuning["microbatch"] > tuning["batch"]:
        raise ValueError("Micro-batch cannot exceed batch")
    if tuning["max_tokens"] >= tuning["context"]:
        raise ValueError("Generation token limit must be smaller than the context")
    return tuning


def standard_dispatch(data, available_models, current_gpus, controller, queue_worker=False):
    global PROCESS
    import_path(ROOT / "runner")
    import evalplus_local
    suite = data.get("suite")
    if suite not in evalplus_local.runnable_suites() or not EVALPLUS.is_file():
        raise ValueError("No verified local evaluator is installed for this suite")
    if data.get("backend") not in {"sycl", "cpu"} or data.get("flags") or data.get("split"):
        raise ValueError("Coding suites support CPU or SYCL with the structured controls")
    selected = settings(data, available_models, current_gpus)
    if len(selected.gpu) == 2 and not data.get("compare"):
        raise ValueError("Use separate GPU comparison for coding suites")
    defaults = dict(CODING_DEFAULTS, threads=selected.threads)
    overrides = model_defaults().get(defaults_key(data), {}).get("tuning", {})
    tuning = coding_tuning(data.get("tuning", {}), defaults | overrides)
    name, version, file, count = evalplus_local.SUITES[suite]
    config = dict(tuning, suite=suite, model=data["model"], model_path=str(selected.model.resolve()),
                  devices=selected.gpu, tuning=tuning, dataset=name, dataset_version=version,
                  cases=count, endpoint="loopback only")
    fingerprint = hashlib.sha256(json.dumps(config, sort_keys=True).encode()).hexdigest()
    if data["op"] == "normiebench-standard-preview":
        return {"plan": config, "fingerprint": fingerprint}
    if data.get("fingerprint") != fingerprint:
        raise ValueError("Review the exact standardized plan before starting")
    if queue_worker:
        unit = "hal-local-eval-" + uuid.uuid4().hex
        command, path = standard_command(config)
        try:
            reports = queue_reports(command[:1] + ["--unit="+unit] + command[1:])
        finally:
            subprocess.run(["systemctl", "stop", unit], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            Path(path).unlink(missing_ok=True)
        return {"reports":reports}
    if "placement" in data:
        return queue_suite(data, controller)
    with LOCK:
        if active() or controller.running():
            raise ValueError("A benchmark is already active")
        command, _ = standard_command(config)
        with (REPORTS / "last-evalplus.log").open("w", encoding="utf-8") as log:
            PROCESS = subprocess.Popen(command,
                stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
    return {"message":"Started the local coding benchmark. Model requests are restricted to loopback."}


def standard_command(config):
    REPORTS.mkdir(exist_ok=True)
    descriptor, path = tempfile.mkstemp(dir=REPORTS, prefix=".evalplus-plan-", suffix=".json")
    with os.fdopen(descriptor, "w", encoding="utf-8") as destination:
        json.dump(config, destination, allow_nan=False)
    os.chmod(path, 0o644)
    return ["/usr/bin/systemd-run", "--wait", "--collect", "--pipe",
            "--property=User=benchmark", "--property=PrivateNetwork=yes", "--property=IPAddressDeny=any",
            "--property=IPAddressAllow=localhost", "--property=RuntimeMaxSec=21600",
            "--property=MemoryMax=12G",
            str(EVALPLUS), str(ROOT / "runner/evalplus_local.py"), "--plan", path], path
