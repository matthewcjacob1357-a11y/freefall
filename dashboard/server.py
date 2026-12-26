"""Local routing dashboard for Freefall model choice.

Serves one page on 127.0.0.1. It reads Freefall's routing rules, CLI sign-in
categories, and which API keys are present. It never reads key values, Codex
or Claude credential files, or screen frames.
"""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
STATIC = ROOT / "static"
HOST = "127.0.0.1"
PORT = int(os.environ.get("FREEFALL_DASHBOARD_PORT", "8766"))
APP_ID = "freefall-routing-dashboard"
ASK_LIMIT = 8_000

# Source checkout: repo/src. Packaged Mac app: Resources/src next to dashboard/.
for src in (ROOT.parent / "src", ROOT.parent.parent / "src"):
    if (src / "freefall").is_dir() and str(src) not in sys.path:
        sys.path.insert(0, str(src))
        break

from freefall.providers import chatgpt as _chatgpt  # noqa: E402


def prepare_gui_path() -> None:
    """GUI launches miss ~/.local/bin, Homebrew and /usr/local/bin on PATH."""
    updated = _chatgpt.with_gui_path(dict(os.environ))
    if updated.get("PATH"):
        os.environ["PATH"] = updated["PATH"]


def _key_present(vendor: str) -> bool:
    from freefall.config import DEFAULT_KEY_ENVS

    for name in DEFAULT_KEY_ENVS.get(vendor, []):
        if os.environ.get(name):
            return True
    return False


def _ollama_models() -> list[str]:
    """Names already pulled on this computer. Empty if Ollama is not running."""
    try:
        with urlopen("http://127.0.0.1:11434/api/tags", timeout=0.4) as resp:
            payload = json.loads(resp.read().decode())
    except (OSError, ValueError, TimeoutError):
        return []
    names = []
    for model in payload.get("models") or []:
        name = model.get("name") if isinstance(model, dict) else None
        if name:
            names.append(str(name))
    return names


def _plan_pick(pick: str) -> bool:
    return pick.startswith(("chatgpt:", "claude-plan:", "claude-code:"))


def snapshot() -> dict:
    from freefall import accounts, first_model
    from freefall.audio import local_speech
    from freefall.config import Config
    from freefall.providers import chatgpt, claude_plan

    prepare_gui_path()
    cfg = Config()
    found = accounts.detect()
    chatgpt_state = found.get("codex", accounts.MISSING)
    claude_state = found.get("claude", accounts.MISSING)
    keys = {vendor: _key_present(vendor) for vendor in ("openai", "anthropic", "openrouter", "gemini", "deepseek")}
    speech = local_speech.downloaded()
    pick = first_model.pick(
        lambda vendor: keys.get(vendor, False),
        lambda: chatgpt_state == accounts.SIGNED_IN,
        _ollama_models,
        claude_signed_in=lambda: claude_state == accounts.SIGNED_IN,
        subscription_order=list(cfg.subscription_order),
    )
    plan = _plan_pick(pick)
    if plan and "decider" not in cfg.named:
        checker = "local"
        checker_why = (
            "A ChatGPT or Claude plan cannot replace the safety gate. "
            "With a plan selected and no checker named, the unnamed checker stays offline."
        )
    else:
        checker = cfg.decider
        checker_why = "The safety gate still runs on every command. A named checker is used as configured."
    if plan and "stt" not in cfg.named:
        stt_route = speech or "off"
        stt_why = (
            "Codex and Claude Code cannot transcribe the microphone. "
            "Use an on-device speech model, or push to talk stays off."
        )
    else:
        stt_route = cfg.stt
        stt_why = "Speech-to-text uses the configured model unless a plan is selected and none is named."
    roles = [
        {
            "role": "Planner",
            "route": pick,
            "why": "The model that writes Freefall command lines.",
        },
        {
            "role": "Safety checker",
            "route": checker,
            "why": checker_why,
        },
        {
            "role": "Speech to text",
            "route": stt_route,
            "why": stt_why,
        },
        {
            "role": "Live voice",
            "route": "needs its own hosted key",
            "why": "Live mode still needs Gemini Live or OpenAI Realtime. A ChatGPT or Claude plan cannot serve it.",
        },
    ]
    return {
        "app": APP_ID,
        "pick": pick,
        "configured_provider": cfg.provider,
        "subscription_order": list(cfg.subscription_order),
        "subscription_fallback": bool(cfg.subscription_fallback),
        "plans": {
            "chatgpt": {
                "cli": "codex",
                "state": chatgpt_state,
                "usable": chatgpt_state == accounts.SIGNED_IN,
                "sign_in": chatgpt.SIGN_IN_HINT,
            },
            "claude": {
                "cli": "claude",
                "state": claude_state,
                "usable": claude_state == accounts.SIGNED_IN,
                "sign_in": claude_plan.SIGN_IN_HINT,
                "terms": "Anthropic's terms restrict third-party use of a Claude plan. Freefall only runs the official CLI.",
            },
        },
        "keys": {name: ("saved in this environment" if present else "not set") for name, present in keys.items()},
        "roles": roles,
        "order": [
            "Providers with a measured safe key, cheapest first",
            "Signed-in ChatGPT or Claude plan, in subscription_order",
            "Any other provider with a key",
            "Ollama on this computer",
            "Demo model",
        ],
        "setup": [
            "Install the Codex CLI and the Claude Code CLI yourself.",
            "Run `codex login` and choose Sign in with ChatGPT.",
            "Run `claude auth login` and sign in with your Claude plan.",
            "In Freefall.app: Settings > Models > Use my ChatGPT plan or Use my Claude plan.",
        ],
    }


