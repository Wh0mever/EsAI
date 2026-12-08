# -*- coding: utf-8 -*-
"""Видеомодели, которых нет в каталоге OpenRouter, не предлагаем (08.12.2026).

OpenRouter 24.11 снял Kling 3.0 / 3.0 Pro и Wan 2.7, а в списке моделей сайта
и бота они провисели две недели: человек выбирал модель, а запуск падал у
провайдера. Видеостудия такие модели прятала и раньше (vstudio/caps.for_model),
общий список моделей и список мультстудии — нет.

Теперь видеомодели, которой нет в каталоге /videos/models, на сайте и в боте не
видно, запуск отклоняется понятным отказом (model_unavailable, без списания), а
в админке у неё метка «нет у OpenRouter». Строка в базе не меняется: модель
вернётся сама, как только снова появится в каталоге.

Публичный список не ждёт OpenRouter: каталог берём только из кэша (копия на
час или последняя удачная на неделю), а свежим его держит задача
ai.tasks.refresh_video_catalog. Пока копии нет или она подозрительно короткая,
не прячем ничего: лучше показать лишнее, чем из-за сбоя спрятать все видео.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

# Ключи кэша каталога — те же, что у ai.handlers._load_video_catalog.
FRESH_KEY = "or_video_models"
LAST_GOOD_KEY = "or_video_models:last_good"
# Меньше — почти наверняка обрывок ответа, а не настоящий каталог (в нём 30+ моделей).
MIN_CATALOG = 5

MODEL_GONE_ERROR = ("Эта модель сейчас недоступна у провайдера — выберите другую. "
                    "Кредиты не списаны.")
MODEL_GONE_CODE = "model_unavailable"


def _ids(data) -> frozenset | None:
    if not isinstance(data, list):
        return None
    ids = frozenset(str(m.get("id")).strip() for m in data if isinstance(m, dict) and m.get("id"))
    return ids if len(ids) >= MIN_CATALOG else None


def listed_video_ids(*, fetch: bool = False) -> frozenset | None:
    """id видеомоделей каталога OpenRouter; None — каталог неизвестен, прятать нечего.

    fetch=False — только кэш, без похода в сеть (публичные списки моделей).
    fetch=True — как у цены видео: кэш, а при промахе запрос к OpenRouter
    (запуск генерации, админка).
    """
    try:
        if fetch:
            from .handlers import _load_video_catalog

            return _ids(_load_video_catalog())
        from django.core.cache import cache

        return _ids(cache.get(FRESH_KEY)) or _ids(cache.get(LAST_GOOD_KEY))
    except Exception:
        logger.warning("video listing: каталог не прочитался", exc_info=True)
        return None


def is_video(model) -> bool:
    return (getattr(model, "category", "") == "video"
            or getattr(model, "cartoon_stage", "") == "video")


def gone(model, ids: frozenset | None) -> bool:
    """Видеомодель снята у OpenRouter: каталог известен, а её в нём нет."""
    if ids is None or model is None or not is_video(model):
        return False
    return str(getattr(model, "openrouter_id", "") or "").strip() not in ids


def visible(models, *, fetch: bool = False) -> list:
    """Модели без снятых у OpenRouter видео — для списков, которые видят люди."""
    rows = list(models)
    ids = listed_video_ids(fetch=fetch)
    if ids is None:
        return rows
    return [m for m in rows if not gone(m, ids)]


def refusal() -> dict:
    """Отказ запуска снятой модели (чат, очередь бота)."""
    return {"error": MODEL_GONE_ERROR, "error_code": MODEL_GONE_CODE}
