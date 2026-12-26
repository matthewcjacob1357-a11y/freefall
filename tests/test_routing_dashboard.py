"""The routing dashboard reports plan state and role fallbacks without keys."""

import importlib.util
import json
from pathlib import Path

SERVER = Path(__file__).resolve().parents[1] / "dashboard" / "server.py"
spec = importlib.util.spec_from_file_location("routing_dashboard_server", SERVER)
mod = importlib.util.module_from_spec(spec)
assert spec.loader is not None
spec.loader.exec_module(mod)


def test_snapshot_covers_plans_roles_and_setup():
    data = mod.snapshot()
    assert "pick" in data
    assert "configured_provider" in data
    assert data["plans"]["chatgpt"]["cli"] == "codex"
    assert data["plans"]["claude"]["cli"] == "claude"
    roles = {row["role"] for row in data["roles"]}
    assert roles == {"Planner", "Safety checker", "Speech to text", "Live voice"}
    assert any("claude auth login" in step for step in data["setup"])
    assert set(data["keys"]) == {"openai", "anthropic", "openrouter", "gemini", "deepseek"}


def test_snapshot_never_includes_key_values(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "sk-dashboard-secret-value")
    payload = json.dumps(mod.snapshot())
    assert "sk-dashboard-secret-value" not in payload
    assert "saved in this environment" in payload
