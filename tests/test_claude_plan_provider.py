"""`claude-plan:` provider: the user's own Claude Code CLI in print mode.

Never runs the real Claude Code CLI or a model. Tests start tests/claude_stub.py
as the "Claude CLI" (a real child process).
"""

from __future__ import annotations

import asyncio
import json
import stat
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from freefall.cli import _key_vendor, claude_plan_check
from freefall.config import Config
from freefall.first_model import CLAUDE_PLAN_SPEC, pick
from freefall.providers import claude_plan, get_provider
from freefall.providers.base import Message, ProviderError
from freefall.providers.plan_fallback import PlanFallbackProvider
from freefall.safety import egress
from freefall.types import Frame

STUB = Path(__file__).with_name("claude_stub.py")
MSGS = [Message("system", "SYSTEM PROMPT"), Message("user", "Task: open a new Safari tab")]
FRAME = Frame(b"\xff\xd8jpeg", 64, 40, 0.0)
posix_only = pytest.mark.skipif(sys.platform == "win32", reason="the fake Claude is a #!/bin/sh script")


@pytest.fixture(autouse=True)
def _ignore_real_claude_install(monkeypatch):
    real = claude_plan.chatgpt._candidate_dirs
    real_gui = claude_plan.chatgpt.gui_bin_dirs
    monkeypatch.setattr(
        claude_plan.chatgpt, "_candidate_dirs", lambda home: [d for d in real(home) if d.startswith(str(home))]
    )
    monkeypatch.setattr(
        claude_plan.chatgpt, "gui_bin_dirs", lambda home: [d for d in real_gui(home) if d.startswith(str(home))]
    )


@pytest.fixture
def claude(tmp_path, monkeypatch):
    (tmp_path / "bin").mkdir()
    settings = tmp_path / "stub-settings.json"
    log = tmp_path / "claude.jsonl"
    wrapper = (
        "import json, os, runpy\n"
        f"os.environ.update(json.load(open({str(settings)!r}, encoding='utf-8')))\n"
        f"runpy.run_path({str(STUB)!r}, run_name='__main__')\n"
    )
    if sys.platform == "win32":
        script = tmp_path / "bin" / "claude-stub.py"
        script.write_text(wrapper, encoding="utf-8")
        exe = tmp_path / "bin" / "claude.cmd"
        exe.write_text(f'@"{sys.executable}" "{script}" %*\r\n', encoding="utf-8")
    else:
        exe = tmp_path / "bin" / "claude"
        exe.write_text(f"#!{sys.executable}\n{wrapper}", encoding="utf-8")
        exe.chmod(exe.stat().st_mode | stat.S_IXUSR)

    def mode(value):
        settings.write_text(json.dumps({"CLAUDE_STUB_LOG": str(log), "CLAUDE_STUB_MODE": value}), encoding="utf-8")

    mode("lines")

    def entries():
        return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []

    return SimpleNamespace(exe=str(exe), log=log, entries=entries, home=tmp_path, mode=mode)


def provider_for(claude, **kw):
    cfg = Config(
        provider="claude-plan:",
        claude_bin=claude.exe,
        data_dir=str(claude.home / "data"),
        subscription_fallback=False,
    )
    p = get_provider("claude-plan:", cfg)
    for k, v in kw.items():
        setattr(p, k, v)
    return p


def collect(provider, messages=MSGS, images=(FRAME,)):
    async def go():
        return "".join([c async for c in provider.stream(messages, images=images)])

    return asyncio.run(go())


def make_exe(path: Path, mode=0o755) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/bin/sh\n", encoding="utf-8")
    path.chmod(mode)
    return path


