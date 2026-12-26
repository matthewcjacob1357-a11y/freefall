"""Claude plan provider: plans through the user's own Claude Code CLI.

`claude-plan:` runs the Claude Code CLI the user already installed and signed
in with (`claude auth login`), in non-interactive print mode. People with a
Claude Pro, Max or similar plan can then run Freefall without an Anthropic
API key.

What Freefall does and does not do here:

- It finds `claude` in the usual install folders, then absolute PATH folders
  (never empty, relative or current-folder entries), or takes an absolute
  `claude_bin` / FREEFALL_CLAUDE_BIN. The file and its folder must be owned
  by root or the user and not writable by others. It never installs or
  downloads it, and every Claude command runs with that one path, a trimmed
  environment (no API keys) and the home or an empty folder as working folder.
- It never reads, copies or forwards the user's Claude credentials. It only
  runs the CLI, which signs in by itself; sign-in state comes from
  `claude auth status`, whose output is classified and never printed.
- Claude Code runs locked down: print mode, bare mode, no built-in tools,
  every tool denied, MCP servers ignored except an empty config, permission
  prompts denied, sessions not saved, slash commands and Chrome off, one
  turn. The working directory is an empty folder. Screenshots go in memory
  as stream-json image blocks, never to disk.
- Command lines come back as plain text, so they go through the same
  LineParser, safety gate and mode (dry-run, background, drive) as every
  other provider. If Claude starts any tool, the turn is stopped and the
  step fails closed.

Each `stream()` call is one ephemeral print-mode process: the brain sends a
fresh system prompt and context every turn, so no history is kept in Claude.
"""

from __future__ import annotations

import asyncio
import json
import os
import re
from pathlib import Path
from typing import Any, AsyncIterator, Callable, Sequence

from . import chatgpt
from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec

SIGN_IN_HINT = "Run `claude auth login` in Terminal and sign in with your Claude plan."
INSTALL_HINT = (
    "Freefall could not find a trusted Claude Code CLI. Install it yourself "
    "(see code.claude.com/docs), run `claude auth login`, or set claude_bin / "
    "FREEFALL_CLAUDE_BIN to its absolute path."
)
PLAN_AUTH = frozenset({"claude.ai", "oauth_token"})
API_AUTH = frozenset({"api_key", "api_key_helper"})
_VERSION = re.compile(r"(\d+)\.(\d+)\.(\d+)")
# Flags this provider needs. An older CLI that lacks them is refused.
MIN_VERSION = (2, 1, 259)

TOOL_PREAMBLE = (
    "You are running inside Freefall through the Claude Code CLI. You have no tools. "
    "Reply with this turn's Freefall command lines only, one command per line, in the "
    "Freefall grammar from your instructions (for example: press cmd+t, click 412 230, "
    'type "hello", done "summary"). Freefall checks every line with its safety gate '
    "before anything happens. Do not explain, do not use markdown, and do not call tools.\n\n"
)

AUTH_OR_LIMIT = re.compile(
    r"not (logged|signed) in|please (log|sign) in|unauthorized|authentication|"
    r"rate.?limit|usage limit|quota|overloaded|429|limit reached|try again later",
    re.I,
)


def is_auth_or_limit(exc: BaseException) -> bool:
    """True when a plan provider failed because of sign-in or a plan limit."""
    text = str(exc)
    status = getattr(exc, "status", None)
    return status in (401, 403, 429) or bool(AUTH_OR_LIMIT.search(text))


def _claude_names(env: dict[str, str]) -> list[str]:
    if not chatgpt._windows():
        return ["claude"]
    pathext = [e.strip().lower() for e in (env.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";")]
    return [f"claude{e}" for e in dict.fromkeys(pathext) if e in chatgpt._WIN_EXTS]


def _candidate_dirs(home: Path) -> list[str]:
    dirs = list(chatgpt._candidate_dirs(home))
    extra = str(home / ".claude" / "local")
    if extra not in dirs:
        dirs.append(extra)
    return dirs


