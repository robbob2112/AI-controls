"""Serve the shared model-management page using Windows catalog operations."""

import json
from pathlib import Path
from urllib.parse import urlsplit

import model_catalog


SHARE = Path(__file__).resolve().parents[1] / "share"
ASSETS = {
    "/llama/model-control": ("ai-model-control.html", "text/html; charset=utf-8"),
    "/llama/model-control.js": ("ai-model-control.js", "text/javascript; charset=utf-8"),
}
API = "/llama/benchmark-control/api"


def state(runtime, benchmarks, downloads):
    pull = downloads.state()
    if downloads.busy() and pull["status"] in ("complete", "failed"):
        pull["status"] = "registering"
    elif pull["status"] == "complete":
        pull["status"] = "success"
    with benchmarks.lock:
        running = [benchmarks.current.copy()] if benchmarks.current.get("status") == "running" else []
    return {"models": runtime.chat_models(), "running": running, "pull": pull, "editable": True}


def operation(runtime, benchmarks, downloads, data):
    op = data.get("op")
    if op == "state":
        return state(runtime, benchmarks, downloads)
    if op == "model-search":
        return model_catalog.search(data, benchmarks.gpu_weight_limit)
    if op == "model-card":
        return model_catalog.card(data)
    if op == "pull":
        chosen = data.get("selections")
        if (not isinstance(chosen, list) or any(not isinstance(item, dict) for item in chosen)
                or [item.get("model") for item in chosen] != data.get("models")):
            raise ValueError("Review the catalog variants before downloading")
        with benchmarks.lock:
            if benchmarks.current.get("status") == "running":
                raise ValueError("Wait for the active benchmark to finish")
        return downloads.start_batch(chosen, benchmarks.gpu_weight_limit)
    if op == "model-delete":
        names = data.get("models")
        if (data.get("confirmed") is not True or not isinstance(names, list)
                or not 1 <= len(names) <= 12 or not all(isinstance(name, str) for name in names)):
            raise ValueError("Confirm the models you want to remove")
        with benchmarks.lock:
            if benchmarks.current.get("status") == "running" or downloads.busy():
                raise ValueError("Wait for the active benchmark or download to finish")
            results = []
            for name in dict.fromkeys(names):
                try:
                    model_catalog.remove(name)
                    results.append({"model": name, "status": "deleted"})
                except (OSError, ValueError) as error:
                    results.append({"model": name, "status": "failed", "error": str(error)})
        return {"results": results}
    raise ValueError("This Windows preview does not use that benchmark operation")


def dispatch(handler):
    runtime = getattr(handler.server, "shared_chat", None)
    if runtime is None or not handler.shared_chat_client():
        return False
    path = urlsplit(handler.path).path
    if handler.command == "GET" and path in ASSETS:
        name, media_type = ASSETS[path]
        view = (SHARE / name).read_text(encoding="utf-8")
        if name.endswith(".js"):
            view = view.replace("Delete these models from HAL?", "Delete these models from this host?")
        else:
            view = view.replace("http://192.0.2.10/", "/status")
        runtime.send(handler, view, media_type)
        return True
    if path != API:
        return False
    benchmarks = handler.server.benchmarks
    downloads = handler.server.downloads
    try:
        if handler.command == "GET":
            response = state(runtime.ai_chat_runtime, benchmarks, downloads)
        else:
            size = int(handler.headers.get("Content-Length", 0))
            if not 0 < size <= 65536:
                raise ValueError("Request too large")
            body = json.loads(handler.rfile.read(size))
            if not isinstance(body, dict):
                raise ValueError("Provide a JSON object")
            response = operation(runtime.ai_chat_runtime, benchmarks, downloads, body)
        handler.reply(200, {"ok": True, **response})
    except (ValueError, OSError) as error:
        handler.reply(400, {"ok": False, "error": str(error)})
    return True
