"""Discover local GGUFs and Ollama text-model weights without network access."""
import json
import os
from pathlib import Path
import re


def compatible(path):
    try:
        with path.open("rb") as stream:
            return stream.read(4) == b"GGUF"
    except OSError:
        return False


def installed(extra_directories=()):
    home = Path.home()
    gguf_roots = [home / ".lmstudio/models", home / ".cache/lm-studio/models",
                  *extra_directories]
    models = {}
    for root in gguf_roots:
        if not root.is_dir():
            continue
        for path in sorted(root.rglob("*.gguf")):
            shard = re.search(r"-(\d{5})-of-\d{5}\.gguf$", path.name, re.I)
            if (not shard or shard[1] == "00001") and compatible(path):
                resolved = path.resolve()
                models[str(resolved)] = resolved
    off_path = os.environ.get("OLLAMA_MODELS")
    ollama = Path(off_path) if off_path else home / ".ollama/models"
    manifests = ollama / "manifests"
    for manifest in sorted(manifests.glob("*/*/*/*")):
        try:
            if not manifest.is_file() or manifest.stat().st_size > 65536:
                continue
            layers = json.loads(manifest.read_text(encoding="utf-8"))["layers"]
            weights = [layer["digest"] for layer in layers
                       if layer["mediaType"] == "application/vnd.ollama.image.model"]
            if len(weights) != 1 or not re.fullmatch(r"sha256:[0-9a-f]{64}", weights[0]):
                continue
            path = ollama / "blobs" / weights[0].replace(":", "-", 1)
            if compatible(path):
                _, namespace, name, tag = manifest.relative_to(manifests).parts
                prefix = "" if namespace == "library" else namespace + "/"
                models[f"ollama:{prefix}{name}:{tag}"] = path
        except (OSError, KeyError, ValueError, TypeError):
            continue
    return models
