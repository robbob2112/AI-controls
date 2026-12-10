"""Run explicit portable-chat web requests under the conversation's access rules."""

from functools import lru_cache
from ipaddress import ip_address, ip_network
from pathlib import Path
import sys
import time

from cuda_benchmark import save

sys.path.append(str(Path(__file__).resolve().parents[1] / "libexec"))
import ai_permissions
import ai_public_web


@lru_cache(maxsize=4)
def parse_prefix_file(path, version, modified):
    if path.stat().st_size > 512_000:
        raise ValueError("The mainland China address list is too large")
    try:
        prefixes = tuple(ip_network(line.strip()) for line in path.read_text(encoding="ascii").splitlines() if line.strip())
    except ValueError as error:
        raise ValueError("The mainland China address list is invalid") from error
    if not prefixes or any(prefix.version != version or not prefix.is_global
                           or prefix.prefixlen < (8 if version == 4 else 16) for prefix in prefixes):
        raise ValueError("The mainland China address list is invalid")
    return prefixes


def prefixes(folder):
    networks = {}
    for version in (4, 6):
        path = folder / f"cn-v{version}.txt"
        try:
            networks[version] = parse_prefix_file(path, version, path.stat().st_mtime_ns)
        except FileNotFoundError as error:
            raise ValueError("Install both country address lists before enabling chat Internet access") from error
    return networks


def lookup(data, folder):
    action = data.get("action")
    tool = {"search": ai_public_web.search, "read": ai_public_web.fetch}.get(action) if isinstance(action, str) else None
    if tool is None:
        raise ValueError("Use /search or /read for a public web request")
    value = data.get("text")
    if not isinstance(value, str):
        raise ValueError("Enter a search query or public URL")
    access = ai_permissions.normalize(data.get("permissions"), default=ai_permissions.DEFAULT)
    ai_permissions.require("search_web" if action == "search" else "fetch_public_page", access)
    network = prefixes(folder)

    def check(ip):
        address = ip_address(ip)
        if address.version == 6 and address.ipv4_mapped:
            address = address.ipv4_mapped
        if any(address in prefix for prefix in network[address.version]):
            save(folder, {"time": time.time(), "direction": "Outbound"}, "cn-tripwire-chat.json")
            raise ValueError("The destination is blocked by the mainland China address policy")

    return tool(value, access, address_check=check)