def find_claude(
    config: Any = None,
    env: dict[str, str] | None = None,
    home: Path | None = None,
    works: Callable[[str, float], bool] | None = None,
) -> str | None:
    """Absolute path to the user's Claude Code CLI, or None. Never installs."""
    if chatgpt.ownership_issue():
        return None
    env = chatgpt.with_gui_path(dict(os.environ if env is None else env), home)
    home = home or Path.home()
    explicit = (getattr(config, "claude_bin", "") or env.get("FREEFALL_CLAUDE_BIN") or "").strip()
    if explicit:
        p = os.path.expanduser(explicit)
        return chatgpt.trusted_executable(p) if os.path.isabs(p) else None
    seen: set[str] = set()
    found: list[str] = []
    real: set[str] = set()
    names = _claude_names(env)
    for folder in [*_candidate_dirs(home), *chatgpt._path_dirs(env)]:
        if folder in seen or not chatgpt._safe_owner(Path(folder)):
            continue
        seen.add(folder)
        for name in names:
            exe = chatgpt.trusted_executable(os.path.join(folder, name))
            same = exe and os.path.normcase(os.path.realpath(exe))
            if exe and same not in real:
                real.add(same)
                found.append(exe)
    if len(found) <= 1:
        return found[0] if found else None
    probe = works or (lambda exe, timeout: answers_version(exe, timeout))
    end = __import__("time").monotonic() + chatgpt.PROBE_BUDGET
    for exe in found:
        left = end - __import__("time").monotonic()
        if left <= 0:
            break
        if probe(exe, left):
            return exe
    return found[0]


def answers_version(claude: str, timeout: float = chatgpt.PROBE_BUDGET) -> bool:
    r = _run([claude, "--version"], timeout=timeout)
    return r is not None and r.returncode == 0


def parse_version(text: str) -> tuple[int, int, int] | None:
    m = _VERSION.search(text or "")
    return (int(m.group(1)), int(m.group(2)), int(m.group(3))) if m else None


def _run(argv: list[str], timeout: float = 15):
    """Run a Claude CLI command with a trimmed environment (no API keys)."""
    import subprocess

    try:
        p = subprocess.Popen(
            argv,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            errors="replace",
            env=child_env(argv[0]),
            cwd=str(Path.home()),
            start_new_session=not chatgpt._windows(),
        )
    except (OSError, subprocess.SubprocessError):
        return None
    try:
        out, err = p.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        chatgpt.kill_tree(p)
        try:
            p.communicate(timeout=1)
        except subprocess.TimeoutExpired:
            pass
        return None
    return subprocess.CompletedProcess(argv, p.returncode, out, err)


def login_status(claude: str, run: Callable[..., Any] = _run) -> str:
    """ "plan", "api-key", "signed-out" or "unknown". Runs `claude auth status`
    and classifies the JSON; the output itself is never returned or printed."""
    r = run([claude, "auth", "status"])
    if r is None:
        return "unknown"
    text = f"{r.stdout or ''}\n{r.stderr or ''}"
    start, end = text.find("{"), text.rfind("}")
    try:
        data = json.loads(text[start : end + 1]) if start >= 0 < end else None
    except ValueError:
        data = None
    if not isinstance(data, dict) or not isinstance(data.get("loggedIn"), bool):
        return "signed-out" if r.returncode != 0 else "unknown"
    if not data["loggedIn"]:
        return "signed-out"
    method = str(data.get("authMethod") or "").strip().lower()
    if method in API_AUTH:
        return "api-key"
    if method in PLAN_AUTH or method == "":
        # Older CLIs omit authMethod; a logged-in Claude account is treated as the plan.
        return "plan"
    if method == "none":
        return "signed-out"
    return "unknown"


def child_env(claude: str, env: dict[str, str] | None = None, home: Path | None = None) -> dict[str, str]:
    """Trimmed environment: Claude's own config dir, never API keys."""
    env = os.environ if env is None else env
    out = chatgpt.child_env(claude, env, home)
    if "CLAUDE_CONFIG_DIR" in env:
        out["CLAUDE_CONFIG_DIR"] = env["CLAUDE_CONFIG_DIR"]
    return out


def launch_argv(
    claude: str, *, model: str = "", effort: str = "low", system_prompt_file: str | None = None
) -> list[str]:
    """The locked-down `claude -p` command line."""
    argv = [
        claude,
        "-p",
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
        "stream-json",
        "--input-format",
        "stream-json",
        "--verbose",
        "--include-partial-messages",
    ]
    if effort:
        argv += ["--effort", effort]
    if model:
        argv += ["--model", model]
    if system_prompt_file:
        argv += ["--system-prompt-file", system_prompt_file]
    return argv


