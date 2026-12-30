"""Try each provider in order (DeepSeek → OpenRouter → Anthropic by default)."""

from __future__ import annotations

import contextvars
import logging
import time
from collections.abc import Callable
from typing import Any

from app.providers.llm.base import ChatMessage, LLMError, LLMProvider, LLMResponse, ToolSpec

_ATTEMPT_OBSERVER: contextvars.ContextVar[Callable[..., None] | None] = contextvars.ContextVar(
    "fallback_attempt_observer", default=None
)


def set_fallback_observer(fn: Callable[..., None] | None) -> contextvars.Token:
    return _ATTEMPT_OBSERVER.set(fn)


def reset_fallback_observer(token: contextvars.Token) -> None:
    _ATTEMPT_OBSERVER.reset(token)

log = logging.getLogger(__name__)

COOLDOWN_SECONDS = 120.0
# A timeout costs the customer the whole wait (Gemini: 12 s, live 2026-12-22, when every Gemini call of the day
# failed), and a slow provider stays slow for a while; a fast "503 busy" costs half a second. So a timeout
# rests the provider much longer: low traffic means 2 minutes was over before the next customer wrote.
TIMEOUT_COOLDOWN_SECONDS = 900.0
# Free tiers (Groq: 8,000 tokens/min per model) say "try again in 11.5s". Waiting that long once
# beats sending the customer an apology (live 2026-10-21).
MAX_RATE_LIMIT_WAIT_S = 15.0


class FallbackLLM:
    """A provider made of other providers. A failure or a refusal moves on to the next
    one; the first usable answer wins. Raises LLMError only if every provider fails.

    A provider that just failed with a retryable error (timeout, overload, rate limit) is
    skipped for COOLDOWN_SECONDS, or TIMEOUT_COOLDOWN_SECONDS after a timeout. One reply takes 2–4 calls; without this, a slow model
    made the customer wait for its timeout on every call (over a minute, live 2026-10-20).
    If every provider is cooling down, they are all tried anyway rather than giving up.
    A rate limit that names its reset time ("try again in 11s") rests the provider only that
    long, and if every provider is rate-limited for at most MAX_RATE_LIMIT_WAIT_S, the chain
    waits once and tries again.
    """

    name = "fallback"

    def __init__(self, providers: list[LLMProvider], *, cooldown_s: float = COOLDOWN_SECONDS,
                 timeout_cooldown_s: float = TIMEOUT_COOLDOWN_SECONDS,
                 max_wait_s: float = MAX_RATE_LIMIT_WAIT_S,
                 monotonic: Callable[[], float] = time.monotonic,
                 sleep: Callable[[float], None] = time.sleep) -> None:
        if not providers:
            raise ValueError("FallbackLLM needs at least one provider")
        self.providers = providers
        self._cooldown_s = cooldown_s
        self._timeout_cooldown_s = timeout_cooldown_s
        self._max_wait_s = max_wait_s
        self._monotonic = monotonic
        self._sleep = sleep
        self._resting_until: dict[str, float] = {}

    def _order(self) -> list[LLMProvider]:
        now = self._monotonic()
        ready = [p for p in self.providers if self._resting_until.get(p.name, 0) <= now]
        resting = [p for p in self.providers if p not in ready]
        return ready + resting  # resting ones only get a turn if every ready one fails

    def complete(
        self,
        system: str,
        messages: list[ChatMessage],
        tools: list[ToolSpec] | None = None,
        max_tokens: int = 1024,
        allow_tool_calls: bool = True,
    ) -> LLMResponse:
        failures: list[str] = []
        refusal: LLMResponse | None = None
        observer = _ATTEMPT_OBSERVER.get()
        attempt_idx = 0
        for attempt in range(2):
            waits: list[float] = []
            for provider in self._order():
                attempt_idx += 1
                t0 = time.monotonic()
                try:
                    response = provider.complete(system, messages, tools, max_tokens, allow_tool_calls)
                except LLMError as exc:
                    lat_ms = int((time.monotonic() - t0) * 1000)
                    if observer is not None:
                        try:
                            observer(
                                provider=getattr(exc, "provider", None) or getattr(provider, "name", "unknown"),
                                model=getattr(provider, "model", "") or "",
                                status="failed",
                                error=str(exc),
                                latency_ms=lat_ms,
                                attempt_number=attempt_idx,
                                is_fallback=(attempt_idx > 1),
                                recovered_by_fallback=False,
                            )
                        except Exception:
                            pass
                    log.warning("LLM provider failed, trying next: %s", exc)
                    failures.append(str(exc))
                    if exc.retryable:
                        rest = (exc.retry_after if exc.retry_after is not None
                                else self._timeout_cooldown_s if getattr(exc, "timed_out", False) else self._cooldown_s)
                        self._resting_until[provider.name] = self._monotonic() + rest
                    if exc.retry_after is not None:
                        waits.append(exc.retry_after)
                    continue
                lat_ms = int((time.monotonic() - t0) * 1000)
                self._resting_until.pop(provider.name, None)
                if response.stop_reason == "refusal":
                    if observer is not None:
                        try:
                            u = getattr(response, "usage", None)
                            observer(
                                provider=getattr(response, "provider", "") or getattr(provider, "name", "unknown"),
                                model=getattr(response, "model", "") or "",
                                status="failed",
                                error="refusal",
                                input_tokens=int(u.input_tokens) if u is not None else None,
                                output_tokens=int(u.output_tokens) if u is not None else None,
                                cached_input_tokens=int(u.cached_input_tokens) if u is not None else None,
                                latency_ms=lat_ms,
                                attempt_number=attempt_idx,
                                is_fallback=(attempt_idx > 1),
                                recovered_by_fallback=False,
                            )
                        except Exception:
                            pass
                    log.warning("LLM provider %s refused, trying next", provider.name)
                    failures.append(f"[{provider.name}] refused")
                    refusal = response
                    continue
                if observer is not None:
                    try:
                        u = getattr(response, "usage", None)
                        observer(
                            provider=getattr(response, "provider", "") or getattr(provider, "name", "unknown"),
                            model=getattr(response, "model", "") or "",
                            status="success",
                            input_tokens=int(u.input_tokens) if u is not None else None,
                            output_tokens=int(u.output_tokens) if u is not None else None,
                            cached_input_tokens=int(u.cached_input_tokens) if u is not None else None,
                            latency_ms=lat_ms,
                            attempt_number=attempt_idx,
                            is_fallback=(attempt_idx > 1),
                            recovered_by_fallback=bool(failures),
                        )
                    except Exception:
                        pass
                if failures:
                    log.info("LLM answered by fallback provider %s", provider.name)
                return response
            if refusal is not None:
                return refusal  # every provider declined; the agent sends its safe reply
            wait = min(waits, default=None)
            if attempt or wait is None or wait > self._max_wait_s:
                break
            log.info("Every provider is rate-limited; waiting %.1f s and trying once more", wait)
            self._sleep(wait + 0.5)
        raise LLMError(self.name, "all providers failed: " + " | ".join(failures))
