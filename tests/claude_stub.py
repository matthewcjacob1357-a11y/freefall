"""A stand-in for the Claude Code CLI, for tests only. No model, no network.

Speaks the parts of the CLI Freefall uses: `--version`, `auth status`, and
`claude -p` with stream-json in and out. It refuses to run unless Freefall's
lockdown is on the command line: print mode, no tools, MCP ignored, sessions
not saved.

Environment (or a JSON settings file loaded by the test wrapper):
  CLAUDE_STUB_LOG    JSONL file: argv and every message received
  CLAUDE_STUB_MODE   lines (default) | text | tool | hang | signed-out | api-key |
                     rate-limit | old-version
  CLAUDE_STUB_LINES  JSON list of command lines
"""

from __future__ import annotations

import json
import os
import sys
import time

MODE = os.environ.get("CLAUDE_STUB_MODE", "lines")
LOG = os.environ.get("CLAUDE_STUB_LOG")
LINES = json.loads(os.environ.get("CLAUDE_STUB_LINES") or "null") or [
    "press cmd+t",
    'done "opened a new Safari tab"',
]


def log(entry):
    if LOG:
        with open(LOG, "a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry) + "\n")


def out(msg):
    sys.stdout.write(json.dumps(msg) + "\n")
    sys.stdout.flush()


REQUIRED = {
    "-p",
    "--bare",
    "--tools",
    "--disallowedTools",
    "--permission-mode",
    "--strict-mcp-config",
    "--mcp-config",
    "--no-session-persistence",
    "--output-format",
    "--input-format",
}


def locked_down(args: list[str]) -> str | None:
    missing = [f for f in REQUIRED if f not in args]
    if missing:
        return f"stub: refusing to start without {missing[0]}"
    if args[args.index("--tools") + 1] != "":
        return "stub: refusing to start with tools enabled"
    if args[args.index("--disallowedTools") + 1] != "*":
        return "stub: refusing to start without denying every tool"
    if args[args.index("--permission-mode") + 1] != "dontAsk":
        return "stub: refusing to start without dontAsk"
    if args[args.index("--output-format") + 1] != "stream-json":
        return "stub: output must be stream-json"
    if args[args.index("--input-format") + 1] != "stream-json":
        return "stub: input must be stream-json"
    mcp = args[args.index("--mcp-config") + 1]
    if "mcpServers" not in mcp:
        return "stub: mcp-config must be the empty server list"
    return None


def cli():
    args = sys.argv[1:]
    log({"argv": args, "cwd": os.getcwd(), "env": sorted(os.environ), "path": os.environ.get("PATH", "")})
    if args == ["--version"]:
        print("2.0.0 (Claude Code)" if MODE == "old-version" else "2.1.300 (Claude Code)")
        return 0
    if args[:2] == ["auth", "status"]:
        if MODE == "signed-out":
            print('{"loggedIn": false, "authMethod": "none"}')
            return 1
        if MODE == "api-key":
            print('{"loggedIn": true, "authMethod": "api_key"}')
            return 0
        print('{"loggedIn": true, "authMethod": "claude.ai", "subscriptionType": "max"}')
        return 0
    if "-p" in args or "--print" in args:
        why = locked_down(args)
        if why:
            print(why, file=sys.stderr)
            return 3
        return serve()
    print(f"stub: unsupported {args}", file=sys.stderr)
    return 2


def serve():
    raw = sys.stdin.readline()
    if not raw:
        return 1
    try:
        msg = json.loads(raw)
    except ValueError:
        print("stub: input is not JSON", file=sys.stderr)
        return 1
    log({"in": msg})
    if MODE == "hang":
        time.sleep(30)
        return 0
    if MODE == "rate-limit":
        out({"type": "result", "subtype": "error", "is_error": True, "result": "rate limit reached"})
        return 1
    if MODE == "tool":
        out(
            {
                "type": "stream_event",
                "event": {
                    "type": "content_block_start",
                    "content_block": {"type": "tool_use", "name": "Bash", "id": "t1"},
                },
            }
        )
        return 0
    text = "\n".join(LINES) + "\n"
    if MODE == "text":
        text = 'press cmd+t\ndone "typed as text"\n'
    # Images must arrive inline, never as a file path on disk.
    content = ((msg.get("message") or {}).get("content")) or []
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get("type") == "image":
                src = block.get("source") or {}
                if src.get("type") != "base64" or not src.get("data"):
                    print("stub: image was not inline base64", file=sys.stderr)
                    return 1
    for chunk in (text[:8], text[8:]):
        if chunk:
            out(
                {
                    "type": "stream_event",
                    "event": {"type": "content_block_delta", "delta": {"type": "text_delta", "text": chunk}},
                }
            )
    out(
        {
            "type": "result",
            "subtype": "success",
            "is_error": False,
            "result": text,
            "usage": {"input_tokens": 900, "output_tokens": 20},
        }
    )
    return 0


if __name__ == "__main__":
    sys.exit(cli())