@posix_only
def test_find_claude_uses_trusted_folders_and_never_installs(tmp_path):
    home = tmp_path / "home"
    exe = make_exe(home / ".local/bin/claude")
    assert claude_plan.find_claude(None, env={"PATH": "/usr/bin:/bin"}, home=home) == str(exe)
    assert claude_plan.find_claude(None, env={"PATH": "/usr/bin"}, home=tmp_path / "nobody") is None
    assert claude_plan.find_claude(SimpleNamespace(claude_bin=str(exe)), env={}, home=home) == str(exe)
    assert claude_plan.find_claude(None, env={"FREEFALL_CLAUDE_BIN": str(exe)}, home=tmp_path / "x") == str(exe)
    local = make_exe(home / ".claude/local/claude")
    exe.unlink()
    assert claude_plan.find_claude(None, env={"PATH": ""}, home=home) == str(local)


def test_login_status_is_a_category_never_the_output():
    def run_for(payload, rc=0):
        return lambda argv: SimpleNamespace(returncode=rc, stdout=payload, stderr="")

    assert claude_plan.login_status("/x/claude", run_for('{"loggedIn": true, "authMethod": "claude.ai"}')) == "plan"
    assert claude_plan.login_status("/x/claude", run_for('{"loggedIn": true, "authMethod": "api_key"}')) == "api-key"
    assert (
        claude_plan.login_status("/x/claude", run_for('{"loggedIn": false, "authMethod": "none"}', 1)) == "signed-out"
    )
    assert claude_plan.login_status("/x/claude", lambda argv: None) == "unknown"


def test_claude_plan_needs_no_api_key_and_no_model():
    assert _key_vendor("claude-plan:") is None and _key_vendor("claude-code:sonnet") is None
    p = get_provider("claude-plan:", Config(claude_bin="/nonexistent/claude", subscription_fallback=False))
    assert p.name == "claude-plan:default" and p.claude_bin is None and p.coordinate_space == "pixels"


def test_missing_cli_fails_with_plain_words():
    p = get_provider("claude-plan:", Config(claude_bin="/nonexistent/claude", subscription_fallback=False))
    with pytest.raises(ProviderError, match="could not find a trusted Claude Code CLI"):
        collect(p)


def test_launch_argv_locks_claude_down():
    argv = claude_plan.launch_argv("/x/claude", model="sonnet", effort="low", system_prompt_file="/tmp/p.txt")
    assert argv[:2] == ["/x/claude", "-p"]
    assert argv[argv.index("--tools") + 1] == ""
    assert argv[argv.index("--disallowedTools") + 1] == "*"
    assert "--bare" in argv and "--strict-mcp-config" in argv and "--no-session-persistence" in argv
    assert argv[argv.index("--permission-mode") + 1] == "dontAsk"
    assert argv[argv.index("--input-format") + 1] == "stream-json"
    assert argv[argv.index("--model") + 1] == "sonnet"


def test_input_keeps_images_in_memory():
    msg = claude_plan.build_user_message(MSGS, [FRAME])
    content = msg["message"]["content"]
    assert content[0]["type"] == "image" and content[0]["source"]["type"] == "base64"
    assert content[0]["source"]["data"] == FRAME.b64()
    assert content[1]["type"] == "text"
    assert "SYSTEM PROMPT" in msg["system"]


def test_stub_process_round_trip_is_locked_down_on_the_wire(claude):
    p = provider_for(claude)
    out = collect(p)
    assert out == 'press cmd+t\ndone "opened a new Safari tab"\n'
    assert (p.timing.input_tokens, p.timing.output_tokens) == (900, 20)
    entries = claude.entries()
    run = next(e for e in entries if "-p" in e.get("argv", []))
    assert run["argv"][run["argv"].index("--tools") + 1] == ""
    incoming = next(e["in"] for e in entries if "in" in e)
    image = incoming["message"]["content"][0]
    assert image["type"] == "image" and image["source"]["type"] == "base64"
    assert "OPENAI_API_KEY" not in run["env"] and "ANTHROPIC_API_KEY" not in run["env"]


def test_signed_out_claude_fails_with_the_sign_in_hint(claude):
    claude.mode("signed-out")
    with pytest.raises(ProviderError, match="not signed in.*claude auth login"):
        collect(provider_for(claude))


