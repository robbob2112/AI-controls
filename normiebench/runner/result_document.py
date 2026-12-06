"""Serialize the original NormieBench result and crash documents."""
import json
from pathlib import Path
import sys
from uuid import uuid4

VERSION = "7.0.0-alpha.1"
SAMPLING = {
    "applicable": False, "seed": None, "temperature": None,
    "explanation": "llama-bench uses synthetic tokens and excludes tokenization and sampling",
}
ROW_DEFAULTS = {
    **dict.fromkeys("build_commit cpu_info gpu_info backends model_type type_k type_v split_mode devices "
                    "load_mode tensor_split tensor_buft_overrides".split(), ""),
    **dict.fromkeys("build_number model_size model_n_params n_batch n_ubatch n_threads n_gpu_layers "
                    "n_cpu_moe flash_attn main_gpu no_op_offload n_prompt n_gen n_depth".split(), 0),
    **dict.fromkeys("avg_ns stddev_ns avg_ts stddev_ts".split(), 0.0),
    **dict.fromkeys("no_kv_offload embeddings no_host".split(), False),
}


def encode(document):
    return json.dumps(document, indent=2, ensure_ascii=False, allow_nan=False).encode("utf-8")


def choose_mode(mode=None):
    if mode or not sys.stdin.isatty():
        return mode or "local"
    while True:
        answer = input("Save locally or submit after review? [local/submit, default local]: ").strip().lower()
        if answer in ("", "local", "submit"):
            return answer or "local"


def document(profile, rows, scores, model_files, hardware, timings, *, backend, devices,
             machine_id=None, comparable=False, requested_device=None, created_at):
    first = rows[0]
    gpu_index = devices[0] if devices else 0
    release = profile["engine"]
    monitored = first.get("build_commit") == release["commit"][:9] and first.get("build_number") == int(release["release"][1:])
    return {
        "schema_version": 6,
        "benchmark_version": VERSION,
        "benchmark_profile": profile["profile_id"],
        "requested_device": requested_device or ("gpu" if devices else "cpu"),
        "backend": backend,
        "track": "gpu" if devices else "cpu",
        "gpu_index": gpu_index,
        "machine_id": machine_id or "nb-" + uuid4().hex,
        "created_at_unix": created_at,
        "comparable": comparable,
        "sampling": SAMPLING.copy(),
        "execution": {
            "mode": "whole-machine" if len(devices) > 1 else "single-device",
            "device_count": max(1, len(devices)),
            "device_indices": devices or [0],
            "split_mode": first.get("split_mode", ""),
            "tensor_split": first.get("tensor_split", ""),
            "flash_attention": bool(first.get("flash_attn")),
            "gpu_layers": first.get("n_gpu_layers", 0),
            "threads": first.get("n_threads", 0),
        },
        "hardware": {
            "os": hardware.get("os", ""), "os_version": hardware.get("os_version", ""),
            "kernel_version": hardware.get("kernel", ""), "arch": hardware.get("arch", ""),
            "power_source": hardware.get("power_source", "unknown"), "system_model": "",
            "cpu": hardware.get("cpu", first.get("cpu_info", "")),
            "physical_cores": hardware.get("physical_cores") or 0,
            "logical_cores": hardware.get("logical_cpus") or 0,
            "performance_cores": None, "cpu_frequency_mhz": 0,
            "ram_bytes": hardware.get("memory_kib", 0) * 1024,
            "ram_installed_bytes": None, "ram_type": None, "ram_speed_mhz": None,
            "gpu": hardware.get("gpu", first.get("gpu_info", "")),
            "gpu_memory_bytes": hardware.get("gpu_memory_bytes"),
            "gpu_memory_unified": None, "gpu_driver": hardware.get("gpu_driver", ""),
        },
        "software": {
            "runner_version": VERSION,
            "llama_cpp_tag": release["release"] if monitored else "custom",
            "build_commit": first.get("build_commit", ""), "build_number": first.get("build_number", 0),
            "model_revision": profile["model"]["revision"] if model_files == profile["model"]["files"] else "custom-unverified",
            "model_sha256": model_files[0]["sha256"],
            "model_files": model_files,
        },
        "scores": scores,
        "workloads": [{name: row.get(name, value) for name, value in ROW_DEFAULTS.items()} |
                      {name: row.get(name, []) for name in ("samples_ns", "samples_ts")} for row in rows],
        "telemetry": dict.fromkeys(("source", "gpu_start_c", "gpu_max_c", "gpu_end_c",
                                    "cpu_start_c", "cpu_max_c", "cpu_end_c")) | {"samples": []},
        "timings": timings,
    }


def crash(stage, hardware, backend):
    return {"type": "crash", "stage": stage, "os": hardware.get("os", ""),
            "cpu": hardware.get("cpu", ""), "gpu": hardware.get("gpu", ""),
            "backend": backend, "version": VERSION, "stderr": "", "stdout": "", "log_tail": ""}


def print_result(result, path):
    score = result["scores"]
    stable = "stable" if score["stable"] else "unstable"
    print("\nResult")
    print(f"Score     {score['score']:.2f}")
    print(f"Prompt    {score['prompt_tokens_per_second']:.2f} t/s (pp2048)")
    print(f"Generate  {score['generation_tokens_per_second']:.2f} t/s (tg128)")
    print(f"Basket    {score['basket_seconds']:.2f} s")
    print(f"Stability {score['basket_cv_percent']:.2f}% basket / "
          f"{score['basket_range_percent']:.2f}% spread / {score['max_row_cv_percent']:.2f}% max row ({stable})")
    print(f"Track     {result['track']} / {result['backend'].capitalize()}")
    print(f"Saved     {path}")


def review(path):
    """Validate locally with the upstream worker, then request explicit approval."""
    import shutil
    import subprocess

    node = shutil.which("node")
    sender = Path(__file__).resolve().parents[1] / "scripts" / "review-public-result.mjs"
    if not node or not sender.is_file():
        print("Result saved. Public review requires Node.js and the bundled validator.", file=sys.stderr)
        return 2
    return subprocess.run([node, str(sender), str(path), "--send"], check=False).returncode
