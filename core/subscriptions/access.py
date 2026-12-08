"""Кому видны и продаются подписки: режим off | staff | on.

SUBSCRIPTIONS_MODE из окружения (по умолчанию off), сверху — правка из админки
(runtime «subscriptions_mode»), как у Creative Studio. off — подписок нет нигде
(уже купленные работают до конца срока), staff — видят и покупают только
сотрудники (проверка перед запуском), on — все.
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.db import transaction

logger = logging.getLogger(__name__)

MODES = ("off", "staff", "on")
RUNTIME_MODE_KEY = "subscriptions_mode"


def settings_mode() -> str:
    mode = str(getattr(settings, "SUBSCRIPTIONS_MODE", "off") or "off").strip().lower()
    return mode if mode in MODES else "off"


def runtime_mode() -> str:
    """Правка из админки или "" (не задана / не прочиталась)."""
    try:
        from adminapi.runtime import get_runtime

        with transaction.atomic():
            value = str(get_runtime(RUNTIME_MODE_KEY, "") or "").strip().lower()
        return value if value in MODES else ""
    except Exception:  # noqa: BLE001 — режим не должен ронять страницу
        logger.debug("subscriptions: правка subscriptions_mode не прочиталась", exc_info=True)
        return ""


def mode() -> str:
    return runtime_mode() or settings_mode()


def can_buy(user, current: str | None = None) -> bool:
    """on — все вошедшие; staff — только сотрудники; off — никто."""
    current = current or mode()
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if current == "on":
        return True
    if current == "staff":
        return bool(getattr(user, "is_staff", False))
    return False


def visible_to(user, current: str | None = None) -> bool:
    """Показывать ли тарифы: при on — всем, даже без входа (витрина /pricing)."""
    current = current or mode()
    if current == "on":
        return True
    return can_buy(user, current)
