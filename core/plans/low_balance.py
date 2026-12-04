# -*- coding: utf-8 -*-
"""Напоминания о заканчивающихся кредитах (ТЗ клиента 09.11.2026, дополнено 04.12.2026).

Два сценария:

1. Покупатель (есть хотя бы одна покупка — TokenTransaction(reason="purchase")).
   Пороги 20 % и 10 % считаются от баланса в начале текущего цикла расходования:
   это balance_after последней покупки — остаток до пополнения плюс купленное
   (100 осталось + 1 200 куплено → база 1 300, пороги 260 и 130). Бесплатные
   бонусные кредиты входят в баланс, но новый цикл не начинают: цикл — от одной
   покупки до следующей. Каждый порог показывается один раз за цикл; если баланс
   сразу упал ниже 10 % — показываем только 10 %, после 10 % двадцатипроцентное
   не возвращается. Показанное уведомление держится между разделами и
   устройствами, пока его не закроют; закрытое не возвращается.

2. Ещё не покупал (нет покупок и first_paid_at пуст).
   Предложение первой покупки — когда доступный баланс исчерпан (0). Пока снова
   есть кредиты (ежедневный бонус), не показываем. Повтор — не раньше чем через
   24 часа после прошлого показа (и не больше одного за сессию — это проверяет
   вкладка). После первой оплаты сценарий больше не срабатывает.

Нехватку при попытке генерации (402 insufficient_balance) это не трогает:
там своё окно, здесь только напоминание заранее.

Каждое действие пишется в CreditNoticeEvent (кто, что, баланс, раздел, цикл) —
по нему отчёт в админке связывает напоминания с оплатами.
"""
from __future__ import annotations

from datetime import timedelta

from django.db import IntegrityError, transaction
from django.utils import timezone

LEVELS = (20, 10)
FIRST_PROMPT_EVERY = timedelta(hours=24)
KIND_FIRST = "first"

# Событие → вид напоминания. Имена — из ТЗ (аналитика).
EVENT_KIND = {
    "credits_warning_20_shown": "20",
    "credits_warning_20_closed": "20",
    "credits_warning_10_shown": "10",
    "credits_warning_10_closed": "10",
    "credits_warning_topup_click": None,  # 20 или 10 — из запроса
    "credits_first_purchase_prompt_shown": KIND_FIRST,
    "credits_first_purchase_prompt_closed": KIND_FIRST,
    "credits_first_purchase_prompt_click": KIND_FIRST,
}


def _last_purchase(user):
    from .models import TokenTransaction

    return (TokenTransaction.objects
            .filter(user=user, reason="purchase", delta__gt=0)
            .order_by("-created_at", "-id")
            .only("id", "delta", "balance_after")
            .first())


def cycle_base(purchase) -> int:
    """Кредитов в начале цикла: баланс сразу после пополнения (остаток + купленное)."""
    after = int(getattr(purchase, "balance_after", 0) or 0)
    return max(after, int(purchase.delta or 0))


def level_for(balance: int, base: int) -> int | None:
    """Самый низкий порог, до которого опустился баланс: 10, 20 или None."""
    if base <= 0:
        return None
    reached = [lvl for lvl in LEVELS if balance * 100 <= base * lvl]
    return min(reached) if reached else None


def _state(user):
    from .models import LowBalanceNotice

    return LowBalanceNotice.objects.filter(user=user).first()


def _is_buyer(user, purchase) -> bool:
    return purchase is not None or getattr(user, "first_paid_at", None) is not None


def pending_notice(user, now=None) -> dict | None:
    """Напоминание, которое сейчас должно быть на экране, или None.

    Покупатель: {"kind": "low", "level": 20|10, "cycle": id покупки, "base": кредитов
    в начале цикла, "shown": уже показано (держим до закрытия)}.
    Не покупал: {"kind": "first", "cycle": номер показа | 0, "new": показ ещё не начат}.
    """
    from .tiers import is_unlimited

    if not user or not user.is_authenticated or is_unlimited(user):
        return None
    now = now or timezone.now()
    balance = max(0, int(getattr(user, "token_balance", 0) or 0))
    purchase = _last_purchase(user)
    state = _state(user)

    if _is_buyer(user, purchase):
        if purchase is None:
            return None  # оплата без покупки пакета (старые данные) — базы нет
        base = cycle_base(purchase)
        level = level_for(balance, base)
        if level is None:
            return None
        same = state is not None and state.cycle_tx_id == purchase.id
        closed = state.closed_level if same else None
        if closed is not None and closed <= level:
            return None
        shown = bool(same and state.shown_level is not None and state.shown_level <= level)
        return {"kind": "low", "level": level, "cycle": purchase.id, "base": base, "shown": shown}

    # Ещё не покупал: предложение первой покупки, когда кредиты кончились.
    if balance > 0:
        return None
    started = state.first_round_at if state else None
    if started is not None and now - started < FIRST_PROMPT_EVERY:
        if state.first_round_closed:
            return None
        return {"kind": KIND_FIRST, "cycle": int(started.timestamp()), "new": False}
    return {"kind": KIND_FIRST, "cycle": 0, "new": True}


