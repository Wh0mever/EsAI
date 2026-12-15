"""Денежный эквивалент кредитов (ТЗ Fara 03.12.2026).

Только показ: списания по-прежнему идут в кредитах, тарифы и цены не меняются.

Цена кредита — обычная цена тарифа (TokenPackage.price, без акций, промокодов и
личных скидок), делённая на кредиты пакета (tokens + bonus_tokens — так же
считает вся остальная витрина).

Кто ещё не покупал (в том числе с одними бонусами), видит диапазон: от самого
выгодного кредита среди продающихся тарифов до самого дорогого. Кто покупал —
цену своего тарифа: средневзвешенную по оставшимся оплаченным кредитам.

Происхождение каждого кредита в базе не хранится — баланс один. Оплаченный
остаток считаем по правилу, которое уже действует на сайте для переводов
(plans.wallet.transferable_tokens) и подписки: сначала тратятся норма подписки,
Creator Credits и подарочные кредиты, потом купленные; купленные — по очереди,
старые раньше новых. Кредиты не сгорают, поэтому правило не противоречит ни
одному списанию в журнале.

Валюта: KGS (сом), RUB, USD (крипта, показывается как USDT). Курсы — те же, что у
страницы пополнения (CurrencyRateView): рублёвый из админки, долларовый — курс
криптосчёта.
"""

from __future__ import annotations

import logging
from decimal import Decimal

from django.core.cache import cache

logger = logging.getLogger(__name__)

CURRENCIES = ("KGS", "RUB", "USD")
DEFAULT_CURRENCY = "KGS"
_TARIFFS_KEY = "plans:money:tariffs:v1"
_TARIFFS_TTL = 60


def normalize_currency(value) -> str:
    """Валюта показа или "" — незнакомое значение не сохраняем."""
    code = str(value or "").strip().upper()
    return code if code in CURRENCIES else ""


def _package_credits(pkg) -> int:
    return int(pkg.tokens or 0) + int(pkg.bonus_tokens or 0)


def _names(obj) -> dict:
    return {"ru": obj.name or "", "en": getattr(obj, "name_en", "") or "", "kg": getattr(obj, "name_kg", "") or ""}


def _all_package_rates() -> dict:
    """{id пакета: (цена кредита в сомах, названия, продаётся ли)} — и снятые с продажи:
    человек мог купить тариф, которого на витрине уже нет."""
    from .models import TokenPackage

    out = {}
    for pkg in TokenPackage.objects.all().only(
            "id", "name", "name_en", "name_kg", "tokens", "bonus_tokens", "price", "currency", "is_active"):
        credits = _package_credits(pkg)
        price = Decimal(str(pkg.price or 0))
        # Все пакеты в сомах. Чужую валюту без курса честно не пересчитать — пропускаем.
        if credits <= 0 or price <= 0 or (pkg.currency or "KGS").upper() != "KGS":
            continue
        out[pkg.pk] = (price / credits, _names(pkg), bool(pkg.is_active))
    return out


def forget_tariffs() -> None:
    """Сбросить кэш тарифов (сигнал сохранения TokenPackage)."""
    cache.delete(_TARIFFS_KEY)


def tariffs() -> list[dict]:
    """Продающиеся тарифы с ценой кредита (обычная цена). Кэш на минуту."""
    cached = cache.get(_TARIFFS_KEY)
    if cached is not None:
        return cached
    rows = [{"id": pk, "per_credit": str(rate), "names": names}
            for pk, (rate, names, active) in _all_package_rates().items() if active]
    cache.set(_TARIFFS_KEY, rows, _TARIFFS_TTL)
    return rows


def tariff_range() -> tuple[Decimal, Decimal] | None:
    """(самый выгодный кредит, самый дорогой) среди продающихся тарифов, в сомах."""
    rates = [Decimal(t["per_credit"]) for t in tariffs()]
    if not rates:
        return None
    return min(rates), max(rates)


def rates() -> dict:
    """Курсы сома для показа — те же, что отдаёт страница пополнения."""
    from django.conf import settings

    out = {"KGS": Decimal(1)}
    try:
        from adminapi.runtime import get_runtime

        out["RUB"] = Decimal(str(get_runtime("currency_kgs_to_rub_rate", settings.CURRENCY_KGS_TO_RUB_RATE)))
    except Exception:  # noqa: BLE001 — курс не должен ронять расчёт
        out["RUB"] = Decimal(str(settings.CURRENCY_KGS_TO_RUB_RATE))
    try:
        from payments.crypto import rates as crypto_rates

        out["USD"] = Decimal(str(crypto_rates.kgs_to_usd_rate()))
    except Exception:  # noqa: BLE001
        out["USD"] = Decimal(str(getattr(settings, "CURRENCY_KGS_TO_USD_RATE", "0.0115")))
    return out


