"""Authenticate LAN users before serving the shared conversation store."""

import argparse
from getpass import getpass
from hashlib import scrypt
from hmac import compare_digest
from http.cookies import CookieError, SimpleCookie
import json
from pathlib import Path
import secrets
from threading import Lock
from time import monotonic
from urllib.parse import parse_qs, urlsplit


COOKIE = "ai_controls_session"
LOGIN = "/login"
SESSION_SECONDS = 12 * 60 * 60
LOGIN_PAGE = b"""<!doctype html>
<html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>AI Controls sign in</title>
<style>
:root{color-scheme:dark;font:17px system-ui;background:#101820;color:#edf5fb}
main{max-width:420px;margin:10vh auto;padding:24px}
input,button{box-sizing:border-box;font:inherit;width:100%;margin:.65rem 0;padding:.65rem}
</style>
<main><h1>Sign in to AI Controls</h1>
<form action="/login" method="post">
<label>Access password <input type="password" name="password" autocomplete="current-password" required></label>
<button type="submit">Sign in</button></form></main></html>"""


def derive(password, salt):
    return scrypt(password.encode(), salt=salt, n=2**15, r=8, p=1, maxmem=64 * 1024 * 1024)


def write_verifier(path, password):
    if not 12 <= len(password) <= 256:
        raise ValueError("Use a password between 12 and 256 characters.")
    salt = secrets.token_bytes(16)
    with path.open("x", encoding="utf-8") as out:
        json.dump({"version": 1, "salt": salt.hex(), "hash": derive(password, salt).hex()}, out)


class Login:
    def __init__(self, path):
        config = json.loads(path.read_text(encoding="utf-8"))
        self.salt = bytes.fromhex(config["salt"])
        self.digest = bytes.fromhex(config["hash"])
        if config.get("version") != 1 or len(self.salt) != 16 or len(self.digest) != 64:
            raise ValueError("LAN sign-in verifier is invalid.")
        self.sessions = {}
        self.attempts = {}
        self.lock = Lock()

    def authorized(self, handler):
        cookie = SimpleCookie()
        try:
            cookie.load(handler.headers.get("Cookie", ""))
        except CookieError:
            return False
        token = cookie.get(COOKIE)
        with self.lock:
            return token is not None and self.sessions.get(token.value, 0) > monotonic()

    def login(self, handler):
        size = int(handler.headers.get("Content-Length", 0))
        if (handler.headers.get_content_type() != "application/x-www-form-urlencoded"
                or not 0 < size <= 4096):
            handler.send_error(400, "Invalid sign-in form")
            return
        form = parse_qs(handler.rfile.read(size).decode(), max_num_fields=4)
        password = form.get("password", [""])[0]
        now = monotonic()
        client = handler.client_address[0]
        with self.lock:
            self.attempts = {ip: expiry for ip, expiry in self.attempts.items() if expiry > now}
            if client in self.attempts:
                handler.send_error(429, "Wait before trying again")
                return
            self.attempts[client] = now + 2
        if not 12 <= len(password) <= 256 or not compare_digest(derive(password, self.salt), self.digest):
            handler.reply(401, LOGIN_PAGE.replace(b"<form", b"<p>Incorrect password.</p><form", 1),
                          "text/html; charset=utf-8")
            return
        token = secrets.token_urlsafe(32)
        with self.lock:
            self.sessions = {key: expiry for key, expiry in self.sessions.items() if expiry > now}
            self.sessions[token] = now + SESSION_SECONDS
        handler.send_response(303)
        handler.send_header("Location", "/llama/")
        handler.send_header("Set-Cookie", f"{COOKIE}={token}; Secure; HttpOnly; SameSite=Strict; Path=/")
        handler.send_header("Cache-Control", "no-store")
        handler.send_header("Content-Length", "0")
        handler.end_headers()

    def intercept(self, handler):
        if urlsplit(handler.path).path == LOGIN:
            if handler.command == "GET":
                handler.reply(200, LOGIN_PAGE, "text/html; charset=utf-8")
            else:
                try:
                    self.login(handler)
                except (ValueError, UnicodeError):
                    handler.send_error(400, "Invalid sign-in form")
            return True
        if self.authorized(handler):
            return False
        if handler.command == "GET" and "text/html" in handler.headers.get("Accept", ""):
            handler.send_response(303)
            handler.send_header("Location", LOGIN)
            handler.send_header("Cache-Control", "no-store")
            handler.send_header("Content-Length", "0")
            handler.end_headers()
        else:
            handler.reply(401, {"error": "Sign in to AI Controls"})
        return True


def main():
    parser = argparse.ArgumentParser(description="Create a local AI Controls LAN password verifier.")
    parser.add_argument("path", type=Path)
    args = parser.parse_args()
    password = getpass("New AI Controls LAN password: ")
    if password != getpass("Confirm AI Controls LAN password: "):
        parser.error("The passwords differ.")
    try:
        write_verifier(args.path, password)
    except (OSError, ValueError) as error:
        parser.error(str(error))


if __name__ == "__main__":
    main()
