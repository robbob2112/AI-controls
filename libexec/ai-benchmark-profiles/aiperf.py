"""Measure one warm local Ollama endpoint using the installed AIPerf CLI."""
import csv
import json
from pathlib import Path
import os
import pwd
from aiperf_endpoint import endpoint
import signal
import shutil
import subprocess
import sys
import tempfile
from urllib.request import urlopen

TOKENIZERS = {
    "qwen4:35b-a3b": "qwen4",
    "qwen2.5:7b-instruct-q4_K_M": "qwen2.5",
}
ROOT = Path("/opt/hal-aiperf")
PROMPT = "Explain in plain English how a graphics processor helps a language model generate a response."


def run(model, evidence, seconds=0, settings=None, url="http://127.0.0.1:11434", placement=None, tuning=None):
    legacy = "streaming" not in (settings or {})
    settings = {"concurrency":1, "warmup":1 if legacy else 0,
                **({"max_tokens":64} if legacy else {}), **(settings or {})}
    tokenizer_name = TOKENIZERS.get(model, "qwen2.5") if settings.get("tokenizer","auto") == "auto" else "granite4"
    tokenizer = ROOT / "tokenizers" / tokenizer_name
    with tempfile.TemporaryDirectory(prefix="aiperf-") as scratch:
        folder = Path(scratch)
        user = pwd.getpwnam("nobody")
        os.chown(folder, user.pw_uid, user.pw_gid)
        args = [str(ROOT / "bin/aiperf"), "profile", "--model", model,
                "--url", url, "--endpoint-type", "chat",
                "--tokenizer", str(tokenizer),
                "--concurrency", str(settings["concurrency"]),
                "--artifact-dir", "profile", "--ui", "none"]
        if settings.get("workload","fixed") == "fixed":
            (folder / "prompt.jsonl").write_text(json.dumps({"text": PROMPT}) + "\n")
            args.extend(["--input-file","prompt.jsonl","--custom-dataset-type","single_turn","--use-server-token-count"])
        if settings.get("streaming", True):
            args.append("--streaming")
        if "max_tokens" in settings:
            args.extend(["--extra-inputs", "max_tokens:"+str(settings["max_tokens"])])
        for key in ("temperature","seed"):
            if key in (tuning or {}):
                args.extend(["--extra-inputs", f"{key}:{tuning[key]}"])
        if settings["warmup"]:
            args.extend(["--warmup-request-count", str(settings["warmup"])])
        if seconds:
            args.extend(["--benchmark-duration", str(seconds)])
        count = settings.get("request_count", 3 if legacy and not seconds else None)
        if count is not None:
            args.extend(["--request-count", str(count)])
        (evidence / "aiperf-command.json").write_text(json.dumps(args, indent=2))
        with subprocess.Popen(args, cwd=folder, user=user.pw_uid, group=user.pw_gid,
                              extra_groups=[], env={"HOME": scratch, "PATH": "/usr/bin:/bin",
                                                    "HF_HUB_OFFLINE": "1"}) as process:
            offset = completed = 0
            first_start = last_end = None
            while process.poll() is None:
                try:
                    process.wait(timeout=2)
                except subprocess.TimeoutExpired:
                    pass
                records = folder / "profile/profile_export.jsonl"
                if records.is_file():
                    with records.open("rb") as source:
                        source.seek(offset)
                        for line in source:
                            if not line.endswith(b"\n"): break
                            offset = source.tell()
                            meta = json.loads(line).get("metadata", {})
                            if meta.get("benchmark_phase") != "profiling": continue
                            start, end = meta.get("request_start_ns"), meta.get("request_end_ns")
                            if not start or not end: continue
                            first_start = min(first_start or start, start)
                            last_end = max(last_end or end, end)
                            completed += 1
                    if completed:
                        temp = evidence / "aiperf-progress.tmp"
                        temp.write_text(json.dumps({"completed":completed, "start":first_start/1e9,
                                                    "last":last_end/1e9, "target":count}))
                        temp.replace(evidence / "aiperf-progress.json")
            if process.returncode:
                raise subprocess.CalledProcessError(process.returncode,args)
        artifact = folder / "profile/profile_export_aiperf.csv"
        with artifact.open() as source:
            metrics = {row["Metric"]: row["p50"] for row in csv.DictReader(source)}
        rate = float(metrics["E2E Output Token Throughput (tokens/sec/user)"])
        latency = float(metrics["Request Latency (ms)"])
        first = float(metrics["Time to First Token (ms)"]) if settings.get("streaming", True) else None
        shutil.copyfile(artifact, evidence / "aiperf.csv")
        shutil.copyfile(folder / "profile/profile_export_aiperf.json", evidence / "aiperf.json")
    if not placement:
        with urlopen("http://127.0.0.1:11434/api/ps", timeout=5) as response:
            placement = next((m for m in json.load(response)["models"] if m["name"] == model), {})
    export = json.loads((evidence / "aiperf.json").read_text())
    count = int(export["completed_request_count"]["avg"])
    summary = f"Median request {latency:g} ms · {count} completed requests"
    if first is not None:
        summary += f" · Median first token {first:g} ms"
    return {"rows": [{"model": model, "gpu": placement.get("pci","Ollama auto"), "backend": "AIPerf / "+placement.get("backend","Ollama"),
                      "streams": settings["concurrency"], "rate": rate, "settings": summary}],
            "aiperf": {"ttft_ms": first, "request_ms": latency, "output_tokens_per_s": rate,
                       "requested_seconds": seconds or None, "completed_requests": count,
                       "effective_settings": settings,
                       "placement": placement}}


if __name__ == "__main__":
    spec = Path(sys.argv[1])
    output = spec.with_name("results.json")
    try:
        job = json.loads(spec.read_text())
        def interrupted(signum, frame):
            raise KeyboardInterrupt
        signal.signal(signal.SIGTERM, interrupted)
        with endpoint(job) as (url, placement):
            result = run(job["model"], spec.parent, job.get("measurement_seconds", 0),
                         job.get("settings"), url, placement, job.get("tuning"))
    except Exception as error:
        output.write_text(json.dumps({"error": str(error)}))
        raise
    output.write_text(json.dumps(result))
