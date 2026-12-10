"""Windows host adapter for the shared conversation routes."""

from contextlib import closing
import json
import os
from pathlib import Path
import re
import sys
import time
from urllib.parse import urlsplit
from uuid import uuid4

from cuda_benchmark import save


ROOT = Path(__file__).resolve().parents[1]
CHAT_PAGE = {"/chat", "/llama", "/llama/", "/llama/index.html"}
CHAT_ROUTES = {
    "/llama/shared", "/llama/chat-models", "/llama/workspaces", "/llama/preferences",
    "/llama/transcript", "/llama/attachment", "/llama/approvals", "/llama/sw.js",
    "/llama/service-worker.js",
}
PVP_OPTION = re.compile(r'<option value="pvp-demo">[^<]*</option>')


def start(folder, port, reservation_file=None, workspace_wsl=None):
    sys.path.insert(0, str(ROOT / "libexec"))
    config = folder / "shared-chat-runners.json"
    if not config.exists():
        save(folder, {
            "dashboard": port, "native-llama": None, "littlebit": None,
            "gpu-chat-primary": None, "gpu-chat-secondary": None,
        }, config.name)
    elif json.loads(config.read_text(encoding="utf-8")).get("dashboard") != port:
        raise ValueError("Set the dashboard port in shared-chat-runners.json to the AI Controls port.")
    os.environ.update({
        "AI_CONTROLS_RUNNER_CONFIG": str(config),
        "AI_CONTROLS_CHAT_DB": str(folder / "shared-chat.sqlite"),
        "AI_CONTROLS_CHAT_PAGE": str(ROOT / "share" / "ai-shared.html"),
        "AI_CONTROLS_CHAT_TURN": str(ROOT / "libexec" / "ai-chat-turn.py"),
        "AI_CONTROLS_CHAT_PVP": "disabled",
        "AI_CONTROLS_CHAT_WORKSPACE": "disabled",
    })
    if reservation_file is not None:
        os.environ["AI_CONTROLS_BENCHMARK_RESERVATION"] = str(reservation_file)
    os.environ.pop("AI_CONTROLS_STUDIO_WSL", None)
    if workspace_wsl:
        import ai_studio_client

        ai_studio_client.validate_distribution(workspace_wsl)
        os.environ["AI_CONTROLS_STUDIO_WSL"] = workspace_wsl
        probe = ai_studio_client.request({"name": "list_workspaces", "args": {}, "human": True}, timeout=12)
        if not isinstance(probe, dict) or not isinstance(probe.get("result"), list):
            raise ValueError("The configured WSL workspace broker failed its startup check.")
        os.environ["AI_CONTROLS_CHAT_WORKSPACE"] = "enabled"

    from ai_model_catalog import installed_models

    models = sorted(installed_models(), key=lambda model: model.get("size") or 0)
    if models:
        code = next((m for m in reversed(models) if "coder" in m["name"].casefold()), models[-1])
        os.environ.update({
            "AI_CONTROLS_MODEL_QUICK": models[0]["name"],
            "AI_CONTROLS_MODEL_CODING": code["name"],
            "AI_CONTROLS_MODEL_DEEP": models[-1]["name"],
        })

    import ai_shared

    render_name = ai_shared.render_ai_name

    def render(source):
        source = PVP_OPTION.sub("", source)
        attributes = 'data-pvp="disabled"'
        if not workspace_wsl:
            attributes += ' data-workspace-tools="unavailable"'
        source = source.replace('<html lang="en"', f'<html lang="en" {attributes}', 1)
        source = source.replace('href="http://192.0.2.10/">Server status', 'href="/status">Server status')
        return render_name(source)

    ai_shared.render_ai_name = render
    ai_shared.setup()
    import_preferences(ai_shared, folder)
    ai_shared.start_worker()
    return ai_shared


def import_preferences(runtime, folder):
    from ai_preferences import assistant_settings, save_assistant_settings
    from local_controls import chat_preferences

    if not (folder / "chat-global-preferences.json").is_file():
        return
    preferences, instructions = chat_preferences(folder)
    with closing(runtime.db()) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        key = "imported_windows_preferences_v1"
        if connection.execute("SELECT 1 FROM preference_settings WHERE key=?", (key,)).fetchone():
            return
        if preferences:
            connection.execute("DELETE FROM global_preferences WHERE source_message='initial user preferences'")
        existing = {row[0] for row in connection.execute("SELECT preference FROM global_preferences")}
        for preference in dict.fromkeys(preferences):
            if preference.strip() and preference not in existing:
                connection.execute("INSERT INTO global_preferences VALUES(?,?,?,?,?)",
                                   (uuid4().hex, preference, time.time(), "", "Imported Windows preferences"))
        settings = assistant_settings(connection)
        if not settings["revision"] and instructions:
            save_assistant_settings(connection, instructions, settings["revision"])
        connection.execute("INSERT INTO preference_settings VALUES(?,?)", (key, "1"))


def dispatch(handler):
    runtime = getattr(handler.server, "shared_chat", None)
    path = urlsplit(handler.path).path
    if runtime is None:
        return False
    if path == "/api/benchmark-state" and handler.command == "GET":
        benchmarks = handler.server.benchmarks
        with benchmarks.lock:
            active = benchmarks.current.get("status") == "running"
        runtime.send(handler, {"running": active, "expires": sys.maxsize if active else 0})
        return True
    if path not in CHAT_PAGE | CHAT_ROUTES or not handler.shared_chat_client():
        return False
    if path == "/chat" and handler.command == "GET":
        body = runtime.SHARED_PAGE.read_text(encoding="utf-8")
        runtime.send(handler, body, "text/html; charset=utf-8")
        return True
    return runtime.api(handler)
