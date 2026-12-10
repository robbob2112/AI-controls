"""Summarize outbound Windows connection audits without publishing endpoint details."""

import argparse
from bisect import bisect_right
from contextlib import closing
import ctypes
from datetime import datetime
from ipaddress import IPv6Address, collapse_addresses, ip_address, ip_network
import json
import ntpath
import os
from pathlib import Path
import sqlite3
import subprocess
import tempfile
import time
from xml.etree import ElementTree
from uuid import UUID


EVENTS = "{http://schemas.microsoft.com/win/2004/08/events/event}"
LOCAL = tuple(map(ip_network, (
    "0.0.0.0/8", "10.0.0.0/8", "127.0.0.0/8", "169.254.0.0/16", "172.16.0.0/12",
    "192.168.0.0/16", "224.0.0.0/4", "240.0.0.0/4", "::/128", "::1/128",
    "fc00::/7", "fe80::/10", "ff00::/8",
)))
BATCH = 5000
RETENTION = 30 * 86400
FILTERING_PLATFORM_CONNECTION = UUID("0cce9226-69ae-11d9-bed3-505054503030")


def audit_flags():
    class Guid(ctypes.Structure):
        _fields_ = [("first", ctypes.c_uint32), ("next", ctypes.c_uint16),
                    ("third", ctypes.c_uint16), ("last", ctypes.c_ubyte * 8)]

    class Policy(ctypes.Structure):
        _fields_ = [("subcategory", Guid), ("options", ctypes.c_uint32), ("category", Guid)]

    api = ctypes.WinDLL("advapi32", use_last_error=True)
    lookup = api.AuditQuerySystemPolicy
    lookup.argtypes = (ctypes.POINTER(Guid), ctypes.c_uint32, ctypes.POINTER(ctypes.POINTER(Policy)))
    lookup.restype = ctypes.c_ubyte
    release = api.AuditFree
    release.argtypes = (ctypes.c_void_p,)
    release.restype = None
    result = ctypes.POINTER(Policy)()
    category = Guid.from_buffer_copy(FILTERING_PLATFORM_CONNECTION.bytes_le)
    if not lookup(ctypes.byref(category), 1, ctypes.byref(result)):
        raise ctypes.WinError(ctypes.get_last_error())
    try:
        return result.contents.options & 3
    finally:
        release(result)


class Prefixes:
    def __init__(self, networks):
        self.intervals = {}
        for version in (4, 6):
            ordered = list(collapse_addresses(item for item in networks if item.version == version))
            self.intervals[version] = ([int(item.network_address) for item in ordered],
                                       [int(item.broadcast_address) for item in ordered])

    def contains(self, address):
        starts, ends = self.intervals[address.version]
        number = int(address)
        index = bisect_right(starts, number) - 1
        return index >= 0 and number <= ends[index]


def decode_events(document, local, china):
    for event in ElementTree.fromstring(document).findall(f"{EVENTS}Event"):
        header = event.find(f"{EVENTS}System")
        record = int(header.findtext(f"{EVENTS}EventRecordID"))
        code = header.findtext(f"{EVENTS}EventID")
        fields = {field.get("Name"): field.text or "" for field in event.findall(f".//{EVENTS}Data")}
        try:
            address = ip_address(fields["DestAddress"])
            if isinstance(address, IPv6Address) and address.ipv4_mapped:
                address = address.ipv4_mapped
            stamp = datetime.fromisoformat(header.find(f"{EVENTS}TimeCreated").get("SystemTime")).timestamp()
            port = int(fields["DestPort"])
            protocol = int(fields["Protocol"])
        except (ValueError, KeyError):
            yield record, None
            continue
        if code not in {"5156", "5157"} or fields.get("Direction") != "%%14593" or local.contains(address):
            yield record, None
            continue
        application = ntpath.basename(fields.get("Application", ""))[:200]
        action = "permitted" if code == "5156" else "blocked"
        yield record, (stamp, str(address), port, protocol, application, action, china.contains(address))


