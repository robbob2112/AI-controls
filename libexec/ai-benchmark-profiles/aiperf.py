"""Measure one warm local Ollama endpoint using the installed AIPerf CLI."""
import csv
import json
from pathlib import Path
import os
import pwd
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


def run(model, evidence):
    tokenizer = ROOT / "tokenizers" / TOKENIZERS[model]
    with tempfile.TemporaryDirectory(prefix="aiperf-") as scratch:
        folder = Path(scratch)
        user = pwd.getpwnam("nobody")
        os.chown(folder, user.pw_uid, user.pw_gid)
        (folder / "prompt.jsonl").write_text(json.dumps({"text": PROMPT}) + "\n")
        args = [str(ROOT / "bin/aiperf"), "profile", "--model", model,
                "--url", "http://127.0.0.1:11434", "--endpoint-type", "chat",
                "--streaming", "--use-server-token-count", "--tokenizer", str(tokenizer),
                "--input-file", "prompt.jsonl", "--custom-dataset-type", "single_turn",
                "--extra-inputs", "max_tokens:64", "--request-count", "3",
                "--warmup-request-count", "1", "--concurrency", "1",
                "--artifact-dir", "profile", "--ui", "none"]
        subprocess.run(args, cwd=folder, user=user.pw_uid, group=user.pw_gid,
                       extra_groups=[], env={"HOME": scratch, "PATH": "/usr/bin:/bin",
                                             "HF_HUB_OFFLINE": "1"}, check=True)
        artifact = folder / "profile/profile_export_aiperf.csv"
        with artifact.open() as source:
            metrics = {row["Metric"]: row["p50"] for row in csv.DictReader(source)}
        rate = float(metrics["E2E Output Token Throughput (tokens/sec/user)"])
        latency = float(metrics["Request Latency (ms)"])
        first = float(metrics["Time to First Token (ms)"])
        shutil.copyfile(artifact, evidence / "aiperf.csv")
        shutil.copyfile(folder / "profile/profile_export_aiperf.json", evidence / "aiperf.json")
    with urlopen("http://127.0.0.1:11434/api/ps", timeout=5) as response:
        placement = next((m for m in json.load(response)["models"] if m["name"] == model), {})
    settings = f"Median first token {first:g} ms · request {latency:g} ms · 3 requests, 64-token cap"
    return {"rows": [{"model": model, "gpu": "Ollama auto", "backend": "AIPerf",
                      "streams": 1, "rate": rate, "settings": settings}],
            "aiperf": {"ttft_ms": first, "request_ms": latency, "output_tokens_per_s": rate,
                       "placement": placement}}


if __name__ == "__main__":
    spec = Path(sys.argv[1])
    output = spec.with_name("results.json")
    try:
        result = run(json.loads(spec.read_text())["model"], spec.parent)
    except Exception as error:
        output.write_text(json.dumps({"error": str(error)}))
        raise
    output.write_text(json.dumps(result))
