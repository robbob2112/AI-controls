"""Explicitly send the exact bytes of a locally reviewed public result."""
import hashlib
import json
import os
import re
import tempfile
import urllib.error
import urllib.request

from review_upload import NoRedirect

ENDPOINT = "https://normiebench.com/results"


def reviewed_payload(report, path):
    submission = path.with_suffix(".submission.json")
    if submission.resolve(strict=True) != submission or submission.stat().st_size > 100_000:
        raise ValueError("Invalid public payload file")
    body = submission.read_bytes()
    digest = hashlib.sha256(body).hexdigest()
    if digest != report.get("public_payload_sha256"):
        raise ValueError("The public payload differs from the reviewed file")
    return body, digest


def submit(report, path, approval, approved_digest):
    body, digest = reviewed_payload(report, path)
    if approval != "SEND" or approved_digest != digest:
        raise ValueError("Review the exact public payload and type SEND")
    receipt = path.with_suffix(".submission-receipt.json")
    pending = {"message":"A submission was attempted. Check the public leaderboard for the result."}
    try:
        descriptor = os.open(receipt, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        try:
            return json.loads(receipt.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return pending
    with os.fdopen(descriptor, "w", encoding="utf-8") as output:
        json.dump(pending, output)
        output.flush()
        os.fsync(output.fileno())
    result = send(body, pending)
    with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=receipt.parent,
                                     prefix=".submission-receipt-", delete=False) as output:
        json.dump(result, output)
    os.replace(output.name, receipt)
    return result


def send(body, pending):
    request = urllib.request.Request(ENDPOINT, body, {"Content-Type":"application/json"}, method="POST")
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}), NoRedirect())
    try:
        with opener.open(request, timeout=20) as response:
            reply = json.loads(response.read(8000))
        identifier = reply.get("id") if isinstance(reply, dict) else None
        if isinstance(identifier, str) and re.fullmatch(r"[A-Za-z0-9_-]{1,80}", identifier):
            return {"message":"NormieBench accepted the payload.",
                    "result_url":"https://normiebench.com/#"+identifier}
        return {"message":"NormieBench returned success. Check the public leaderboard for the result."}
    except urllib.error.HTTPError as error:
        return {"message":f"NormieBench returned HTTP {error.code}."}
    except (OSError, ValueError):
        return pending