def event_query(*options):
    result = subprocess.run(
        ("wevtutil.exe", "qe", "Security", "/f:xml", "/e:Events", "/uni:true", *options),
        capture_output=True, check=True, timeout=45,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return result.stdout.decode("utf-16-le").lstrip("\ufeff").strip() or "<Events/>"


def query(cursor):
    newest = ElementTree.fromstring(event_query("/rd:true", "/c:1"))
    if int(newest.findtext(f".//{EVENTS}EventRecordID", "0")) < cursor:
        cursor = 0
    selector = ("*[System[(EventID=5156 or EventID=5157) "
                f"and EventRecordID>{cursor} and TimeCreated[timediff(@SystemTime) <= 86400000]] "
                "and EventData[Data[@Name='Direction']='%%14593']]")
    return cursor, event_query(f"/q:{selector}", "/rd:false", f"/c:{BATCH}")


def publish(path, state):
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent, delete=False) as output:
        temporary = Path(output.name)
        json.dump(state, output)
    try:
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def collect(database, status, local, china):
    if audit_flags() != 3:
        publish(status, {"active": False, "checked_at": time.time(), "latest": None})
        return
    with closing(sqlite3.connect(database, timeout=15)) as connection, connection:
        connection.execute("""CREATE TABLE IF NOT EXISTS connections (
            record INTEGER, stamp REAL, address TEXT, port INTEGER, protocol INTEGER,
            application TEXT, action TEXT, china INTEGER, PRIMARY KEY (record, stamp))""")
        connection.execute("CREATE TABLE IF NOT EXISTS checkpoint (id INTEGER PRIMARY KEY, record INTEGER)")
        connection.execute("INSERT OR IGNORE INTO checkpoint VALUES (1, 0)")
        connection.commit()
        connection.execute("BEGIN IMMEDIATE")
        cursor = connection.execute("SELECT record FROM checkpoint WHERE id=1").fetchone()[0]
        now = time.time()
        cursor, document = query(cursor)
        records = list(decode_events(document, local, china))
        connection.executemany("INSERT OR IGNORE INTO connections VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                               [(number, *data) for number, data in records if data is not None])
        cursor = max((number for number, _ in records), default=cursor)
        connection.execute("UPDATE checkpoint SET record=? WHERE id=1", (cursor,))
        connection.execute("DELETE FROM connections WHERE stamp < ?", (now - RETENTION,))
        latest = connection.execute("SELECT MAX(stamp) FROM connections").fetchone()[0]
        match = connection.execute(
            "SELECT stamp, action FROM connections WHERE china=1 ORDER BY stamp DESC LIMIT 1"
        ).fetchone()
    publish(status, {"active": True, "checked_at": now, "latest": latest, "backlog": len(records) == BATCH,
                     "latest_china": {"time": match[0], "action": match[1]} if match else None})


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--database", type=Path)
    parser.add_argument("--status", type=Path)
    parser.add_argument("--china-list", type=Path, action="append")
    parser.add_argument("--lan", type=ip_network, action="append", default=[])
    parser.add_argument("--policy-flags", action="store_true")
    options = parser.parse_args()
    if options.policy_flags:
        print(audit_flags())
        return
    if not (options.database and options.status and options.china_list):
        parser.error("Specify the audit database, public status file, and country network list.")
    networks = [ip_network(line) for source in options.china_list
                for line in source.read_text(encoding="utf-8-sig").splitlines() if line.strip()]
    try:
        collect(options.database, options.status, Prefixes((*LOCAL, *options.lan)), Prefixes(networks))
    except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError, ElementTree.ParseError) as error:
        publish(options.status, {"active": None, "checked_at": time.time(), "latest": None})
        parser.error(f"Unable to read Windows connection audits: {error}")


if __name__ == "__main__":
    main()