def _subscription_rate(user):
    """Цена кредита последней подписки человека (обычная цена тарифа) или None."""
    try:
        from subscriptions.models import Subscription
    except Exception:  # noqa: BLE001
        return None
    sub = (Subscription.objects.filter(user_id=user.pk).select_related("plan")
           .order_by("-created_at", "-id").first())
    if sub is None or sub.plan is None:
        return None
    plan = sub.plan
    price = plan.price_for(sub.period)
    credits = plan.credits_for(sub.period)
    if price is None or credits <= 0 or (plan.currency or "KGS").upper() != "KGS":
        return None
    return Decimal(str(price)) / credits, _names(plan)


def _fold(user_pk: int) -> tuple[int, list]:
    """Прогон журнала по порядку: (остаток нормы подписки, остатки покупок).

    Правило трат то же, что у переводов и подписки: сначала норма подписки, потом
    Creator Credits, потом подарочные, и только потом купленные — старые раньше новых.
    Перевод другому и возврат платежа забирают купленное (возврат — сначала ту
    покупку, к которой относится). Строки до 30.06.2026 записаны в старом масштабе
    (×1000) — как и «История действий», делим их.
    """
    from .history import LEGACY_BEFORE
    from .models import TokenTransaction

    rows = (TokenTransaction.objects.filter(user_id=user_pk).order_by("id")
            .values_list("id", "delta", "reason", "created_at"))
    metas = dict(TokenTransaction.objects.filter(user_id=user_pk, reason__in=("purchase", "refund"))
                 .values_list("id", "meta"))
    allowance = creator = gift = 0
    lots = []  # [осталось, id пакета, order_id] — от старых к новым

    def from_lots(n: int, order_id=None) -> int:
        ordered = sorted(lots, key=lambda lot: lot[2] != order_id) if order_id else lots
        for lot in ordered:
            if n <= 0:
                break
            t = min(lot[0], n)
            lot[0] -= t
            n -= t
        return n

    for pk, delta, reason, at in rows:
        d = int(delta or 0)
        if at is not None and at < LEGACY_BEFORE:
            d = int(round(d / 1000))
        meta = metas.get(pk) if isinstance(metas.get(pk), dict) else {}
        if d > 0:
            if reason == "purchase":
                lots.append([d, meta.get("package_id"), meta.get("order_id")])
            elif reason == "subscription":
                allowance += d
            elif reason == "creator_credit":
                creator += d
            else:
                gift += d
            continue
        n = -d
        if reason == "subscription_expire":
            allowance = max(0, allowance - n)
            continue
        if reason == "transfer_out" or (reason == "refund" and meta.get("kind") == "chargeback_clawback"):
            n = from_lots(n, meta.get("order_id"))
            gift -= min(gift, n)
            continue
        if reason == "refund" and meta.get("kind") == "referral_clawback":
            t = min(gift, n)
            gift, n = gift - t, n - t
        for pool in ("allowance", "creator", "gift"):
            have = {"allowance": allowance, "creator": creator, "gift": gift}[pool]
            t = min(have, n)
            n -= t
            if pool == "allowance":
                allowance -= t
            elif pool == "creator":
                creator -= t
            else:
                gift -= t
        from_lots(n)
    return allowance, [(left, pkg) for left, pkg, _ in lots]