def ask(prompt: str) -> dict:
    """One locked-down text turn on the signed-in plan. Never runs tools."""
    text = (prompt or "").strip()
    if not text:
        raise ValueError("Type a request first.")
    if len(text) > ASK_LIMIT:
        raise ValueError("That request is too long.")
    data = snapshot()
    route = None
    for name in data.get("subscription_order") or ["chatgpt", "claude-plan"]:
        key = str(name)
        if key in ("chatgpt", "codex") and data["plans"]["chatgpt"]["usable"]:
            route = "chatgpt"
            break
        if key in ("claude-plan", "claude-code", "claude") and data["plans"]["claude"]["usable"]:
            route = "claude"
            break
    if route is None:
        raise RuntimeError("Sign in with ChatGPT (`codex login`) or Claude (`claude auth login`) first.")
    if route == "chatgpt":
        reply = _ask_codex(text)
    else:
        reply = _ask_claude(text)
    return {"app": APP_ID, "route": route, "reply": reply}


def _ask_claude(prompt: str) -> str:
    from freefall.providers import claude_plan

    exe = claude_plan.find_claude()
    if not exe:
        raise RuntimeError(claude_plan.INSTALL_HINT)
    argv = [
        exe,
        "-p",
        prompt,
        "--bare",
        "--tools",
        "",
        "--disallowedTools",
        "*",
        "--permission-mode",
        "dontAsk",
        "--permission-prompts",
        "none",
        "--strict-mcp-config",
        "--mcp-config",
        '{"mcpServers":{}}',
        "--no-session-persistence",
        "--disable-slash-commands",
        "--no-chrome",
        "--max-turns",
        "1",
        "--output-format",
        "text",
    ]
    return _run_cli(argv, claude_plan.child_env(exe), "Claude Code")


def _ask_codex(prompt: str) -> str:
    from freefall.providers import chatgpt

    exe = chatgpt.find_codex()
    if not exe:
        raise RuntimeError(chatgpt.INSTALL_HINT)
    argv = [
        exe,
        "exec",
        "--sandbox",
        "read-only",
        "--skip-git-repo-check",
        prompt,
    ]
    return _run_cli(argv, chatgpt.child_env(exe), "Codex")


def _run_cli(argv: list[str], env: dict[str, str], label: str) -> str:
    try:
        proc = subprocess.run(
            argv,
            env=env,
            cwd=str(Path.home()),
            capture_output=True,
            text=True,
            timeout=90,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired) as exc:
        raise RuntimeError(f"{label} could not finish ({exc})") from exc
    out = (proc.stdout or "").strip()
    err = (proc.stderr or "").strip()
    if proc.returncode != 0 and not out:
        raise RuntimeError(f"{label} failed" + (f": {err[-300:]}" if err else ""))
    return out or err or f"{label} returned no text."


def port_free(port: int) -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            sock.bind((HOST, port))
        except OSError:
            return False
    return True


def choose_port(preferred: int = PORT) -> int:
    for port in range(preferred, preferred + 10):
        if port_free(port):
            return port
    raise RuntimeError(f"No free port near {preferred}")


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt: str, *args) -> None:
        sys.stderr.write("dashboard: " + (fmt % args) + "\n")

    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def do_HEAD(self) -> None:  # noqa: N802
        self.do_GET()

    def do_GET(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path == "/api/status":
            try:
                payload = snapshot()
                self._send(200, json.dumps(payload).encode(), "application/json; charset=utf-8")
            except Exception as exc:  # noqa: BLE001
                self._send(500, json.dumps({"error": str(exc)}).encode(), "application/json; charset=utf-8")
            return
        if path in ("/", "/index.html"):
            data = (STATIC / "index.html").read_bytes()
            self._send(200, data, "text/html; charset=utf-8")
            return
        if path == "/favicon.ico":
            self._send(204, b"", "image/x-icon")
            return
        self._send(404, b"not found", "text/plain; charset=utf-8")

    def do_POST(self) -> None:  # noqa: N802
        path = urlparse(self.path).path
        if path != "/api/ask":
            self._send(404, b"not found", "text/plain; charset=utf-8")
            return
        length = int(self.headers.get("Content-Length") or "0")
        if length <= 0 or length > ASK_LIMIT + 200:
            self._send(400, json.dumps({"error": "Type a request first."}).encode(), "application/json; charset=utf-8")
            return
        try:
            body = json.loads(self.rfile.read(length).decode())
            payload = ask(str(body.get("prompt") or ""))
            self._send(200, json.dumps(payload).encode(), "application/json; charset=utf-8")
        except Exception as exc:  # noqa: BLE001
            self._send(400, json.dumps({"error": str(exc)}).encode(), "application/json; charset=utf-8")


def port_file() -> Path:
    override = os.environ.get("FREEFALL_DASHBOARD_PORT_FILE")
    if override:
        return Path(override)
    return Path.home() / "Library/Application Support/Freefall/routing-dashboard.port"


def main() -> None:
    prepare_gui_path()
    port = choose_port(PORT)
    path = port_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(str(port), encoding="utf-8")
    httpd = ThreadingHTTPServer((HOST, port), Handler)
    print(f"Routing dashboard: http://{HOST}:{port}", flush=True)
    httpd.serve_forever()


if __name__ == "__main__":
    main()
