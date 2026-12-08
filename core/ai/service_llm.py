# -*- coding: utf-8 -*-
"""Служебные текстовые модели OpenRouter: основная из настроек + запасные.

Зачем. 01.12.2026 OpenRouter снял google/gemini-2.5-flash. Она стояла значением
по умолчанию в настройках и прямо в коде, запасной не было, — и неделю не
работали озвучка всего мультфильма, «своя сцена», описание героя по фото,
память чата и сжатие промпта видеостудии (люди видели английскую ошибку
Cloudflare вместо нашей).

Теперь служебный вызов идёт по цепочке: модель из настройки (STUDIO_SCENE_MODEL,
VSTUDIO_ASSIST_MODEL, …), затем LLM_FALLBACK_MODELS. Ответ «такой модели больше
нет» функцию не роняет: в лог уходит ERROR (его видно) и пробуется следующая
модель. Остальные сбои (сеть, лимиты, 5xx) — как раньше, без перебора: другая
модель там не поможет, а ожидание человека удвоится.

requests.post вызывается как атрибут модуля: тесты подменяют его
patch("cartoon.services.requests.post") и т. п. — подмена действует и здесь.
"""
from __future__ import annotations

import logging

import requests
from django.conf import settings

logger = logging.getLogger(__name__)

# Тот же класс и та же цена, что у снятой 2.5-flash ($0.30 / $2.50 за 1M), новее,
# со зрением и JSON-ответом. Проверена запросом 08.12.2026.
DEFAULT_SERVICE_MODEL = "google/gemini-3.5-flash-lite"
DEFAULT_FALLBACKS = ("google/gemini-3.1-flash-lite", "google/gemini-2.5-flash-lite")


def model_chain(setting: str) -> list[str]:
    """[модель из настройки, *запасные] без повторов и пустых строк."""
    primary = str(getattr(settings, setting, "") or "").strip() or DEFAULT_SERVICE_MODEL
    raw = getattr(settings, "LLM_FALLBACK_MODELS", None)
    fallbacks = list(raw) if raw else list(DEFAULT_FALLBACKS)
    chain: list[str] = []
    for model in [primary, *fallbacks]:
        model = str(model or "").strip()
        if model and model not in chain:
            chain.append(model)
    return chain


def model_gone(status, text) -> bool:
    """Ответ OpenRouter значит «этой модели нет» (снята, опечатка в id), а не другой сбой."""
    try:
        status = int(status)
    except (TypeError, ValueError):
        return False
    if status not in (400, 404, 410):
        return False
    low = str(text or "").lower()
    if "no longer available" in low or "no endpoints found" in low:
        return True
    return "model" in low and any(mark in low for mark in (
        "not a valid model", "model not found", "does not exist", "unknown model"))


def _log_gone(setting: str, model: str, status, nxt: str | None) -> None:
    logger.error("служебная модель %s снята у OpenRouter (%s, http %s) — %s",
                 model, setting, status, f"пробую {nxt}" if nxt else "запасных больше нет")


def post_chat(body: dict, *, setting: str, timeout, cfg: dict | None = None,
              headers: dict | None = None):
    """POST /chat/completions по цепочке моделей → requests.Response.

    Возвращает первый ответ, который не «модели нет»; если снятыми оказались все —
    последний такой ответ (вызывающий код обработает его как обычный HTTP-сбой).
    Исключения сети пробрасываются как есть.
    """
    if cfg is None:
        from ai.handlers import _openrouter_config

        cfg = _openrouter_config()
    url = f"{str(cfg.get('base_url') or '').rstrip('/')}/chat/completions"
    hdrs = headers or {"Authorization": f"Bearer {cfg.get('api_key')}", "Content-Type": "application/json"}
    chain = model_chain(setting)
    response = None
    for i, model in enumerate(chain):
        response = requests.post(url, json={**body, "model": model}, headers=hdrs, timeout=timeout)
        if not model_gone(getattr(response, "status_code", 0), (getattr(response, "text", "") or "")[:800]):
            if i:
                logger.warning("служебный вызов %s выполнен запасной моделью %s", setting, model)
            return response
        _log_gone(setting, model, response.status_code, chain[i + 1] if i + 1 < len(chain) else None)
    return response


def create_completion(client, *, setting: str, **kwargs):
    """То же для клиента openai (память чата, сводка контекста): перебор только на «модели нет»."""
    chain = model_chain(setting)
    for i, model in enumerate(chain):
        try:
            result = client.chat.completions.create(model=model, **kwargs)
        except Exception as exc:  # noqa: BLE001 — разбираем ниже, чужое пробрасываем
            status = getattr(exc, "status_code", None)
            text = " ".join(str(part) for part in (getattr(exc, "message", ""), getattr(exc, "body", ""), exc) if part)
            if status is None or not model_gone(status, text) or i + 1 >= len(chain):
                if status is not None and model_gone(status, text):
                    _log_gone(setting, model, status, None)
                raise
            _log_gone(setting, model, status, chain[i + 1])
            continue
        if i:
            logger.warning("служебный вызов %s выполнен запасной моделью %s", setting, model)
        return result
    raise RuntimeError("пустая цепочка моделей")  # недостижимо: в цепочке всегда есть модель
