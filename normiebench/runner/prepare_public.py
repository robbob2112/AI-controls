"""Prepare a Vulkan reference result for offline validation and explicit review."""
import argparse
import json
import os
from pathlib import Path
import re
import time

from normiebench import PROFILE, digest, execute, hardware_summary, measured_args, model_identity, scores

API_VERSION = "7.0.0-alpha.1"


def prepare(args):
    started = time.monotonic()
    model_files = model_identity(args.model)
    if model_files != PROFILE["model"]["files"]:
        raise ValueError("Public results require both exact reference GGUF shards")
    engine = args.engine.resolve(strict=True)
    engine_sha = digest(engine)
    if engine_sha != args.engine_sha256:
        raise ValueError("Engine SHA-256 differs from the approved source build")
    libraries = [str(engine.parent)]
    environment = {"GGML_VK_VISIBLE_DEVICES":str(args.gpu_index)}
    probe = execute([str(engine), "--list-devices"], 30, libraries, environment)
    devices = re.findall(r"^\s*(Vulkan\d+):", probe.stdout + "\n" + probe.stderr, re.MULTILINE)
    if devices != ["Vulkan0"]:
        raise ValueError("The engine did not expose exactly one selected Vulkan device")
    common = [str(engine), "--offline", "-m", str(args.model.resolve()),
              "-ngl", "99", "-t", str(args.threads), "-b", "512", "-ub", "512",
              "-ctk", "f16", "-ctv", "f16", "-fa", args.flash, "-lm", "mmap", "-o", "json"]
    setup = time.monotonic()
    execute(common + ["-p","0","-n","32","-pg","4096,128","-r","1"], 1200, libraries, environment)
    warmed = time.monotonic()
    for attempt in (1, 2):
        measured = execute(common + measured_args(), 1800, libraries, environment)
        workloads = json.loads(measured.stdout)
        result = scores(workloads, accelerated=True)
        if result["stable"]:
            break
    finished = time.monotonic()
    reference = PROFILE["engine"]
    first = workloads[0]
    if any(row.get("build_commit") != reference["commit"][:9]
           or row.get("build_number") != int(reference["release"][1:]) for row in workloads):
        raise ValueError("The measured engine does not identify as the profile build")
    local = hardware_summary()
    if not local.get("cpu"):
        raise ValueError("The public schema requires a CPU name")
    hardware = {"cpu":local["cpu"], "os":local["os"], "arch":local["arch"],
                "gpu":args.gpu_name, "power_source":"unknown"}
    if local.get("memory_kib"):
        hardware["ram_bytes"] = local["memory_kib"] * 1024
    if local.get("physical_cores"):
        hardware["physical_cores"] = local["physical_cores"]
    if local.get("logical_cpus"):
        hardware["logical_cpus"] = local["logical_cpus"]
    return {
        "schema_version":6, "benchmark_profile":PROFILE["profile_id"], "benchmark_version":API_VERSION,
        "runner_implementation":"NormieBench Python source-build adapter", "requested_device":"gpu",
        "backend":"vulkan", "track":"gpu", "gpu_index":args.gpu_index,
        "machine_id":args.machine_id, "created_at_unix":int(time.time()), "comparable":True,
        "execution":{"mode":"single-device", "device_count":1, "device_indices":[args.gpu_index],
                     "split_mode":first["split_mode"], "tensor_split":first["tensor_split"],
                     "flash_attention":bool(first["flash_attn"]), "gpu_layers":first["n_gpu_layers"],
                     "threads":first["n_threads"]},
        "hardware":hardware,
        "software":{"runner_version":API_VERSION, "llama_cpp_tag":reference["release"],
                    "build_commit":first["build_commit"], "build_number":first["build_number"],
                    "model_revision":PROFILE["model"]["revision"], "model_sha256":model_files[0]["sha256"],
                    "model_files":model_files},
        "scores":result,
        "workloads":[{key:value for key,value in row.items() if key in PUBLIC_ROW_FIELDS} for row in workloads],
        "timings":{"setup_ms":int((setup-started)*1000), "download_ms":0,
                   "warmup_ms":int((warmed-setup)*1000),
                   "benchmark_ms":int((finished-warmed)*1000), "benchmark_attempts":attempt,
                   "total_ms":int((finished-started)*1000)},
    }


PUBLIC_ROW_FIELDS = frozenset("""
build_commit build_number backends model_type model_size model_n_params n_batch n_ubatch n_threads
n_gpu_layers n_cpu_moe type_k type_v no_kv_offload flash_attn split_mode main_gpu devices load_mode
tensor_split tensor_buft_overrides embeddings no_op_offload no_host n_prompt n_gen n_depth avg_ns
avg_ts samples_ns samples_ts
""".split())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--engine", type=Path, required=True)
    parser.add_argument("--engine-sha256", required=True)
    parser.add_argument("--model", type=Path, required=True)
    parser.add_argument("--gpu-index", type=int, choices=range(65), required=True)
    parser.add_argument("--gpu-name", required=True, help="Verified name of the selected physical device")
    parser.add_argument("--threads", type=int, required=True)
    parser.add_argument("--flash", choices=("on","off"), default="off")
    parser.add_argument("--machine-id", required=True, help="Private pseudonym beginning with nb-")
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if not re.fullmatch(r"nb-[A-Za-z0-9_-]{8,40}", args.machine_id) or not 1 <= args.threads <= 2048:
        parser.error("Use a valid private machine pseudonym and thread count")
    if args.output.exists():
        parser.error("Choose a new output file")
    result = prepare(args)
    descriptor = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    with os.fdopen(descriptor,"w",encoding="ascii",newline="\n") as output:
        json.dump(result, output, indent=2, ensure_ascii=True, allow_nan=False)
    print(args.output)


if __name__ == "__main__":
    main()
