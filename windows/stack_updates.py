"""Install a verified Ollama release after an authorized operator requests it."""

import os
from pathlib import Path
import sqlite3
import subprocess
from tempfile import TemporaryDirectory
from threading import Lock, Thread
import time

from ai_stack_versions import CHECK_INTERVAL, comparison, download_artifact, installed_ollama


SIGNATURE_CHECK = r"""
$signature = Get-AuthenticodeSignature -LiteralPath $env:AI_CONTROLS_UPDATE_PACKAGE
if ($signature.Status -ne 'Valid' -or $signature.SignerCertificate.GetNameInfo('SimpleName', $false) -ne 'Ollama Inc.') {
    throw 'Ollama installer signature verification failed.'
}
"""


class OllamaUpdates:
    def __init__(self, versions, idle, maintenance):
        self.versions = versions
        self.idle = idle
        self.maintenance = maintenance
        self.lock = Lock()
        self.state = {"status": "idle", "message": ""}

    def candidate(self):
        release = self.versions.status()[0].get("ollama", {})
        age = time.time() - release.get("checked_at", 0)
        if release.get("error") or not 0 <= age < CHECK_INTERVAL + 900 or not release.get("assets", {}).get("windows"):
            return None
        return release

    def status(self):
        with self.lock:
            return self.state.copy()

    def start(self, version):
        release = self.candidate()
        if not release or release["version"] != version:
            raise ValueError("The requested Ollama release is no longer available")
        if comparison(installed_ollama(11434), version) != "Update available":
            raise ValueError("Ollama must be running and the requested release must be newer")
        with self.lock:
            if self.state["status"] in {"downloading", "installing"}:
                raise ValueError("An Ollama update is already running")
            if not self.idle():
                raise ValueError("Finish active chat and benchmark work before updating Ollama")
            self.maintenance.set()
            self.state = {"status": "downloading", "message": f"Downloading and verifying Ollama {version}."}
            Thread(target=self.install, args=(release,), daemon=True, name="Ollama update").start()
        return self.status()

    def install(self, release):
        version = release["version"]
        try:
            with TemporaryDirectory(prefix="ai-controls-ollama-") as directory:
                package = download_artifact(release["assets"]["windows"], Path(directory))
                subprocess.run(("powershell.exe", "-NoProfile", "-NonInteractive", "-Command", SIGNATURE_CHECK),
                               env=os.environ | {"AI_CONTROLS_UPDATE_PACKAGE": str(package)}, check=True, timeout=60,
                               creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
                if not self.idle():
                    raise ValueError("Ollama is busy. Retry when benchmarks and chat are idle.")
                if comparison(installed_ollama(11434), version) != "Update available":
                    raise ValueError("The installed Ollama version changed during the download.")
                with self.lock:
                    self.state = {"status": "installing", "message": f"Installing Ollama {version}."}
                subprocess.run((str(package), "/VERYSILENT", "/NORESTART", "/SUPPRESSMSGBOXES"),
                               check=True, timeout=1200)
            for _ in range(15):
                if (installed_ollama(11434) or "").removeprefix("v") == version.removeprefix("v"):
                    break
                time.sleep(2)
            else:
                raise ValueError("The installer finished, but the running Ollama version did not change.")
            with self.lock:
                self.state = {"status": "installed", "message": f"Ollama {version} is running."}
        except (OSError, ValueError, sqlite3.Error, subprocess.SubprocessError) as error:
            print(f"Ollama update failed: {error}", flush=True)
            with self.lock:
                self.state = {"status": "failed", "message": str(error) if isinstance(error, ValueError)
                              else "The installer could not be verified or run. Check the local service log."}
        finally:
            self.maintenance.clear()
