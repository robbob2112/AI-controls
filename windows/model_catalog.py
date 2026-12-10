"""Portable adapters for the shared public model catalogs and local Ollama."""

import json
import os
from fnmatch import fnmatchcase
from pathlib import Path
import re
import sys
from threading import Lock, Thread
from urllib.error import URLError

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "libexec"))
import ai_external_models as external
import ai_remote_models as remote
import model_fit

from local_controls import ollama, ollama_open


def search(data, gpu_limit=0):
    source = data.get("source")
    term = data.get("query", "")
    family = data.get("family", "")
    fit_only = data.get("fit_only", True)
    if (not isinstance(source, str) or source not in {"ollama", "hf", *external.SOURCES}
            or not isinstance(term, str) or len(term) > 100
            or not isinstance(family, str) or len(family) > 200 or type(fit_only) is not bool):
        raise ValueError("Select an available catalog and enter a valid search")
    pattern = None
    if not family and any(char in term for char in "*?"):
        literals = re.split(r"[*?]+", term)
        pattern = "".join({"[": "[[]", "]": "[]]"}.get(char, char) for char in term.casefold())
        term = max(literals, key=len).strip()
    try:
        if source in external.SOURCES:
            matches = external.lookup(source, term, family, remote.model_purpose)
        else:
            matches = remote.lookup({"source": source, "query": term, "family": family})
    except (OSError, URLError, KeyError, TypeError) as exc:
        raise ValueError("The selected model catalog is temporarily unavailable") from exc
    if pattern:
        matches = [item for item in matches if fnmatchcase(item["name"].casefold(), pattern)]
    skipped = 0
    fits = []
    for item in matches:
        if item.get("family") is True:
            fits.append(item)
            continue
        size = model_fit.published_bytes(item)
        fits_gpu = size <= gpu_limit if size and gpu_limit else None
        if fits_gpu or not fit_only:
            placement = "single" if fits_gpu else "too-large" if fits_gpu is False else "unknown"
            fits.append({**item, "bytes": size, "fits_gpu": fits_gpu, "fit": placement,
                         "selection": {"source": source, "family": family, "model": item["name"]}})
        else:
            skipped += 1
    return {"matches": fits, "hidden": skipped, "gpu_weight_limit": gpu_limit}


def card(data):
    source = data.get("source")
    family = data.get("family")
    if not isinstance(source, str) or not isinstance(family, str) or len(family) > 200:
        raise ValueError("Choose a model family")
    try:
        return {"description": external.card(source, family) if source in external.SOURCES else remote.model_card(data)}
    except (OSError, KeyError, TypeError) as exc:
        raise ValueError("The publisher description is unavailable") from exc


class Downloads:
    def __init__(self):
        self.lock = Lock()
        self.current = {"status": "idle"}
        self.batch_active = False

    def state(self):
        with self.lock:
            return self.current.copy()

    def busy(self):
        with self.lock:
            return self.batch_active

    def update(self, status, completed=0, total=0, **details):
        with self.lock:
            self.current.update(status=status, completed=completed, total=total, **details)

    def start(self, data, gpu_limit):
        return self.start_batch([data], gpu_limit)

    def start_batch(self, selections, gpu_limit):
        if not isinstance(selections, list) or not 1 <= len(selections) <= 12:
            raise ValueError("Select one to twelve catalog models")
        if any(not isinstance(data, dict) for data in selections):
            raise ValueError("Choose models from the catalog")
        requests = [self.verify_selection(data, gpu_limit) for data in selections]
        if len({name for _, _, name in requests}) != len(requests):
            raise ValueError("Select each model only once")
        with self.lock:
            if self.batch_active:
                raise ValueError("A model download is already active")
            self.batch_active = True
            self.current = {"status": "queued", "model": requests[0][2], "count": len(requests)}
        Thread(target=self.download_batch, args=(requests,), daemon=True).start()
        return {"started": True, "message": "Model download requested"}

    @staticmethod
    def verify_selection(data, gpu_limit):
        source = data.get("source")
        name = data.get("model")
        family = data.get("family")
        if not isinstance(name, str) or not isinstance(family, str):
            raise ValueError("Choose a catalog model variant first")
        allowed = search({"source": source, "family": family, "fit_only": False}, gpu_limit)["matches"]
        if not any(not item.get("family") and item["name"] == name for item in allowed):
            raise ValueError("Choose a model variant from the specified catalog")
        return source, family, name

    def download_batch(self, requests):
        outcomes = []
        for index, (source, family, model) in enumerate(requests, 1):
            with self.lock:
                self.current = {"status": "queued", "model": model, "index": index,
                                "count": len(requests), "results": list(outcomes)}
            self.download(source, family, model)
            result = self.state()
            outcomes.append({"model": model, "status": result["status"], "error": result.get("error")})
        with self.lock:
            self.current.update(status="failed" if any(item["status"] == "failed" for item in outcomes)
                                else "complete", results=outcomes)
            self.batch_active = False

    def download(self, source, family, name):
        try:
            if source in external.SOURCES:
                store = Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama" / "models")
                external.install(source, family, name, store, ollama_open, self.update, port=11434)
            else:
                with ollama_open(11434, "/api/pull", {"model": name, "stream": True}, timeout=120) as response:
                    totals = {}
                    for line in response:
                        status = json.loads(line)
                        if status.get("error"):
                            raise RuntimeError(status["error"])
                        if status.get("status") == "success":
                            break
                        if status.get("digest") and status.get("total"):
                            totals[status["digest"]] = (status.get("completed", 0), status["total"])
                        self.update("downloading", sum(pair[0] for pair in totals.values()),
                                    sum(pair[1] for pair in totals.values()))
                    else:
                        raise RuntimeError("Ollama ended the download without confirming success")
            self.update("complete")
        except (OSError, ValueError, RuntimeError, KeyError, TypeError) as exc:
            self.update("failed", error=str(exc))


def remove(name):
    if name not in {item["name"] for item in ollama("tags").get("models", [])}:
        raise ValueError("Choose an installed Ollama model")
    with ollama_open(11434, "/api/delete", {"model": name}, method="DELETE") as response:
        response.read()
    return {"removed": True}
