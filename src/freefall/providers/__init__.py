"""Provider registry: "vendor:model" -> Provider instance (lazy imports)."""

from __future__ import annotations

import importlib
import inspect
from typing import Any

from ..config import Config, ConfigError, split_spec
from .base import Frame, Message, Provider, ProviderError, StreamTiming, ToolSpec

__all__ = ["get_provider", "VENDORS", "Provider", "Message", "Frame", "ToolSpec", "StreamTiming", "ProviderError"]

# vendor alias -> module name inside freefall.providers
VENDORS: dict[str, str] = {
    "openai": "openai_responses",
    "openai-responses": "openai_responses",
    "openai-realtime": "openai_realtime",
    "realtime": "openai_realtime",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "gemini": "gemini",
    "google": "gemini",
    "gemini-live": "gemini_live",
    "gemini-computer-use": "gemini_computer_use",
    "openrouter": "openrouter",
    "deepseek": "deepseek",
    "vercel": "vercel",
    "openai-compatible": "openai_compatible",
    "ollama": "openai_compatible",
    "lmstudio": "openai_compatible",
    "vllm": "openai_compatible",
    "chatgpt": "chatgpt",
    "codex": "chatgpt",
    "claude-plan": "claude_plan",
    "claude-code": "claude_plan",
    "fake": "fake",
}

PLAN_VENDORS = frozenset({"chatgpt", "codex", "claude-plan", "claude-code"})
_PLAN_SPEC = {
    "chatgpt": "chatgpt:",
    "codex": "chatgpt:",
    "claude-plan": "claude-plan:",
    "claude-code": "claude-plan:",
}


def instantiate(module: Any, suffix: str, rest: str, config: Config, **extra: Any) -> Any:
    """Call module.create(rest, config) or fall back to a `*<suffix>` class."""
    create = getattr(module, "create", None)
    if callable(create):
        return create(rest, config, **extra) if extra else create(rest, config)
    for _, cls in inspect.getmembers(module, inspect.isclass):
        if cls.__module__ == module.__name__ and cls.__name__.endswith(suffix):
            params = inspect.signature(cls).parameters
            kwargs: dict[str, Any] = {}
            if "model" in params:
                kwargs["model"] = rest
            if "config" in params:
                kwargs["config"] = config
            kwargs.update({k: v for k, v in extra.items() if k in params})
            return cls(**kwargs)
    raise ValueError(f"{module.__name__} has no create() or *{suffix} class")


def spec_problem(spec: str) -> str | None:
    """Why a provider spec can never make a provider (an unknown vendor, a
    vendor without a model), or None. Builds nothing and needs no key."""
    vendor, model = split_spec(spec)
    if VENDORS.get(vendor) is None:
        return f"unknown provider vendor {vendor!r}; known: {', '.join(sorted(VENDORS))}"
    if not model and vendor not in ("fake", "chatgpt", "codex", "claude-plan", "claude-code"):
        return f"provider spec {spec!r} needs a model, e.g. {vendor}:<model>"
    return None


def get_provider(spec: str, config: Config | None = None) -> Provider:
    config = config or Config()
    if why := spec_problem(spec):
        raise ConfigError(why)
    vendor, model = split_spec(spec)
    mod_name = VENDORS[vendor]
    try:
        module = importlib.import_module(f"{__name__}.{mod_name}")
    except ModuleNotFoundError as exc:
        raise ConfigError(f"provider {vendor!r} is not available in this build ({exc.name})") from exc
    extra = {"vendor": vendor} if mod_name == "openai_compatible" else {}
    provider = instantiate(module, "Provider", model, config, **extra)
    return _maybe_plan_fallback(vendor, provider, config)


def _instantiate_plan(vendor: str, config: Config):
    spec = _PLAN_SPEC[vendor]
    v, model = split_spec(spec)
    module = importlib.import_module(f"{__name__}.{VENDORS[v]}")
    return instantiate(module, "Provider", model, config)


def _maybe_plan_fallback(vendor: str, provider, config: Config):
    """When a plan is selected, fall back to the other signed-in plan on auth or limit errors."""
    if vendor not in PLAN_VENDORS or not getattr(config, "subscription_fallback", True):
        return provider
    order = [str(x).strip().lower() for x in (getattr(config, "subscription_order", None) or []) if str(x).strip()]
    if not order:
        order = ["chatgpt", "claude-plan"]
    primary = "chatgpt" if vendor in ("chatgpt", "codex") else "claude-plan"
    others = []
    for name in order:
        key = (
            "chatgpt"
            if name in ("chatgpt", "codex")
            else "claude-plan"
            if name in ("claude-plan", "claude-code")
            else ""
        )
        if key and key != primary and key not in others:
            others.append(key)
    if not others:
        others = ["claude-plan" if primary == "chatgpt" else "chatgpt"]
    other = others[0]
    try:
        fallback = _instantiate_plan(other, config)
    except Exception:  # noqa: BLE001  (a missing fallback never blocks the chosen plan)
        return provider
    if other == "chatgpt" and not getattr(fallback, "codex_bin", None):
        return provider
    if other == "claude-plan" and not getattr(fallback, "claude_bin", None):
        return provider
    from .plan_fallback import PlanFallbackProvider

    return PlanFallbackProvider(provider, fallback)
