"""Try one subscription planner, then the other, on sign-in or plan-limit errors.

Used when the user picked a ChatGPT or Claude plan and the other plan is
also available. Fallback happens only before any command line is yielded, so
a half-finished turn never mixes two models. Lockdown failures never fall
back: those stop the step.
"""

from __future__ import annotations

from typing import AsyncIterator, Sequence

from .base import Frame, Message, ProviderError, StreamTiming, ToolSpec
from .claude_plan import is_auth_or_limit


class PlanFallbackProvider:
    """Primary plan provider, with one fallback plan provider."""

    def __init__(self, primary, fallback):
        self.primary = primary
        self.fallback = fallback
        self.name = primary.name
        self.supports_images = primary.supports_images
        self.supports_audio_in = getattr(primary, "supports_audio_in", False)
        self.coordinate_space = getattr(primary, "coordinate_space", "pixels")
        self.timing = StreamTiming()

    async def warm(self) -> None:
        warm = getattr(self.primary, "warm", None)
        if callable(warm):
            try:
                await warm()
            except ProviderError:
                other = getattr(self.fallback, "warm", None)
                if callable(other):
                    await other()

    async def stream(
        self,
        messages: list[Message],
        *,
        images: Sequence[Frame] = (),
        tools: Sequence[ToolSpec] = (),
        max_tokens: int = 800,
    ) -> AsyncIterator[str]:
        yielded = False
        try:
            async for chunk in self.primary.stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                yielded = True
                yield chunk
            self.timing = getattr(self.primary, "timing", self.timing)
            return
        except ProviderError as exc:
            if yielded or not is_auth_or_limit(exc):
                raise
            first = exc
        try:
            async for chunk in self.fallback.stream(messages, images=images, tools=tools, max_tokens=max_tokens):
                yield chunk
            self.timing = getattr(self.fallback, "timing", self.timing)
            self.name = self.fallback.name
        except ProviderError as second:
            raise ProviderError(f"{first}; then {second}") from second

    def __getattr__(self, name: str):
        return getattr(self.primary, name)
