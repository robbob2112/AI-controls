"""Relay one standard workspace-broker request over WSL's local socket."""

import socket
import sys


MAX_FRAME = 2_000_000
deadline = int(sys.argv[1]) if len(sys.argv) == 2 else 600
payload = sys.stdin.buffer.readline(MAX_FRAME + 1)
if not 1 <= deadline <= 600 or len(payload) > MAX_FRAME or not payload.endswith(b"\n"):
    raise ValueError("Invalid workspace request")
with socket.socket(socket.AF_UNIX) as connection:
    connection.settimeout(deadline)
    connection.connect("/run/hal-studio/worker.sock")
    connection.sendall(payload)
    with connection.makefile("rb") as stream:
        response = stream.readline(MAX_FRAME + 1)
if len(response) > MAX_FRAME or not response.endswith(b"\n"):
    raise ValueError("Invalid workspace response")
sys.stdout.buffer.write(response)