def build_user_message(messages: Sequence[Message], images: Sequence[Frame]) -> dict:
    """One stream-json user message. Images stay in memory as base64."""
    system = "\n\n".join(m.content for m in messages if m.role == "system" and m.content)
    convo = [m for m in messages if m.role != "system" and m.content]
    if len(convo) == 1:
        text = convo[0].content
    else:
        text = "\n\n".join(f"[{m.role}]\n{m.content}" for m in convo)
    content: list[dict] = []
    for frame in images:
        content.append(
            {
                "type": "image",
                "source": {"type": "base64", "media_type": frame.mime, "data": frame.b64()},
            }
        )
    content.append({"type": "text", "text": text or "Look at the screen and choose the next commands."})
    return {
        "type": "user",
        "message": {"role": "user", "content": content},
        "parent_tool_use_id": None,
        "system": TOOL_PREAMBLE + system,
    }


def _blocks_text(content: Any) -> str:
    if isinstance(content, str):
        return content
    if not isinstance(content, list):
        return ""
    parts = []
    for block in content:
        if isinstance(block, dict) and block.get("type") == "text":
            parts.append(str(block.get("text") or ""))
        elif isinstance(block, dict) and block.get("type") in ("tool_use", "tool_result", "server_tool_use"):
            raise ProviderError(
                f"Claude started a {block.get('type')} step, which Freefall does not allow; the step was stopped"
            )
    return "".join(parts)