def test_api_key_sign_in_is_not_the_claude_plan(claude):
    claude.mode("api-key")
    with pytest.raises(ProviderError, match="API key, not a Claude plan"):
        collect(provider_for(claude))


def test_tool_attempt_from_stub_fails_closed(claude):
    claude.mode("tool")
    with pytest.raises(ProviderError, match="does not allow"):
        collect(provider_for(claude))


def test_old_cli_is_refused(claude):
    claude.mode("old-version")
    with pytest.raises(ProviderError, match="too old"):
        collect(provider_for(claude))


def test_claude_gets_a_trimmed_environment_and_no_api_keys(claude, monkeypatch):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-ant-test-not-for-claude-0000")
    monkeypatch.setenv("OPENAI_API_KEY", "sk-test-not-for-claude-0000")
    collect(provider_for(claude))
    for e in claude.entries():
        if "env" in e:
            assert not {"ANTHROPIC_API_KEY", "OPENAI_API_KEY"} & set(e["env"])


def test_doctor_reports_presence_and_sign_in_without_tokens(claude):
    cfg = Config(provider="claude-plan:", claude_bin=claude.exe)
    line, fix = claude_plan_check(cfg)
    assert "signed in with a Claude plan" in line and claude.exe in line and fix is None
    claude.mode("api-key")
    line, fix = claude_plan_check(cfg)
    assert "API key" in line and "sk-" not in line
    claude.mode("signed-out")
    line, fix = claude_plan_check(cfg)
    assert "not signed in" in line and "claude auth login" in fix


def test_plan_fallback_tries_the_other_plan_on_a_limit_error():
    class Boom:
        name = "chatgpt:default"
        supports_images = True
        supports_audio_in = False
        coordinate_space = "pixels"
        timing = None

        async def stream(self, messages, **kw):
            raise ProviderError("Codex error: rate limited")
            yield  # pragma: no cover

    class Ok:
        name = "claude-plan:default"
        supports_images = True

        async def stream(self, messages, **kw):
            yield "press cmd+t\n"

    async def go():
        p = PlanFallbackProvider(Boom(), Ok())
        return "".join([c async for c in p.stream(MSGS)])

    assert asyncio.run(go()) == "press cmd+t\n"


def test_plan_fallback_does_not_hide_a_lockdown_failure():
    class Boom:
        name = "chatgpt:default"
        supports_images = True

        async def stream(self, messages, **kw):
            raise ProviderError("Codex started a commandExecution step, which Freefall does not allow")
            yield  # pragma: no cover

    class Ok:
        name = "claude-plan:default"
        supports_images = True

        async def stream(self, messages, **kw):
            yield "should-not-run\n"

    async def go():
        p = PlanFallbackProvider(Boom(), Ok())
        return "".join([c async for c in p.stream(MSGS)])

    with pytest.raises(ProviderError, match="does not allow"):
        asyncio.run(go())


def test_no_api_key_prefers_a_signed_in_plan():
    keys = lambda vendor: False  # noqa: E731
    assert pick(keys, lambda: False, lambda: [], claude_signed_in=lambda: True) == CLAUDE_PLAN_SPEC
    assert (
        pick(
            keys, lambda: True, lambda: [], claude_signed_in=lambda: True, subscription_order=["claude-plan", "chatgpt"]
        )
        == CLAUDE_PLAN_SPEC
    )
    assert pick(keys, lambda: True, lambda: [], claude_signed_in=lambda: True) == "chatgpt:default"


def test_a_plan_planner_keeps_unnamed_checker_and_voice_off_hosted_defaults():
    cfg = Config(provider="claude-plan:", named=frozenset())
    notes = egress.keep_plan_roles(cfg)
    assert cfg.decider == "local"
    assert cfg.stt in ("off",) or cfg.stt.startswith(("parakeet:", "canary:", "whisper:"))
    assert notes
