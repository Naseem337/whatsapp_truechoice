"""Versioned AI provider pricing registry, deterministic cost estimation & error sanitization (Phase 10)."""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, ROUND_HALF_UP
from typing import Any


@dataclass(frozen=True)
class PricingRate:
    provider: str
    model: str
    billing_unit: str  # per_1m_tokens | per_minute | per_1m_chars
    currency: str
    input_rate_micros: int  # USD micros (1 USD = 1,000,000 micros) per billing unit
    output_rate_micros: int
    cached_input_rate_micros: int
    effective_from: str  # YYYY-MM-DD
    pricing_version: str
    source_ref: str


# Documented, versioned baseline pricing registry (USD micros per 1M tokens).
# Models not listed here report cost_status='unknown_pricing' (never fabricated or 0).
DEFAULT_PRICING_RATES: tuple[PricingRate, ...] = (
    PricingRate("deepseek", "deepseek-chat", "per_1m_tokens", "USD", 270_000, 1_100_000, 70_000, "2026-01-01", "v2026.12", "deepseek-api-docs"),
    PricingRate("deepseek", "deepseek-reasoner", "per_1m_tokens", "USD", 550_000, 2_190_000, 140_000, "2026-01-01", "v2026.12", "deepseek-api-docs"),
    PricingRate("anthropic", "claude-3-5-haiku-latest", "per_1m_tokens", "USD", 800_000, 4_000_000, 80_000, "2026-01-01", "v2026.12", "anthropic-pricing"),
    PricingRate("anthropic", "claude-sonnet-4-20250514", "per_1m_tokens", "USD", 3_000_000, 15_000_000, 300_000, "2026-01-01", "v2026.12", "anthropic-pricing"),
    PricingRate("gemini", "gemini-2.5-flash", "per_1m_tokens", "USD", 150_000, 600_000, 37_500, "2026-01-01", "v2026.12", "google-gemini-pricing"),
    PricingRate("gemini", "gemini-2.5-pro", "per_1m_tokens", "USD", 1_250_000, 10_000_000, 312_500, "2026-01-01", "v2026.12", "google-gemini-pricing"),
    PricingRate("groq", "llama-3.3-70b-versatile", "per_1m_tokens", "USD", 590_000, 790_000, 0, "2026-01-01", "v2026.12", "groq-pricing"),
    PricingRate("openrouter", "deepseek/deepseek-chat", "per_1m_tokens", "USD", 270_000, 1_100_000, 70_000, "2026-01-01", "v2026.12", "openrouter-pricing"),
)

_SECRET_RE = re.compile(
    r"(sk-[A-Za-z0-9_\-]{8,}|AIza[A-Za-z0-9_\-]{10,}|Bearer\s+[A-Za-z0-9\._\-]+|key=[A-Za-z0-9_\-]+)",
    re.IGNORECASE,
)


def sanitize_error_summary(raw: str) -> str:
    cleaned = _SECRET_RE.sub("[REDACTED]", raw or "")
    return cleaned.strip()[:240]


def classify_error_category(raw: str) -> str:
    low = (raw or "").lower()
    if "timeout" in low or "timed out" in low:
        return "timeout"
    if "429" in low or "rate" in low:
        return "rate_limit"
    if "503" in low or "unavailable" in low or "502" in low:
        return "provider_unavailable"
    if "fallback" in low or "exhausted" in low:
        return "fallback_exhausted"
    if "stt" in low or "transcrib" in low:
        return "voice_stt_failure"
    if "tts" in low or "synth" in low:
        return "voice_tts_failure"
    if "whatsapp" in low or "delivery" in low:
        return "whatsapp_delivery_failure"
    if "inventory" in low or "sheet" in low or "carlet" in low:
        return "inventory_failure"
    if "tool" in low:
        return "tool_failure"
    if "invalid" in low or "json" in low or "parse" in low:
        return "invalid_response"
    return "other"


def lookup_pricing_rate(
    provider: str,
    model: str,
    *,
    event_date: str = "",
    db_rates: list[dict[str, Any]] | None = None,
) -> PricingRate | None:
    p = (provider or "").strip().lower()
    m = (model or "").strip().lower()
    if not p or not m:
        return None
    d_str = (event_date or "")[:10] or "9999-12-31"
    candidates: list[PricingRate] = []
    for r in db_rates or ():
        if (r.get("provider") or "").strip().lower() == p and (r.get("model") or "").strip().lower() == m:
            if (r.get("effective_from") or "") <= d_str and int(r.get("active", 1)):
                candidates.append(
                    PricingRate(
                        provider=r["provider"],
                        model=r["model"],
                        billing_unit=r.get("billing_unit") or "per_1m_tokens",
                        currency=r.get("currency") or "USD",
                        input_rate_micros=int(r["input_rate_micros"]),
                        output_rate_micros=int(r.get("output_rate_micros") or 0),
                        cached_input_rate_micros=int(r.get("cached_input_rate_micros") or 0),
                        effective_from=r["effective_from"],
                        pricing_version=r["pricing_version"],
                        source_ref=r.get("source_ref") or "",
                    )
                )
    if not candidates:
        for r in DEFAULT_PRICING_RATES:
            if r.provider.lower() == p and r.model.lower() == m and r.effective_from <= d_str:
                candidates.append(r)
    if not candidates:
        return None
    candidates.sort(key=lambda x: (x.effective_from, x.pricing_version), reverse=True)
    return candidates[0]


def estimate_usage_cost_micros(
    *,
    provider: str,
    model: str,
    input_tokens: int | None,
    output_tokens: int | None,
    cached_input_tokens: int | None = None,
    usage_status: str = "recorded",
    event_date: str = "",
    db_rates: list[dict[str, Any]] | None = None,
) -> tuple[int | None, str, str]:
    """Return (estimated_usd_micros, cost_status, pricing_version).

    - Unknown usage returns (None, 'unknown_usage', '').
    - Missing pricing returns (None, 'unknown_pricing', '').
    - Cached input tokens are subtracted from total input_tokens so they are never double-counted.
    """
    if usage_status == "unknown" or input_tokens is None or output_tokens is None:
        return None, "unknown_usage", ""
    rate = lookup_pricing_rate(provider, model, event_date=event_date, db_rates=db_rates)
    if rate is None:
        return None, "unknown_pricing", ""
    cached = max(0, int(cached_input_tokens or 0))
    inp = max(0, int(input_tokens))
    out = max(0, int(output_tokens))
    non_cached_inp = max(0, inp - min(inp, cached))
    total_micros_decimal = (
        Decimal(non_cached_inp) * Decimal(rate.input_rate_micros)
        + Decimal(min(inp, cached)) * Decimal(rate.cached_input_rate_micros)
        + Decimal(out) * Decimal(rate.output_rate_micros)
    ) / Decimal(1_000_000)
    micros_int = int(total_micros_decimal.quantize(Decimal("1"), rounding=ROUND_HALF_UP))
    return micros_int, "estimated", rate.pricing_version
