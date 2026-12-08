"""Что даёт тариф в настоящих генерациях: «≈ 10 видео Seedance 2.0 · 720p · 5 сек в неделю».

ТЗ Fara (08.12, п. 5): человек должен видеть, сколько видео и других генераций он
получает, а не только кредиты. Цены — те же, что спишутся на деле: видео —
ai.video_cost.video_credits (таблица «от N кр» видеостудии), картинки и текст —
plans.credit_value (калькулятор «На что хватит?» у пакетов). Модель снята или
выключена — пример просто не показываем.
"""
from __future__ import annotations

import logging
import math
from decimal import Decimal

from django.core.cache import cache

logger = logging.getLogger("subscriptions")

CACHE_KEY = "subscriptions:examples:v1"
CACHE_TTL = 600

# (вид, модель OpenRouter, качество, секунды) — по одному примеру на строку карточки.
EXAMPLES = (
    ("video", "bytedance/seedance-2.0", "720p", 5),
    ("video", "bytedance/seedance-2.0-mini", "480p", 5),
    ("video", "x-ai/grok-imagine-video-1.5-lite", "720p", 5),
    ("image", "google/gemini-2.5-flash-image", "", 0),
    ("image", "black-forest-labs/flux.2-pro", "", 0),
    ("text", "openai/gpt-5.4-mini", "", 0),
)


def _model(openrouter_id: str):
    from ai.models import GPTModels
    from ai.video_listing import gone, is_video, listed_video_ids

    model = GPTModels.objects.filter(openrouter_id=openrouter_id, is_active=True).first()
    if model is None:
        return None
    if is_video(model) and gone(model, listed_video_ids()):
        return None
    return model


def _video_unit(model, resolution: str, seconds: int) -> int | None:
    from ai.handlers import _openrouter_video_catalog
    from ai.video_cost import video_credits

    spec = _openrouter_video_catalog(str(model.openrouter_id)) or {}
    if spec:
        resolutions = [str(r) for r in (spec.get("supported_resolutions") or [])]
        durations = [int(d) for d in (spec.get("supported_durations") or []) if str(d).isdigit()]
        if resolutions and resolution not in resolutions:
            return None
        if durations and seconds not in durations:
            return None
    return int(video_credits(model, spec, resolution, seconds))


def unit_prices() -> list[dict]:
    """Цена одной генерации каждого примера в кредитах (кэш 10 минут)."""
    cached = cache.get(CACHE_KEY)
    if cached is not None:
        return cached
    from plans.credit_value import credits_per_unit

    out = []
    for kind, openrouter_id, resolution, seconds in EXAMPLES:
        try:
            model = _model(openrouter_id)
            if model is None:
                continue
            if kind == "video":
                unit = _video_unit(model, resolution, seconds)
            else:
                value = credits_per_unit(kind, model=model)
                # Списание за ответ или картинку — целыми кредитами, вверх.
                unit = math.ceil(Decimal(value)) if value else None
        except Exception:  # noqa: BLE001 — один пример не должен ронять витрину
            logger.warning("subscriptions: пример %s не посчитан", openrouter_id, exc_info=True)
            continue
        if not unit or unit <= 0:
            continue
        out.append({"kind": kind, "model": model.name, "resolution": resolution or "",
                    "seconds": int(seconds or 0), "credits": unit})
    cache.set(CACHE_KEY, out, CACHE_TTL)
    return out


def examples_for(weekly_credits: int, monthly_credits: int, units: list[dict] | None = None) -> list[dict]:
    """Примеры для карточки тарифа: сколько таких генераций в неделю и в месяц."""
    units = unit_prices() if units is None else units
    rows = []
    for unit in units:
        per_week = int(weekly_credits) // unit["credits"]
        if per_week < 1:
            continue
        rows.append({**unit, "per_week": per_week, "per_month": int(monthly_credits) // unit["credits"]})
    return rows


def invalidate() -> None:
    cache.delete(CACHE_KEY)