def _row_for_update(user):
    from .models import LowBalanceNotice

    try:
        with transaction.atomic():
            row, _ = LowBalanceNotice.objects.select_for_update().get_or_create(
                user=user, defaults={"cycle_tx_id": 0})
            return row
    except IntegrityError:
        return LowBalanceNotice.objects.select_for_update().get(user=user)


def record(user, event: str, *, level: int | None = None, cycle: int | None = None,
           section: str = "", source: str = "") -> dict:
    """Отметить действие с напоминанием и записать событие аналитики.

    Возвращает {"ok": bool, "cycle": int}. ok=False — напоминание уже неактуально
    (была покупка, другой цикл, неверный порог); событие тогда не пишется.
    """
    from .models import CreditNoticeEvent

    if event not in EVENT_KIND:
        return {"ok": False, "cycle": 0}
    kind = EVENT_KIND[event] or (str(level) if level in LEVELS else None)
    if kind is None:
        return {"ok": False, "cycle": 0}
    now = timezone.now()
    with transaction.atomic():
        row = _row_for_update(user)
        if kind == KIND_FIRST:
            purchase = _last_purchase(user)
            if _is_buyer(user, purchase):
                return {"ok": False, "cycle": 0}
            if event.endswith("_shown"):
                fresh = row.first_round_at is None or now - row.first_round_at >= FIRST_PROMPT_EVERY
                if fresh:
                    row.first_round_at = now
                    row.first_round_closed = False
                    row.save(update_fields=["first_round_at", "first_round_closed", "updated_at"])
                elif row.first_round_closed:
                    return {"ok": False, "cycle": 0}
                else:
                    # Тот же показ на другой странице или устройстве — второй раз не считаем.
                    return {"ok": True, "cycle": int(row.first_round_at.timestamp())}
            elif row.first_round_at is None:
                return {"ok": False, "cycle": 0}
            else:
                if not row.first_round_closed:
                    row.first_round_closed = True
                    row.save(update_fields=["first_round_closed", "updated_at"])
            cycle_id = int(row.first_round_at.timestamp())
        else:
            lvl = int(kind)
            purchase = _last_purchase(user)
            if purchase is None or (cycle is not None and purchase.id != cycle):
                return {"ok": False, "cycle": 0}
            if row.cycle_tx_id != purchase.id:
                row.cycle_tx_id, row.shown_level, row.closed_level = purchase.id, None, None
            if event.endswith("_shown"):
                if row.shown_level is not None and row.shown_level <= lvl:
                    row.save(update_fields=["cycle_tx_id", "shown_level", "closed_level", "updated_at"])
                    return {"ok": True, "cycle": purchase.id}  # уже показано — не дублируем
                row.shown_level = lvl
            else:  # closed или нажатие кнопки — напоминание этого порога закрыто
                if row.closed_level is None or lvl < row.closed_level:
                    row.closed_level = lvl
                if row.shown_level is None or lvl < row.shown_level:
                    row.shown_level = lvl
            row.save(update_fields=["cycle_tx_id", "shown_level", "closed_level", "updated_at"])
            cycle_id = purchase.id
        CreditNoticeEvent.objects.create(
            user=user, event=event, kind=kind,
            balance=max(0, int(getattr(user, "token_balance", 0) or 0)),
            section=(section or "")[:120], source=(source or "")[:40], cycle_id=cycle_id,
        )
    return {"ok": True, "cycle": cycle_id}


def mark_shown(user, level: int, cycle: int) -> bool:
    """Старый адрес low-seen/ (вкладки со старой версией сайта): то же, что событие «показано»."""
    if level not in LEVELS:
        return False
    return record(user, f"credits_warning_{level}_shown", level=level, cycle=cycle,
                  source="legacy")["ok"]