def paid_state(user) -> dict | None:
    """Оплаченное человеком: цена кредита его тарифа и оплаченный остаток.

    None — человек ничего не покупал (ни пакета, ни подписки): ему показываем диапазон.
    """
    from django.contrib.auth import get_user_model

    from .models import TokenTransaction

    if not user or not getattr(user, "pk", None):
        return None
    sub = _subscription_rate(user)
    if sub is None and not TokenTransaction.objects.filter(
            user_id=user.pk, reason="purchase", delta__gt=0).exists():
        return None

    allowance, lots = _fold(user.pk)
    balance = int(get_user_model().objects.filter(pk=user.pk).values_list("token_balance", flat=True).first() or 0)
    known = _all_package_rates()

    # Остаток покупок не больше баланса: срезаем со старых (они тратятся первыми).
    excess = max(0, sum(left for left, _ in lots) - balance)
    trimmed = []
    for left, pkg in lots:
        t = min(left, excess)
        excess -= t
        trimmed.append((left - t, pkg))
    paid_left = sum(left for left, _ in trimmed)
    allowance = min(allowance, max(0, balance - paid_left)) if sub is not None else 0

    money, weighted, names = Decimal(0), 0, []
    for left, pkg in reversed(trimmed):  # новые покупки — первыми в подписи
        info = known.get(pkg)
        if left <= 0 or info is None:
            continue
        rate, pkg_names, _ = info
        money += rate * left
        weighted += left
        if pkg_names not in names:
            names.append(pkg_names)
    if allowance:
        money += sub[0] * allowance
        weighted += allowance
        if sub[1] not in names:
            names.append(sub[1])

    if weighted:
        rates_used = {known[pkg][0] for left, pkg in trimmed if left > 0 and pkg in known}
        if allowance:
            rates_used.add(sub[0])
        # Один тариф — его цена как есть, без погрешности деления.
        per_credit = rates_used.pop() if len(rates_used) == 1 else money / weighted
    else:
        # Оплаченное уже потрачено: цена — по последней покупке (или подписке).
        per_credit, names = None, []
        for _, pkg in reversed(lots):
            if pkg in known:
                per_credit, names = known[pkg][0], [known[pkg][1]]
                break
        if per_credit is None and sub is not None:
            per_credit, names = sub[0], [sub[1]]
        if per_credit is None:
            return None
    paid_credits = paid_left + allowance
    return {
        "per_credit": per_credit,
        "tariffs": names,
        "paid_credits": paid_credits,
        # Оплаченный остаток по ценам тарифов. Не сумма к возврату — только ориентир.
        "paid_kgs": money if weighted else Decimal(0),
    }


def profile(user) -> dict:
    """Всё, что нужно витрине: диапазон тарифов и цена для покупателя (в сомах)."""
    from django.db import transaction

    span = tariff_range()
    own = None
    try:
        with transaction.atomic():  # сбой запроса не ломает транзакцию запроса/списания
            own = paid_state(user)
    except Exception:  # noqa: BLE001 — эквивалент не должен ронять страницу
        logger.exception("money: оплаченный остаток не посчитался (user=%s)", getattr(user, "pk", None))
    return {"range": span, "own": own}


def kgs_bounds(user, credits: int) -> tuple[Decimal, Decimal] | None:
    """Стоимость `credits` кредитов в сомах: (от, до). У покупателя границы совпадают."""
    data = profile(user)
    if data["own"] is not None:
        value = data["own"]["per_credit"] * credits
        return value, value
    if data["range"] is None:
        return None
    lo, hi = data["range"]
    return lo * credits, hi * credits


def display_currency(user) -> str:
    """Валюта показа человека — из базы: в задачах Celery объект пользователя бывает старым."""
    from django.contrib.auth import get_user_model

    if not user or not getattr(user, "pk", None):
        return DEFAULT_CURRENCY
    value = get_user_model().objects.filter(pk=user.pk).values_list("display_currency", flat=True).first()
    return normalize_currency(value) or DEFAULT_CURRENCY


def snapshot(user, credits: int) -> dict | None:
    """Эквивалент списания на момент операции — в валюте, которую человек тогда выбрал.

    Пишется в meta строки журнала: курс и валюта потом могут смениться, а история —
    нет. Полная точность, округляет только показ. Никогда не бросает.
    """
    from django.db import transaction

    try:
        credits = int(credits or 0)
        if credits <= 0:
            return None
        # Своя точка сохранения: ошибка запроса здесь не должна испортить транзакцию
        # вызывающего (в Postgres упавший запрос ломает всю транзакцию — и списание с ней).
        with transaction.atomic():
            bounds = kgs_bounds(user, credits)
            if bounds is None:
                return None
            cur = display_currency(user)
        rate = rates()[cur]
        lo, hi = (b * rate for b in bounds)
        return {"cur": cur, "lo": float(round(lo, 6)), "hi": float(round(hi, 6))}
    except Exception:  # noqa: BLE001 — журнал важнее эквивалента
        logger.exception("money: эквивалент списания не посчитался")
        return None


def _names_json(names: list) -> list:
    return [dict(n) for n in names]


def as_json(user) -> dict:
    """Ответ GET /api/plans/credit-value/: числа в сомах строками (полная точность)."""
    data = profile(user)
    span, own = data["range"], data["own"]
    return {
        "base_currency": "KGS",
        "range": ({"min": str(span[0]), "max": str(span[1])} if span else None),
        "own": ({"per_credit": str(own["per_credit"]), "tariffs": _names_json(own["tariffs"]),
                 "paid_credits": own["paid_credits"], "paid_kgs": str(own["paid_kgs"])} if own else None),
        "display_currency": normalize_currency(getattr(user, "display_currency", "")) if user else "",
    }
