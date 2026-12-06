"""Bridge a reviewed local benchmark to HAL's durable queue."""
import importlib.util
import json
from pathlib import Path
import re
import signal
import sys


def validate_job(spec, common):
    if set(spec) - common - {"profile", "model", "gpu", "request", "timeout_seconds"}:
        raise ValueError("Unknown local benchmark queue settings")
    request = spec.get("request")
    if (not isinstance(request, dict) or request.get("model") != spec.get("model")
            or request.get("op") not in {"normiebench-run", "normiebench-standard-run", "normiebench-optimize-run"}
            or (request.get("op") == "normiebench-optimize-run"
                and not re.fullmatch("[0-9a-f]{32}", str(request.get("sweep_id", ""))))
            or not re.fullmatch("[0-9a-f]{64}", str(request.get("fingerprint", "")))
            or spec.get("gpu") not in {"cpu", "b65", "b65-1", "both"}
            or spec.get("timeout_seconds") not in {7200, 21600}):
        raise ValueError("Invalid reviewed benchmark queue settings")


def interrupted(signum, frame):
    raise KeyboardInterrupt


def main(effective):
    sys.path.insert(0, "/usr/local/libexec")
    from normiebench_control import dispatch, QueuedBenchmarkFailure, REPORTS

    loader = importlib.util.spec_from_file_location("queue_controller", "/usr/local/libexec/ai-benchmark-control.py")
    controller = importlib.util.module_from_spec(loader)
    loader.loader.exec_module(controller)
    spec = json.loads(effective.read_text(encoding="utf-8"))
    controller.worker.validate(spec)
    request = spec["request"]
    signal.signal(signal.SIGTERM, interrupted)
    output = effective.with_name("results.json")
    failure = None
    try:
        result = dispatch(request, controller, queue_worker=True)
    except QueuedBenchmarkFailure as error:
        result = {"reports":error.reports}
        failure = str(error)
    except (Exception, KeyboardInterrupt) as error:
        output.write_text(json.dumps({"error":str(error) or "Benchmark interrupted"}), encoding="utf-8")
        return 1
    rows = []
    for name in result["reports"]:
        report = json.loads((REPORTS / name).read_text(encoding="utf-8"))
        devices = report.get("plan", {}).get("requested_devices", [])
        backend = request.get("backend") or (devices[0].rstrip("0123456789").lower() if devices else "")
        row = {"model":request["model"], "gpu":spec["gpu"], "backend":backend,
               "streams":1, "rate":report.get("scores", {}).get("generation_tokens_per_second"),
               "settings":spec["label"], "report_url":"/llama/benchmark-results#"+name}
        rows.append(row)
    summary = {"rows":rows,"local_reports":result["reports"]}
    if failure:
        summary["error"] = failure
    output.write_text(json.dumps(summary), encoding="utf-8")
    return 1 if failure else 0


if __name__ == "__main__":
    raise SystemExit(main(Path(sys.argv[1])))
