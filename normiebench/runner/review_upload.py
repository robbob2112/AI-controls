"""Preview and explicitly submit a reviewed telemetry payload."""
import argparse
import hashlib
import json
from pathlib import Path
import sys
import urllib.error
import urllib.parse
import urllib.request


class NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def payload(report):
    if report["status"] == "failed":
        failure = report["failure"]
        return {"type": "crash", "stage": failure["stage"],
                "error_type": failure["type"], "runner": report["runner"]}
    fields = ("score", "basket_seconds", "stable", "prompt_tokens_per_second",
              "generation_tokens_per_second", "scenarios")
    return {"type": "benchmark", "runner": report["runner"], "suite": report["plan"]["suite"],
            "devices": report["plan"]["requested_devices"],
            "scores": {key: report["scores"][key] for key in fields}}


def payload_bytes(report):
    return json.dumps(payload(report), ensure_ascii=True, indent=2, sort_keys=True, allow_nan=False).encode("ascii")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--endpoint", required=True, help="Explicitly selected HTTPS report receiver")
    parser.add_argument("--send", action="store_true")
    args = parser.parse_args()
    destination = urllib.parse.urlsplit(args.endpoint)
    if (destination.scheme != "https" or not destination.hostname or destination.username
            or destination.password or destination.query or destination.fragment):
        parser.error("Use an explicit HTTPS endpoint without credentials, query, or fragment")
    if destination.hostname.lower() == "normiebench.com":
        parser.error("Python-port reports are not yet verified against the public leaderboard contract")
    report = json.loads(args.report.read_text(encoding="utf-8"))
    body = payload_bytes(report)
    fingerprint = hashlib.sha256(body).hexdigest()
    print("Destination", args.endpoint)
    print(body.decode("ascii"))
    print("Payload SHA-256", fingerprint, flush=True)
    if not args.send:
        return 0
    if not sys.stdin.isatty() or input("Type SEND to transmit these exact bytes: ") != "SEND":
        print("No report sent")
        return 2
    request = urllib.request.Request(args.endpoint, body, {"Content-Type": "application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    with opener.open(request, timeout=30) as response:
        print("Receiver status", response.status)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
