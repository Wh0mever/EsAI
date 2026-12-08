# -*- coding: utf-8 -*-
"""Скидка на пакеты кредитов по акции (ТЗ Fara 06.12.2026).

Процент и срок окончания задаются в админке у каждого пакета
(TokenPackage.sale_percent и sale_ends_at), можно сразу всем пакетам. Пока
срок не вышел, пакет дешевле для всех: на витрине старая цена зачёркнута и
идёт обратный отсчёт, а при оплате любым способом (карта и банки в сомах,
единый QR, рубли, крипта) списывается цена по акции.

Сама цена пакета в базе (TokenPackage.price) не меняется: это обычная цена и
основа цен генераций (самый дешёвый кредит, adminapi/prices.py). Акция
делает дешевле покупку кредитов, а не генерации в кредитах.

Личные скидки (промокод-ссылка, прежняя «при уходе») с акцией не
складываются: действует та, что выгоднее покупателю (_pick_exit_discount в
plans/views.py). Скидка «при уходе» этой системой заменена: пока идёт
акция, её окно не показывается вовсе.
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import ROUND_FLOOR, Decimal, InvalidOperation

from django.utils import timezone

# Больше — почти наверняка опечатка в админке («200» вместо «20»).
SALE_MAX_PERCENT = 90
CENT = Decimal("0.01")


def sale_price(list_price, percent) -> Decimal | None:
    """Цена по акции; None — с таким процентом акции не получится.

    Округляем вниз, в пользу покупателя: целую цену — до целого сома (на
    карточке не бывает «416,5 сом»), цену с копейками — до копейки.
    """
    try:
        full = Decimal(str(list_price))
        p = int(percent or 0)
    except (InvalidOperation, TypeError, ValueError):
        return None
    if not full.is_finite() or full <= 0 or p <= 0 or p > SALE_MAX_PERCENT:
        return None
    step = Decimal(1) if full == full.to_integral_value() else CENT
    price = (full * (100 - p) / 100).quantize(step, rounding=ROUND_FLOOR).quantize(CENT)
    if price <= 0 or price >= full:
        return None
    return price


@dataclass(frozen=True)
class PackagePrice:
    """Сколько стоит пакет прямо сейчас — до личной скидки покупателя."""

    list_price: Decimal
    price: Decimal
    # 0 — акции нет.
    percent: int
    ends_at: datetime | None

    @property
    def on_sale(self) -> bool:
        return self.percent > 0


def package_price(package, now=None) -> PackagePrice:
    """Цена пакета с акцией, если она идёт. Акция без даты окончания не действует."""
    now = now or timezone.now()
    full = Decimal(str(package.price or 0)).quantize(CENT)
    percent = int(getattr(package, "sale_percent", 0) or 0)
    ends_at = getattr(package, "sale_ends_at", None)
    if percent and ends_at is not None and now < ends_at:
        discounted = sale_price(full, percent)
        if discounted is not None:
            return PackagePrice(full, discounted, percent, ends_at)
    return PackagePrice(full, full, 0, None)


def showcase_fields(package, now=None) -> dict:
    """Поля витрины: price — цена сейчас, list_price — обычная, sale — акция или None.

    price остаётся тем же полем, что и раньше, — только теперь это цена с
    акцией. Так любая витрина (окно пополнения, «Старт от …», разметка для
    поисковиков) показывает ровно ту сумму, которую спишут, даже если про
    акцию она ничего не знает.
    """
    now = now or timezone.now()
    pp = package_price(package, now)
    sale = None
    if pp.on_sale:
        sale = {
            "percent": pp.percent,
            "ends_at": pp.ends_at.isoformat(),
            # Отсчёт на карточке идёт от этих секунд, а не от часов телефона:
            # те могут спешить или отставать на минуты.
            "seconds_left": max(0, int((pp.ends_at - now).total_seconds())),
        }
    return {"price": str(pp.price), "list_price": str(pp.list_price), "sale": sale}


def sale_errors(percent, ends_at, list_price, now=None) -> dict:
    """Что не так с настройкой акции (для админки); пусто — всё в порядке."""
    now = now or timezone.now()
    try:
        p = int(percent or 0)
    except (TypeError, ValueError):
        return {"sale_percent": "Нужно целое число процентов."}
    if p < 0 or p > SALE_MAX_PERCENT:
        return {"sale_percent": f"От 0 до {SALE_MAX_PERCENT}%."}
    if not p:
        return {}
    if ends_at is None:
        return {"sale_ends_at": "Укажите дату и время окончания скидки."}
    if ends_at <= now:
        return {"sale_ends_at": "Это время уже прошло — укажите время в будущем."}
    if list_price is not None and sale_price(list_price, p) is None:
        return {"sale_percent": "С таким процентом цена пакета не изменится."}
    return {}


def sale_marker(pp: PackagePrice) -> dict | None:
    """Что записать в платёж об акции (для отчётов и экрана оплаты)."""
    if not pp.on_sale:
        return None
    return {"percent": pp.percent, "ends_at": pp.ends_at.isoformat(), "list_amount": str(pp.list_price)}


def price_basis(payment) -> Decimal | None:
    """Цена пакета до личной скидки, по которой заведён платёж.

    Новые платежи хранят её сами (request["base_amount"]). У прежних та же
    сумма лежит в kgs_price (рубли, крипта), в original_amount личной скидки
    или это сама сумма платежа в сомах.
    """
    req = payment.request or {}
    raw = req.get("base_amount")
    if raw in (None, ""):
        raw = req.get("kgs_price")
    if raw in (None, ""):
        raw = (req.get("exit_discount") or {}).get("original_amount")
    if raw in (None, "") and str(payment.currency or "").upper() == "KGS":
        raw = payment.amount
    if raw in (None, ""):
        return None
    try:
        value = Decimal(str(raw))
    except (InvalidOperation, TypeError, ValueError):
        return None
    return value.quantize(CENT) if value.is_finite() else None


def same_price(payment, base_amount) -> bool:
    """Начатая оплата заведена по нынешней цене пакета.

    Человек начал платить по 490, а теперь идёт акция за 392 (или наоборот):
    прежнюю ссылку ему не отдаём — на витрине одна сумма, а платёжка
    попросила бы другую.
    """
    basis = price_basis(payment)
    return basis is not None and basis == Decimal(str(base_amount)).quantize(CENT)


def any_sale_active(now=None) -> bool:
    """Идёт ли акция хоть на один пакет из витрины."""
    from .models import TokenPackage

    now = now or timezone.now()
    for package in TokenPackage.objects.filter(is_active=True, sale_percent__gt=0, sale_ends_at__gt=now):
        if package_price(package, now).on_sale:
            return True
    return False


def _package_usd_per_credit(package, cfg) -> Decimal | None:
    """Доллары за кредит пакета по обычной цене — тем же курсом, что основа цен (ai/pricing)."""
    credits = int(package.tokens or 0) + int(package.bonus_tokens or 0)
    try:
        price = Decimal(str(package.price or 0))
    except (InvalidOperation, TypeError, ValueError):
        return None
    if credits <= 0 or not price.is_finite() or price <= 0:
        return None
    currency = (package.currency or "KGS").upper()
    if currency == "USD":
        return price / credits
    if currency != "KGS":
        return None
    if cfg.kgs_per_usd:
        return price / (Decimal(credits) * cfg.kgs_per_usd)
    from payments.crypto.rates import kgs_to_usd_rate

    usd_per_kgs = Decimal(str(kgs_to_usd_rate()))
    return price * usd_per_kgs / credits if usd_per_kgs > 0 else None


def break_even() -> dict | None:
    """До какой скидки покупка кредитов ещё окупает генерации — подсказка для админки.

    Цены генераций в кредитах считаются от самого дешёвого кредита (ai/pricing.credit_basis)
    и не опускаются ниже наценки: в режиме legacy видео не дешевле себестоимости
    / (1 − VIDEO_MIN_MARGIN), в режиме markup — не ниже наценки модели или порога.
    Значит, в самой «тонкой» генерации себестоимость кредита — доля share от
    самого дешёвого кредита. Пакет со скидкой s окупает её, пока
    кредит пакета × (1 − s) ≥ share × самый дешёвый кредит.

    Комиссии банка и OpenRouter (5,5 % при пополнении картой) сюда не входят: настоящий
    запас меньше на несколько процентов. None — посчитать не из чего (нет пакетов с ценой).
    """
    from ai import pricing

    from .models import TokenPackage

    cfg = pricing.current_config()
    basis = pricing.credit_basis(cfg)
    if basis is None or basis.usd <= 0:
        return None
    if cfg.markup:
        from ai.models import GPTModels

        marks = [pricing.effective_markup_pct(m, cfg) for m in GPTModels.objects.filter(is_active=True)]
        markup = min(marks) if marks else max(cfg.markup_pct, cfg.floor_pct)
        share = Decimal(100) / (Decimal(100) + markup)
        source = "markup"
    else:
        from ai.video_cost import min_margin

        margin = Decimal(str(min_margin()))
        share = Decimal(1) - margin
        markup = (Decimal(1) / share - 1) * 100 if share > 0 else Decimal(0)
        source = "video_floor"
    cost = share * basis.usd
    by_package = {}
    for package in TokenPackage.objects.filter(is_active=True).order_by("sort_order", "id"):
        usd = _package_usd_per_credit(package, cfg)
        if usd is None or usd <= 0:
            continue
        pct = ((Decimal(1) - cost / usd) * 100).to_integral_value(rounding=ROUND_FLOOR)
        by_package[package.pk] = int(min(max(pct, Decimal(0)), Decimal(SALE_MAX_PERCENT)))
    if not by_package:
        return None
    return {
        # Скидка на все пакеты сразу: предел — самый «тонкий» пакет.
        "percent": min(by_package.values()),
        "by_package": by_package,
        "markup_pct": int(markup.to_integral_value(rounding=ROUND_FLOOR)),
        "source": source,
    }
