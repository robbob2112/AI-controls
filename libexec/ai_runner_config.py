"""Loopback runner endpoints shared by chat and benchmark control."""

from functools import lru_cache
import json
import os
from pathlib import Path
import re


CONFIG = Path(os.environ.get("AI_CONTROLS_RUNNER_CONFIG", "/etc/hal-controls/runners.json"))
GPU_BINDINGS = Path(os.environ.get("AI_CONTROLS_RUNNER_GPUS", "/etc/hal-controls/runner-gpus.json"))
DEFAULT_PORTS = {
    "dashboard": 80,
    "ollama": 11434,
    "native-llama": 11436,
    "littlebit": 11450,
    "gpu-chat-primary": 11444,
    "gpu-chat-secondary": 11446,
    "dual-benchmark": 11445,
    "gpu-benchmark-primary": 11453,
    "gpu-benchmark-secondary": 11454,
}
DEFAULT_GPU_BINDINGS = {
    "gpu-chat-primary": "0000:04:00.0",
    "gpu-chat-secondary": "0000:09:00.0",
}
PCI_ADDRESS = re.compile(r"[0-9a-f]{4}:[0-9a-f]{2}:[0-9a-f]{2}\.[0-7]\Z")
OPTIONAL_RUNNERS = DEFAULT_PORTS.keys() - {"ollama", "dashboard"}


@lru_cache(maxsize=8)
def runner_ports(path=CONFIG):
    """Load validated operator overrides, keeping the bundled ports as defaults."""
    try:
        configured = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        configured = {}
    if not isinstance(configured, dict) or configured.keys() - DEFAULT_PORTS.keys():
        raise ValueError("runners.json must map known runner IDs to loopback ports")
    for runner, port in configured.items():
        if port is None and runner in OPTIONAL_RUNNERS:
            continue
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError(f"Invalid loopback port for {runner}")
    return DEFAULT_PORTS | configured


def runner_port(runner):
    return runner_ports()[runner]


@lru_cache(maxsize=8)
def runner_gpus(path=GPU_BINDINGS):
    """Return the PCI slot configured for each GPU-pinned chat runner."""
    try:
        configured = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        configured = {}
    if not isinstance(configured, dict) or configured.keys() - DEFAULT_GPU_BINDINGS.keys():
        raise ValueError("runner-gpus.json must map known GPU runner IDs to PCI addresses")
    for runner, address in configured.items():
        if not isinstance(address, str) or not PCI_ADDRESS.fullmatch(address):
            raise ValueError(f"Invalid PCI address for {runner}")
    return DEFAULT_GPU_BINDINGS | configured
