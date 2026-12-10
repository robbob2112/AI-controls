"""Request an operation from the platform's existing workspace broker."""

import json
import os
import re
import socket
import subprocess


SOCKET = "/run/hal-studio/worker.sock"
MAX_RESPONSE = 2_000_000


def validate_distribution(distribution):
    if not re.fullmatch(r"[A-Za-z0-9_.-]{1,80}", distribution) or distribution.startswith("-"):
        raise ValueError("The WSL workspace distribution name is invalid")


def request(data, timeout=600):
    payload = json.dumps(data).encode("utf-8") + b"\n"
    distribution = os.environ.get("AI_CONTROLS_STUDIO_WSL")
    if distribution:
        validate_distribution(distribution)
        try:
            result = subprocess.run(
                ["wsl.exe", "--distribution", distribution, "--user", "hal-gateway", "--exec",
                 "/usr/bin/python3", "/usr/local/libexec/ai-studio-relay.py", str(int(timeout))],
                input=payload,
                capture_output=True,
                timeout=timeout + 4,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except subprocess.TimeoutExpired as error:
            raise TimeoutError("The WSL workspace broker timed out") from error
        if result.returncode:
            diagnostic = result.stderr.decode("utf-8", errors="replace").replace("\x00", "").strip()
            raise OSError("The WSL workspace broker is unavailable" + (": " + diagnostic[:240] if diagnostic else "."))
        response = result.stdout
    else:
        with socket.socket(socket.AF_UNIX) as connection:
            connection.settimeout(timeout)
            connection.connect(SOCKET)
            connection.sendall(payload)
            with connection.makefile("rb") as stream:
                response = stream.readline(MAX_RESPONSE + 1)
    if not response.endswith(b"\n") or len(response) > MAX_RESPONSE:
        raise ValueError("The workspace broker returned an invalid response")
    return json.loads(response)
