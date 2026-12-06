"""Prepare a Vulkan reference result for offline validation and explicit review."""
import argparse
import json
import os
from pathlib import Path
import re
import time

from normiebench import PROFILE, digest, execute, hardware_summary, measured_args, model_identity, save, scores

from result_document import choose_mode, document, encode, print_result, review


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
    listing = probe.stdout + "\n" + probe.stderr
    devices = re.findall(r"^\s*(Vulkan\d+):", listing, re.MULTILINE)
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
    local["gpu"] = args.gpu_name
    memory = re.search(r"^\s*Vulkan0:.*\((\d+) MiB, \d+ MiB free\)", listing, re.MULTILINE)
    if memory:
        local["gpu_memory_bytes"] = int(memory[1]) * 1024**2
    return document(
        PROFILE, workloads, result, model_files, local,
        {"setup_ms": int((setup-started)*1000), "download_ms": 0,
         "warmup_ms": int((warmed-setup)*1000), "benchmark_ms": int((finished-warmed)*1000),
         "benchmark_attempts": attempt, "total_ms": int((finished-started)*1000)},
        backend="vulkan", devices=[args.gpu_index], machine_id=args.machine_id,
        comparable=True, created_at=int(time.time()),
    )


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
    parser.add_argument("--output", type=Path)
    parser.add_argument("--cache-dir", type=Path, default=Path("normiebench-reports"))
    parser.add_argument("--mode", choices=("local", "submit"))
    parser.add_argument("--no-submit", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    if not re.fullmatch(r"nb-[A-Za-z0-9_-]{8,40}", args.machine_id) or not 1 <= args.threads <= 2048:
        parser.error("Use a valid private machine pseudonym and thread count")
    mode = choose_mode("local" if args.no_submit else args.mode)
    if args.output is not None and args.output.exists():
        parser.error("Choose a new output file")
    result = prepare(args)
    body = encode(result)
    if args.output is None:
        path = save(args.cache_dir, result, "last-result.json")
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        descriptor = os.open(args.output, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        with os.fdopen(descriptor, "wb") as output:
            output.write(body)
        path = args.output
    print_result(result, path)
    if args.json:
        print(body.decode("utf-8"))
    return review(path) if mode == "submit" else 0


if __name__ == "__main__":
    raise SystemExit(main())
