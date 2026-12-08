"""Подписка: недельные нормы, оформление и продление, возврат.

Правила (ТЗ Fara 08.12.2026, vstudio2-notes/dec08/C2_PLAN.md):
1. Неделя — 7 дней от начала подписки. В начале недели на баланс приходит норма
   (причина журнала "subscription"), в конце недели неистраченный остаток нормы
   сгорает ("subscription_expire"). Последняя неделя периода короче — и норма
   пропорционально меньше: за 30 дней приходит не больше 30/7 недельной нормы.
2. Норма тратится первой: любое списание, кроме перевода и самого сгорания,
   сначала уменьшает остаток нормы недели (свёртка журнала, как у Creator Credits
   в creators/credits.py). Купленные пакетами кредиты не сгорают никогда.
3. Сгорание не трогает обещанное генерациям, которые ещё идут (резервы видео,
   сцен, дублей): сжигаем min(остаток нормы, баланс − резервы).
4. Норму нельзя перевести другому: plans.wallet.transferable_tokens вычитает
   allowance_left().
5. Всё, что меняет баланс, — под замком строки пользователя, тем же, что у кошелька.
6. Одна оплата исполняется один раз: SubscriptionCharge.payment уникален.
"""
from __future__ import annotations

import logging
import math
from datetime import timedelta
from fractions import Fraction

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Exists, OuterRef, Q
from django.utils import timezone

from plans.models import TokenTransaction
from plans.wallet import clawback_tokens, credit_tokens, reserved_tokens

from .models import (PERIOD_DAYS, WEEK, AllowanceWindow, Subscription, SubscriptionCharge,
                     SubscriptionPlan)

logger = logging.getLogger("subscriptions")

REASON_GRANT = "subscription"
REASON_EXPIRE = "subscription_expire"
# Эти списания норму не тратят: перевести норму нельзя (значит, ушли другие
# кредиты), сгорание — это сама норма уходит с баланса, а возврат денег за пакет
# забирает купленные кредиты, а не норму (иначе возврат «съел» бы норму, и она
# перестала бы сгорать).
NOT_SPENDING = ("transfer_out", REASON_EXPIRE, "refund")
PRODUCT_KIND = "subscription"


# ------------------------------------------------------------------ helpers

def product_of(payment) -> dict | None:
    """Что куплено этим платежом, если это подписка; None — пакет кредитов или пусто."""
    product = (getattr(payment, "request", None) or {}).get("product")
    if isinstance(product, dict) and product.get("kind") == PRODUCT_KIND:
        return product
    return None


def is_subscription_payment(payment) -> bool:
    return product_of(payment) is not None


