# -*- coding: utf-8 -*-
"""Часовой бюджет писем: коды входа важнее всего остального.

Почтовый хостинг считает исходящие письма ящика скользящим окном в 60 минут. До
06.12.2026 он пропускал около 150 писем в час, с 09.12 — пять на весь сайт (замерено
по журналу отправок: перед каждым отказом принято ровно столько). Автонапоминание
новичкам съедало все пять, и люди не получали код входа: 52 отказа за две недели.

Поэтому считаем каждое письмо сайта (mails.backend → MailSendLog) и раздаём час по
важности:
  code     — код входа: отправляем всегда, даже если по нашему счёту час исчерпан;
  contact  — обращение с формы «Контакты»: оставляет три места. Форма открыта всем, и сотня
             присланных обращений иначе сутки занимала бы час, а коды входа не доходили;
  info     — «баланс пополнен» и прочее, что есть и на сайте: оставляет четыре места;
  bulk     — рассылки: только то, что сверх запаса под коды (bulk_reserve).

Лимит меняется без выкладки: админка → «Рассылки» (ключ mail_hourly_limit).
"""
from __future__ import annotations

import logging
import math
import re
from datetime import timedelta

from django.conf import settings
from django.db import transaction
from django.utils import timezone

logger = logging.getLogger("mails")
_ADDRESS_RE = re.compile(r"[^\s<>()\"',;:]+@[^\s<>()\"',;:]+")  # адреса людей в журнал не пишем

WINDOW = timedelta(minutes=60)
LIMIT_KEY = "mail_hourly_limit"
LIMIT_MAX = 100_000

CODE, CONTACT, INFO, BULK = "code", "contact", "info", "bulk"
KINDS = (CODE, CONTACT, INFO, BULK)
# Сколько мест в часе письмо этого вида обязано оставить более важным.
KEEP_FREE = {CODE: 0, CONTACT: 3, INFO: 4}


def hourly_limit() -> int:
    default = int(getattr(settings, "MAIL_HOURLY_LIMIT", 5) or 5)
    try:
        from adminapi.runtime import get_runtime

        value = int(get_runtime(LIMIT_KEY, default))
    except Exception:  # noqa: BLE001 — настройка не должна ронять отправку
        value = default
    return max(1, min(LIMIT_MAX, value))


def bulk_reserve(limit: int | None = None) -> int:
    """Сколько мест в часе рассылкам не достаётся никогда: пятая часть, но не меньше четырёх."""
    limit = hourly_limit() if limit is None else limit
    return min(limit, max(4, math.ceil(limit * 0.2)))


def bulk_per_hour(limit: int | None = None) -> int:
    limit = hourly_limit() if limit is None else limit
    return max(0, limit - bulk_reserve(limit))


def _recent(now=None):
    from .models import MailSendLog

    now = now or timezone.now()
    return MailSendLog.objects.filter(created_at__gt=now - WINDOW, outcome=MailSendLog.Outcome.SENT)


def sent_last_hour(now=None) -> int:
    return _recent(now).count()


def left(kind: str, now=None) -> int:
    """Сколько писем этого вида ещё можно отправить в текущем часе."""
    limit = hourly_limit()
    keep = bulk_reserve(limit) if kind == BULK else KEEP_FREE.get(kind, KEEP_FREE[INFO])
    return max(0, limit - keep - sent_last_hour(now))


def allows(kind: str) -> bool:
    """Можно ли отправить сейчас. Коды входа не останавливаем никогда: последнее слово за хостингом."""
    if kind == CODE:
        return True
    try:
        return left(kind) > 0
    except Exception:  # noqa: BLE001 — счётчик не должен отменять письмо
        logger.exception("mail budget: не посчитался остаток часа")
        return True


def wait_seconds(kind: str, now=None) -> int:
    """Через сколько секунд освободится место под письмо этого вида (от минуты до часа)."""
    now = now or timezone.now()
    limit = hourly_limit()
    keep = bulk_reserve(limit) if kind == BULK else KEEP_FREE.get(kind, KEEP_FREE[INFO])
    room = limit - keep
    if room <= 0:
        return int(WINDOW.total_seconds())
    stamps = list(_recent(now).order_by("created_at").values_list("created_at", flat=True))
    if len(stamps) < room:
        return 60
    # Место появится, когда из окна выйдут все лишние письма.
    frees_at = stamps[len(stamps) - room] + WINDOW
    return max(60, min(int(WINDOW.total_seconds()), int((frees_at - now).total_seconds()) + 5))


def note(kind: str, outcome: str, error: str = "") -> None:
    """Записать попытку отправки. Никогда не бросает: учёт не важнее письма."""
    from .models import MailSendLog

    try:
        with transaction.atomic():
            MailSendLog.objects.create(kind=kind if kind in KINDS else INFO, outcome=outcome,
                                       error=_ADDRESS_RE.sub("…", str(error or ""))[:300])
    except Exception:  # noqa: BLE001
        logger.exception("mail budget: попытка не записалась")


def snapshot(now=None) -> dict:
    """Состояние почты для админки и проверки здоровья сайта."""
    from .models import MailSendLog

    now = now or timezone.now()
    limit = hourly_limit()
    day = MailSendLog.objects.filter(created_at__gt=now - timedelta(hours=24))
    refused = day.filter(outcome=MailSendLog.Outcome.QUOTA)
    last = MailSendLog.objects.filter(outcome=MailSendLog.Outcome.QUOTA).order_by("-created_at").first()
    before = None
    if last is not None:
        # Сколько писем хостинг принял за час до отказа — это и есть его настоящий лимит.
        before = MailSendLog.objects.filter(
            outcome=MailSendLog.Outcome.SENT, created_at__lte=last.created_at,
            created_at__gt=last.created_at - WINDOW).count()
    return {
        "hourly_limit": limit,
        "hourly_reserve": bulk_reserve(limit),
        "bulk_per_hour": bulk_per_hour(limit),
        "sent_60m": sent_last_hour(now),
        "codes_sent_24h": day.filter(kind=CODE, outcome=MailSendLog.Outcome.SENT).count(),
        "codes_refused_24h": day.filter(kind=CODE, outcome__in=MailSendLog.LOST).count(),
        "refused_24h": refused.count(),
        "last_refusal_at": last.created_at.isoformat() if last else None,
        "accepted_before_refusal": before,
    }
