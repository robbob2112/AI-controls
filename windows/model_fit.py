"""Estimate weight placement using detected memory and explicitly registered split models."""

import json
from pathlib import Path
import re


def capacity(available):
    return int(available * 0.9) if available else 0


def published_bytes(item):
    size = item.get("bytes")
    if type(size) is int and size > 0:
        return size
    match = re.search(r"(\d+(?:\.\d+)?)\s*(KiB|MiB|GiB|TiB|KB|MB|GB|TB)\b", item.get("specs") or "", re.I)
    if not match:
        return None
    value, unit = match.groups()
    powers = {"k": 1, "m": 2, "g": 3, "t": 4}
    return int(float(value) * (1024 if "i" in unit.lower() else 1000) ** powers[unit[0].lower()])


def weights_bytes(path):
    shard = re.fullmatch(r"(.+)-00001-of-(\d{5})\.gguf", path.name, re.I)
    if not shard:
        return path.stat().st_size
    prefix, count = shard.groups()
    if not 1 <= int(count) <= 256:
        return 0
    try:
        return sum(path.with_name(f"{prefix}-{index:05}-of-{count}.gguf").stat().st_size
                   for index in range(1, int(count) + 1))
    except OSError:
        return 0


def split_inventory(registry, gpu_limit, system_free):
    if not registry or not gpu_limit or not system_free:
        return []
    entries = json.loads(registry.read_text(encoding="utf-8-sig"))
    matches = []
    for entry in entries:
        label = entry.get("name")
        if not isinstance(label, str) or not label.strip():
            continue
        counts = {}
        for key in ("gpu_weights", "cpu_tables"):
            counts[key] = 0
            for path in map(Path, entry.get(key, [])):
                try:
                    with path.open("rb") as stream:
                        if stream.read(4) != b"GGUF":
                            break
                    counts[key] += path.stat().st_size
                except OSError:
                    break
            else:
                continue
            counts[key] = 0
        gpu, cpu = counts["gpu_weights"], counts["cpu_tables"]
        if 0 < gpu <= gpu_limit and 0 < cpu <= capacity(system_free):
            matches.append({"name": label, "gpu_bytes": gpu, "cpu_bytes": cpu, "source": "Native llama.cpp"})
    return matches