def window_credits(weekly: int, start, end) -> int:
    """Норма недели [start, end): полная неделя — weekly, короткая — пропорционально, вверх."""
    span = end - start
    if span <= timedelta(0):
        return 0
    if span >= WEEK:
        return int(weekly)
    micro = timedelta(microseconds=1)
    return max(1, math.ceil(Fraction(int(weekly)) * Fraction(span // micro, WEEK // micro)))


def _lock_user(user):
    return get_user_model().objects.select_for_update().get(pk=user.pk)


def _balance(user_pk) -> int:
    return int(get_user_model().objects.filter(pk=user_pk).values_list("token_balance", flat=True).first() or 0)


def live_subscription(user, now=None):
    """Подписка, которая действует сейчас (или None)."""
    now = now or timezone.now()
    return (Subscription.objects.select_related("plan")
            .filter(user_id=user.pk, status=Subscription.STATUS_ACTIVE, starts_at__lte=now, ends_at__gt=now)
            .order_by("starts_at", "id").first())


def last_subscription(user, now=None):
    """Подписка, которая закончится последней: действующая или оплаченная следом."""
    now = now or timezone.now()
    return (Subscription.objects.select_related("plan")
            .filter(user_id=user.pk, status=Subscription.STATUS_ACTIVE, ends_at__gt=now)
            .order_by("-ends_at", "-id").first())


def queued_after(sub, now=None):
    """Подписка, оплаченная следом за sub (другой тариф), — начнётся, когда sub закончится."""
    now = now or timezone.now()
    return (Subscription.objects.select_related("plan")
            .filter(user_id=sub.user_id, status=Subscription.STATUS_ACTIVE, starts_at__gte=sub.ends_at)
            .exclude(pk=sub.pk).order_by("starts_at", "id").first())


# ------------------------------------------------------------------ остаток нормы

def _window_of(tx):
    meta = tx.meta if isinstance(tx.meta, dict) else {}
    try:
        return int(meta.get("window_id"))
    except (TypeError, ValueError):
        return None


def _fold(user_pk, windows, *, until=None) -> tuple[dict, dict]:
    """Свёртка журнала по неделям подписки одного человека.

    Неделя «живёт» с первого своего начисления до закрытия (closed_at включительно;
    открытая — до сих пор). Начисления недели прибавляют ей норму; любое другое списание,
    кроме перевода, сгорания и возврата денег, сначала тратит норму живой недели.
    Недели идут друг за другом (новая открывается после закрытия прежней), так
    что живая неделя в каждый момент одна.

    Возвращает ({id недели: остаток нормы}, {id строки журнала: сколько её покрыла
    норма}). Баланс здесь не учитывается — сравнивает с ним вызывающий. Одна
    реализация для остатка недели и для свёртки Creator Credits
    (creators/credits.py): цифры не могут разойтись.
    """
    windows = list(windows)
    if not windows:
        return {}, {}
    closed = {w.pk: w.closed_at for w in windows}
    rows = TokenTransaction.objects.filter(user_id=user_pk,
                                           created_at__gte=min(w.starts_at for w in windows))
    if until is not None:
        rows = rows.filter(created_at__lte=until)
    rows = (rows.filter(Q(reason=REASON_GRANT, delta__gt=0)
                        | (Q(delta__lt=0) & ~Q(reason__in=NOT_SPENDING)))
            .order_by("created_at", "id").only("id", "delta", "reason", "created_at", "meta"))
    rem: dict[int, int] = {}
    covered: dict[int, int] = {}
    for tx in rows.iterator(chunk_size=2000):
        delta = int(tx.delta)
        if delta > 0:
            wid = _window_of(tx)
            if wid in closed and (closed[wid] is None or tx.created_at <= closed[wid]):
                rem[wid] = rem.get(wid, 0) + delta
            continue
        need = -delta
        for wid in rem:
            if need <= 0:
                break
            if rem[wid] <= 0 or (closed[wid] is not None and tx.created_at > closed[wid]):
                continue
            take = min(rem[wid], need)
            rem[wid] -= take
            need -= take
            covered[tx.pk] = covered.get(tx.pk, 0) + take
    return rem, covered


def remaining(window, *, until=None) -> int:
    """Сколько нормы этой недели ещё не потрачено — по журналу, до момента until."""
    user_pk = window.subscription.user_id
    return int(_fold(user_pk, [window], until=until)[0].get(window.pk, 0))


def allowance_covered(user_pk, *, since=None) -> dict[int, int]:
    """Сколько каждого списания покрыла норма подписки: {id строки журнала: кредиты}.

    Для свёртки Creator Credits: норма тратится первой (она сгорает), и то, что
    она покрыла, Creator Credits уже не тратит. Иначе одно списание уменьшило бы
    обе цифры, и перевод кредитов выпустил бы норму. since — с какого момента
    нужны списания (недели, закрытые раньше, не читаем).
    """
    weeks = AllowanceWindow.objects.filter(subscription__user_id=user_pk)
    if since is not None:
        weeks = weeks.filter(Q(closed_at__isnull=True) | Q(closed_at__gt=since))
    weeks = list(weeks.only("id", "starts_at", "closed_at"))
    if not weeks:
        return {}
    return _fold(user_pk, weeks)[1]


def allowance_left(user) -> int:
    """Сколько нормы подписки сейчас лежит на балансе. Никогда не бросает (→ 0).

    Зовётся из перевода кредитов (норму переводить нельзя) — поэтому в своей точке
    сохранения: сбой запроса не должен ломать транзакцию перевода.
    """
    try:
        if not user or not getattr(user, "pk", None):
            return 0
        with transaction.atomic():
            windows = list(AllowanceWindow.objects.filter(subscription__user_id=user.pk,
                                                          closed_at__isnull=True))
            if not windows:
                return 0
            total = sum(_fold(user.pk, windows)[0].values())
            return max(0, min(int(total), _balance(user.pk)))
    except Exception:  # noqa: BLE001 — от этой цифры зависит перевод кредитов
        logger.warning("subscriptions: остаток нормы не посчитан user=%s", getattr(user, "pk", None),
                       exc_info=True)
        return 0


# ------------------------------------------------------------------ недели

def open_current_window(sub, now, locked_user):
    """Неделя, в которой сейчас now; если её ещё нет — завести и начислить норму.

    Под замком строки пользователя. Пропущенные недели (задача не шла) задним
    числом не начисляются: тратить их было уже некогда.
    """
    if not sub.is_live(now):
        return None
    index = sub.window_index(now)
    window = AllowanceWindow.objects.filter(subscription=sub, index=index).first()
    if window is not None:
        return window
    start, end = sub.window_bounds(index)
    amount = window_credits(sub.weekly_credits, start, end)
    window = AllowanceWindow.objects.create(subscription=sub, index=index, starts_at=start, ends_at=end,
                                            credits=amount)
    if amount > 0:
        credit_tokens(locked_user, amount, REASON_GRANT, meta={
            "subscription_id": sub.pk, "window_id": window.pk, "index": index,
            "plan": sub.plan.code, "ends_at": end.isoformat()})
    return window


def close_window(window, now, locked_user, *, until=None) -> int:
    """Закрыть неделю: неистраченный остаток нормы сгорает. Возвращает, сколько сгорело.

    Траты считаются до самого закрытия (по now включительно — тот же предел, что
    у allowance_covered по closed_at): если задача закрыла неделю с опозданием,
    списанное за эти минуты тоже ушло из нормы — так выгоднее человеку. until —
    другой предел, если нужен. Обещанное идущим генерациям не сжигаем.
    """
    if window.closed_at is not None:
        return 0
    left = remaining(window, until=until or now)
    spendable = max(0, _balance(locked_user.pk) - reserved_tokens(locked_user))
    burn = max(0, min(left, spendable))
    if burn > 0:
        burn = clawback_tokens(locked_user, burn, REASON_EXPIRE, meta={
            "subscription_id": window.subscription_id, "window_id": window.pk, "index": window.index,
            "left": left})
    window.closed_at = now
    window.burned = burn
    window.save(update_fields=["closed_at", "burned"])
    return burn


def _close_due(locked_user, now) -> tuple[int, int]:
    closed = burned = 0
    due = (AllowanceWindow.objects.select_related("subscription")
           .filter(subscription__user_id=locked_user.pk, closed_at__isnull=True, ends_at__lte=now)
           .order_by("ends_at", "id"))
    for window in due:
        burned += close_window(window, now, locked_user)
        closed += 1
    return closed, burned


def roll_user(user, now=None) -> dict:
    """Закрыть прошедшие недели и открыть текущую — для одного человека."""
    now = now or timezone.now()
    with transaction.atomic():
        locked = _lock_user(user)
        closed, burned = _close_due(locked, now)
        opened = 0
        # Погашенному аккаунту новые недели не начисляем; прошедшие закрываем всё равно.
        sub = live_subscription(locked, now) if locked.is_active else None
        if sub is not None:
            index = sub.window_index(now)
            if not AllowanceWindow.objects.filter(subscription=sub, index=index).exists():
                opened = 1 if open_current_window(sub, now, locked) is not None else 0
    return {"closed": closed, "burned": burned, "opened": opened}


def roll_if_due(user, now=None) -> dict | None:
    """Пересчитать недели человека, если пора (при открытии витрины: задача может отставать)."""
    now = now or timezone.now()
    due = AllowanceWindow.objects.filter(subscription__user_id=user.pk, closed_at__isnull=True,
                                         ends_at__lte=now).exists()
    if not due:
        sub = live_subscription(user, now)
        due = sub is not None and not AllowanceWindow.objects.filter(
            subscription=sub, index=sub.window_index(now)).exists()
    return roll_user(user, now) if due else None


def due_user_ids(now=None, limit: int = 500) -> list[int]:
    """Кому пора закрыть неделю или начислить новую."""
    now = now or timezone.now()
    ids = list(AllowanceWindow.objects.filter(closed_at__isnull=True, ends_at__lte=now)
               .values_list("subscription__user_id", flat=True).distinct()[:limit])
    current = AllowanceWindow.objects.filter(subscription=OuterRef("pk"), starts_at__lte=now, ends_at__gt=now)
    ids += list(Subscription.objects.filter(status=Subscription.STATUS_ACTIVE, starts_at__lte=now,
                                            ends_at__gt=now, user__is_active=True)
                .annotate(has_week=Exists(current)).filter(has_week=False)
                .values_list("user_id", flat=True).distinct()[:limit])
    return sorted(set(ids))


def roll_due(now=None, limit: int = 500) -> dict:
    now = now or timezone.now()
    User = get_user_model()
    stats = {"users": 0, "closed": 0, "burned": 0, "opened": 0, "failed": 0}
    for uid in due_user_ids(now, limit):
        try:
            out = roll_user(User(pk=uid), now)
        except Exception:  # noqa: BLE001 — один сбой не держит остальных
            logger.exception("subscriptions: неделя не обработана user=%s", uid)
            stats["failed"] += 1
            continue
        stats["users"] += 1
        for key in ("closed", "burned", "opened"):
            stats[key] += out[key]
    return stats


def _stretch_window(sub, now, locked_user) -> int:
    """После продления: короткую последнюю неделю достроить и доначислить норму."""
    index = sub.window_index(now)
    window = AllowanceWindow.objects.filter(subscription=sub, index=index, closed_at__isnull=True).first()
    if window is None:
        return 0
    start, end = sub.window_bounds(index)
    if end <= window.ends_at:
        return 0
    total = window_credits(sub.weekly_credits, start, end)
    extra = max(0, total - window.credits)
    window.ends_at = end
    window.credits = window.credits + extra
    window.save(update_fields=["ends_at", "credits"])
    if extra > 0:
        credit_tokens(locked_user, extra, REASON_GRANT, meta={
            "subscription_id": sub.pk, "window_id": window.pk, "index": index,
            "plan": sub.plan.code, "ends_at": end.isoformat(), "top_up": True})
    return extra


# ------------------------------------------------------------------ оплата

def _mark_applied(payment, sub) -> None:
    response = payment.response or {}
    # Общий флаг «заказ исполнен»: по нему все пути оплаты (постбэк, сверка,
    # вебхуки) понимают, что второй раз исполнять нельзя.
    response["token_purchase_applied"] = True
    response["subscription_applied"] = True
    response["subscription_id"] = sub.pk
    payment.response = response


def activate_for_payment(payment, order_id: str = "", *, defer_notify: bool = False):
    """Оплата подписки прошла: оформить, продлить или поставить следом. Идемпотентно.

    Зовётся из payments.views._credit_token_package_for_payment под замком строки
    платежа; сохраняет платёж вызывающий.
    """
    product = product_of(payment)
    if product is None or not payment.user_id:
        raise ValueError("subscription_info_missing")
    done = SubscriptionCharge.objects.select_related("subscription").filter(payment=payment).first()
    if done is not None:
        _mark_applied(payment, done.subscription)
        return done.subscription
    period = str(product.get("period") or "")
    if period not in PERIOD_DAYS:
        raise ValueError("subscription_period_invalid")
    weekly = int(product.get("weekly_credits") or 0)
    if weekly <= 0:
        raise ValueError("subscription_weekly_invalid")
    plan = SubscriptionPlan.objects.get(pk=int(product.get("plan_id")))
    days = PERIOD_DAYS[period]
    now = timezone.now()

    from payments.views import _mark_user_paid

    with transaction.atomic():
        locked = _lock_user(payment.user)
        # Сначала закрыть прошедшие недели: продление не должно оживить сгоревшее.
        _close_due(locked, now)
        last = last_subscription(locked, now)
        if (last is not None and last.plan_id == plan.pk and last.period == period
                and last.weekly_credits == weekly):
            last.ends_at = last.ends_at + timedelta(days=days)
            last.save(update_fields=["ends_at"])
            sub, kind = last, SubscriptionCharge.KIND_RENEW
            if sub.is_live(now):
                _stretch_window(sub, now, locked)
        else:
            start = last.ends_at if last is not None else now
            sub = Subscription.objects.create(
                user=locked, plan=plan, period=period, weekly_credits=weekly,
                price=payment.amount, currency=payment.currency or "KGS",
                starts_at=start, ends_at=start + timedelta(days=days))
            kind = SubscriptionCharge.KIND_QUEUED if last is not None else SubscriptionCharge.KIND_START
        SubscriptionCharge.objects.create(subscription=sub, payment=payment, kind=kind, period=period,
                                          days=days, amount=payment.amount, currency=payment.currency or "KGS")
        if sub.is_live(now):
            open_current_window(sub, now, locked)
        _mark_user_paid(locked)
    _mark_applied(payment, sub)

    user = payment.user
    if defer_notify:
        transaction.on_commit(lambda: notify_activation(user, sub.pk, kind), robust=True)
    else:
        notify_activation(user, sub.pk, kind)
    return sub


def revoke_for_payment(payment, *, now=None) -> dict:
    """Деньги за оплату подписки вернули. Идемпотентно.

    Возврат продления — срок короче на оплаченные им дни (если ещё есть что
    укорачивать); возврат единственной оплаты — подписка снята, остаток нормы
    этой недели сгорает, новых недель нет.
    """
    charge = SubscriptionCharge.objects.filter(payment=payment).first()
    if charge is None:
        return {"found": False}
    now = now or timezone.now()
    with transaction.atomic():
        locked = _lock_user(payment.user) if payment.user_id else None
        charge = SubscriptionCharge.objects.select_for_update().get(pk=charge.pk)
        if charge.refunded_at is not None:
            return {"found": True, "already": True}
        sub = Subscription.objects.select_for_update().get(pk=charge.subscription_id)
        charge.refunded_at = now
        charge.save(update_fields=["refunded_at"])
        others = sub.charges.filter(refunded_at__isnull=True).exclude(pk=charge.pk).exists()
        new_end = sub.ends_at - timedelta(days=charge.days)
        if others and new_end > now:
            sub.ends_at = new_end
            sub.save(update_fields=["ends_at"])
            AllowanceWindow.objects.filter(subscription=sub, closed_at__isnull=True,
                                           ends_at__gt=new_end).update(ends_at=new_end)
            return {"found": True, "shortened": True, "ends_at": new_end.isoformat()}
        burned = 0
        if locked is not None:
            for window in sub.windows.filter(closed_at__isnull=True):
                burned += close_window(window, now, locked, until=now)
        sub.status = Subscription.STATUS_REFUNDED
        sub.cancelled_at = now
        sub.save(update_fields=["status", "cancelled_at"])
    return {"found": True, "revoked": True, "burned": burned}


# ------------------------------------------------------------------ уведомления

def _date(value) -> str:
    return timezone.localtime(value).strftime("%d.%m.%Y")


def notify_activation(user, sub_id: int, kind: str) -> None:
    """Сообщить об оформлении — в уведомлениях сайта и в Telegram. Сбой не роняет оплату."""
    try:
        sub = Subscription.objects.select_related("plan").get(pk=sub_id)
    except Subscription.DoesNotExist:
        return
    name = sub.plan.name
    if kind == SubscriptionCharge.KIND_QUEUED:
        title = f"Подписка «{name}» оплачена"
        body = (f"Она начнётся {_date(sub.starts_at)}, когда закончится текущая, и будет действовать "
                f"до {_date(sub.ends_at)}. Каждую неделю — {sub.weekly_credits} кредитов.")
    else:
        verb = "продлена" if kind == SubscriptionCharge.KIND_RENEW else "оформлена"
        title = f"Подписка «{name}» {verb}"
        body = (f"Действует до {_date(sub.ends_at)}. Каждую неделю на баланс приходит "
                f"{sub.weekly_credits} кредитов; неистраченное за неделю сгорает, купленные "
                f"кредиты не сгорают.")
    try:
        from users.models import Notification

        notification = Notification.objects.create(title=title, body=body)
        notification.add_recipients([user])
    except Exception:  # noqa: BLE001
        logger.exception("subscriptions: уведомление на сайте не создано user=%s", getattr(user, "pk", None))
    try:
        from botapi.tasks import notify

        notify(user, "topup", f"✅ <b>{title}</b>\n{body}")
    except Exception:  # noqa: BLE001
        logger.exception("subscriptions: сообщение в Telegram не отправлено user=%s", getattr(user, "pk", None))


# ------------------------------------------------------------------ для API

def status_for(user, now=None) -> dict | None:
    """Подписка человека для сайта: тариф, срок, норма этой недели. None — подписки нет."""
    now = now or timezone.now()
    sub = live_subscription(user, now)
    nxt = None
    if sub is not None:
        nxt = queued_after(sub, now)
    else:
        nxt = (Subscription.objects.select_related("plan")
               .filter(user_id=user.pk, status=Subscription.STATUS_ACTIVE, starts_at__gt=now)
               .order_by("starts_at", "id").first())
    if sub is None and nxt is None:
        return None
    out = {"active": sub is not None}
    if sub is not None:
        week = None
        window = AllowanceWindow.objects.filter(subscription=sub, index=sub.window_index(now)).first()
        if window is not None:
            left = 0 if window.closed_at else min(remaining(window), _balance(user.pk))
            week = {"index": window.index + 1, "credits": window.credits, "left": max(0, left),
                    "ends_at": window.ends_at.isoformat()}
        out.update({
            "id": sub.pk,
            "plan": {"id": sub.plan_id, "code": sub.plan.code, "name": sub.plan.name,
                     "name_en": sub.plan.name_en, "name_kg": sub.plan.name_kg},
            "period": sub.period,
            "weekly_credits": sub.weekly_credits,
            "starts_at": sub.starts_at.isoformat(),
            "ends_at": sub.ends_at.isoformat(),
            "week": week,
        })
    if nxt is not None:
        out["next"] = {"plan": {"id": nxt.plan_id, "code": nxt.plan.code, "name": nxt.plan.name,
                                "name_en": nxt.plan.name_en, "name_kg": nxt.plan.name_kg},
                       "period": nxt.period, "weekly_credits": nxt.weekly_credits,
                       "starts_at": nxt.starts_at.isoformat(), "ends_at": nxt.ends_at.isoformat()}
    return out
