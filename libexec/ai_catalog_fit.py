"""Filter local catalog results by installed GPU memory and supported split layouts."""

from fnmatch import fnmatchcase
import re


def catalog_query(query):
    if not isinstance(query, str) or len(query) > 100:
        raise ValueError("Invalid catalog search")
    if not any(char in query for char in "*?"):
        return query, None
    pattern = "".join({"[": "[[]", "]": "[]]"}.get(char, char) for char in query.casefold())
    return max(re.split(r"[*?]+", query), key=len).strip(), pattern


def fit_limits(devices):
    capacities = [int(device["vram_bytes"] * 0.9) for device in devices
                  if type(device.get("vram_bytes")) is int and device["vram_bytes"] > 0]
    vulkan = sorted((int(device["vram_bytes"] * 0.9) for device in devices
                     if "vulkan" in device.get("engine_ids", {})
                     and type(device.get("vram_bytes")) is int and device["vram_bytes"] > 0), reverse=True)
    return max(capacities, default=0), sum(vulkan[:2]) if len(vulkan) >= 2 else 0


def weight_bytes(item):
    size = item.get("bytes")
    if type(size) is int and size > 0:
        return size
    value = re.search(r"(\d+(?:\.\d+)?)\s*(KiB|MiB|GiB|TiB|KB|MB|GB|TB)\b", item.get("specs") or "", re.I)
    if not value:
        return None
    amount, unit = value.groups()
    return int(float(amount) * (1024 if "i" in unit.lower() else 1000)
               ** {"k": 1, "m": 2, "g": 3, "t": 4}[unit[0].lower()])


def filter_models(items, pattern, fit_only, devices):
    single, split = fit_limits(devices)
    results, hidden = [], 0
    for item in items:
        if pattern and not fnmatchcase(item["name"].casefold(), pattern):
            continue
        if item.get("family") is True:
            results.append(item)
            continue
        size = weight_bytes(item)
        placement = ("single" if size and size <= single else "vulkan-split" if size and size <= split
                     else "too-large" if size and single else "unknown")
        if fit_only and placement in {"too-large", "unknown"}:
            hidden += 1
        else:
            results.append({**item, "fit": placement})
    return {"matches": results, "hidden": hidden, "single_gpu_bytes": single, "split_bytes": split}