class ClaudePlanProvider:
    """Plans with the user's Claude plan through their own Claude Code CLI."""

    supports_images = True
    supports_audio_in = False
    coordinate_space = "pixels"

    def __init__(
        self,
        model: str = "",
        *,
        claude_bin: str | None = None,
        workdir: str | None = None,
        effort: str = "low",
        argv: list[str] | None = None,
        runner: Callable[..., Any] | None = None,
        turn_timeout_s: float = 90.0,
        skip_auth_check: bool = False,
    ):
        self.model = "" if model in ("", "default") else model
        self.name = f"claude-plan:{self.model or 'default'}"
        self.claude_bin = claude_bin
        self.workdir = workdir
        self.effort = effort
        self._argv = argv
        self._runner = runner
        self.turn_timeout_s = turn_timeout_s
        self.skip_auth_check = skip_auth_check
        self.timing = StreamTiming()

    def _bin(self) -> str:
        if not self.claude_bin:
            raise ProviderError(chatgpt.ownership_issue() or INSTALL_HINT)
        return self.claude_bin

    def _check_ready(self) -> None:
        claude = self._bin()
        if self.skip_auth_check:
            return
        version_out = _run([claude, "--version"])
        version = parse_version((version_out.stdout if version_out else "") or "")
        if version is not None and version < MIN_VERSION:
            raise ProviderError(
                f"this Claude Code CLI is {'.'.join(map(str, version))}, which is too old for Freefall's lockdown. "
                "Update Claude Code (`claude update`) and try again."
            )
        state = login_status(claude)
        if state == "signed-out":
            raise ProviderError(f"the Claude Code CLI is not signed in. {SIGN_IN_HINT}")
        if state == "api-key":
            raise ProviderError(f"the Claude Code CLI is signed in with an API key, not a Claude plan. {SIGN_IN_HINT}")
        if state != "plan":
            raise ProviderError(
                f"could not tell whether the Claude Code CLI is signed in with a Claude plan. {SIGN_IN_HINT}"
            )

    async def warm(self) -> None:
        """Confirm the CLI is there and signed in. Nothing about the screen is sent."""
        await asyncio.to_thread(self._check_ready)

    def _system_file(self, text: str) -> str | None:
        if not self.workdir:
            return None
        folder = Path(self.workdir)
        folder.mkdir(mode=0o700, parents=True, exist_ok=True)
        path = folder / "system-prompt.txt"
        path.write_text(text, encoding="utf-8")
        os.chmod(path, 0o600)
        return str(path)

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        self.timing = StreamTiming()
        await asyncio.to_thread(self._check_ready)
        payload = build_user_message(messages, images)
        system = str(payload.pop("system"))
        prompt_file = await asyncio.to_thread(self._system_file, system)
        argv = self._argv or launch_argv(
            self._bin(), model=self.model, effort=self.effort, system_prompt_file=prompt_file
        )
        cwd = self.workdir or str(Path.home())
        if self.workdir:
            Path(self.workdir).mkdir(mode=0o700, parents=True, exist_ok=True)
        env = child_env(argv[0])
        runner = self._runner
        if runner is not None:
            async for chunk in runner(argv, payload, cwd, env, self):
                yield chunk
            return
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv,
                cwd=cwd,
                env=env,
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                limit=32 * 1024 * 1024,
                start_new_session=not chatgpt._windows(),
            )
        except OSError as exc:
            raise ProviderError(f"could not start the Claude Code CLI ({exc.strerror or exc})") from exc
        assert proc.stdin and proc.stdout
        try:
            proc.stdin.write((json.dumps(payload, separators=(",", ":")) + "\n").encode())
            await proc.stdin.drain()
            proc.stdin.close()
            self.timing.mark_headers()
            deadline = asyncio.get_running_loop().time() + self.turn_timeout_s
            saw_text = False
            result_text = ""
            while True:
                if deadline - asyncio.get_running_loop().time() <= 0:
                    raise TimeoutError
                async with asyncio.timeout_at(deadline):
                    line = await proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(msg, dict):
                    continue
                kind = msg.get("type")
                if kind == "stream_event":
                    event = msg.get("event") or {}
                    delta = (event.get("delta") or {}) if isinstance(event, dict) else {}
                    if event.get("type") == "content_block_start":
                        block = event.get("content_block") or {}
                        if isinstance(block, dict) and block.get("type") in ("tool_use", "server_tool_use"):
                            raise ProviderError(
                                "Claude started a tool, which Freefall does not allow; the step was stopped"
                            )
                    if delta.get("type") == "text_delta" and delta.get("text"):
                        self.timing.mark_token()
                        saw_text = True
                        yield str(delta["text"])
                elif kind == "assistant":
                    message = msg.get("message") or {}
                    text = _blocks_text(message.get("content"))
                    if text and not saw_text:
                        self.timing.mark_token()
                        saw_text = True
                        yield text if text.endswith("\n") else text + "\n"
                elif kind == "result":
                    if msg.get("is_error") or msg.get("subtype") not in (None, "success"):
                        err = str(msg.get("result") or msg.get("error") or msg.get("subtype") or "unknown")
                        raise ProviderError(f"Claude error: {err[:300]}")
                    result_text = str(msg.get("result") or "")
                    usage = msg.get("usage") or {}
                    if isinstance(usage, dict):
                        self.timing.input_tokens = usage.get("input_tokens", self.timing.input_tokens)
                        self.timing.output_tokens = usage.get("output_tokens", self.timing.output_tokens)
                    break
                elif kind == "error":
                    raise ProviderError(f"Claude error: {str(msg.get('error') or msg)[:300]}")
            if not saw_text and result_text.strip():
                self.timing.mark_token()
                yield result_text.strip() + "\n"
            rc = await proc.wait()
            if rc not in (0, None) and not saw_text and not result_text.strip():
                err = b""
                if proc.stderr:
                    err = await proc.stderr.read()
                tail = err.decode("utf-8", "replace").strip()[-300:]
                raise ProviderError("the Claude Code CLI failed" + (f": {tail}" if tail else ""))
        except TimeoutError as exc:
            raise ProviderError(f"the Claude turn took longer than {self.turn_timeout_s:.0f} s") from exc
        finally:
            if proc.returncode is None:
                chatgpt.kill_tree(proc)
                try:
                    await proc.wait()
                except ProcessLookupError:
                    pass
            self.timing.mark_done()


def create(model: str, config: Any) -> ClaudePlanProvider:
    data_dir = Path(getattr(config, "data_dir", "") or Path.home() / ".freefall").expanduser()
    return ClaudePlanProvider(
        model,
        claude_bin=find_claude(config),
        workdir=str(data_dir / "claude-plan-workdir"),
        effort=getattr(config, "claude_effort", "low"),
    )
