"""Недели подписок: закрыть прошедшие (остаток нормы сгорает) и начислить новые."""
from __future__ import annotations

import logging

from celery import shared_task
from django.core.cache import cache

from .service import roll_due

logger = logging.getLogger("subscriptions")
LOCK = "subscriptions:roll:lock"


@shared_task(name="subscriptions.tasks.roll_weeks")
def roll_weeks() -> dict:
    if not cache.add(LOCK, "1", timeout=240):
        return {"status": "busy"}
    try:
        stats = roll_due()
        if stats["users"] or stats["failed"]:
            logger.info("subscriptions: недели %s", stats)
        return {"status": "ok", **stats}
    finally:
        cache.delete(LOCK)
