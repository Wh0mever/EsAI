"""Экономика тарифа для админки: окупается ли подписка, если норму тратить целиком.

ТЗ Fara (08.12, п. 4): «подобрать наценку так, чтобы тарифы оставались прибыльными
даже при использовании пользователем 100 % лимита». Считаем по живым ценам:
- себестоимость кредита — доля 100/(100+наценка) от самого дешёвого кредита пакетов
  (ai.pricing.credit_basis), как plans.sale.break_even: по этой цене считаются
  все генерации;
- плюс комиссия OpenRouter при пополнении картой (5,5 %);
- выручка — цена минус оплата и налоги (допущение, правится в админке);
- норма за период — 30/7 (месяц) или 365/7 (год) недельной нормы: последняя неделя
  периода короче, и норма в ней пропорционально меньше.
Модели с наценкой ниже общей (своя наценка, например Nano Banana) — отдельной
строкой: если подписчик потратит норму только на них, маржа хуже; для них
считаем наценку, при которой подписка ещё не в минусе.
"""
from __future__ import annotations

import logging
from decimal import ROUND_CEILING, ROUND_HALF_UP, Decimal

from .models import PERIOD_DAYS, PERIOD_MONTH, PERIOD_YEAR, credits_per_days

logger = logging.getLogger("subscriptions")

OPENROUTER_FEE_PCT = Decimal("5.5")
FEE_KEY = "subscriptions_fee_pct"
FEE_DEFAULT = Decimal("5")
HUNDRED = Decimal(100)


def fee_pct() -> Decimal:
    """Оплата и налоги, % от цены (допущение для расчёта; правится в админке)."""
    try:
        from adminapi.runtime import get_runtime

        value = Decimal(str(get_runtime(FEE_KEY, str(FEE_DEFAULT)) or FEE_DEFAULT).replace(",", "."))
        if value.is_finite() and Decimal(0) <= value <= Decimal(50):
            return value
    except Exception:  # noqa: BLE001
        logger.debug("subscriptions: fee_pct не прочитан", exc_info=True)
    return FEE_DEFAULT


def _kgs_per_usd(cfg) -> Decimal | None:
    if cfg.kgs_per_usd:
        return Decimal(cfg.kgs_per_usd)
    try:
        from payments.crypto.rates import kgs_to_usd_rate

        rate = Decimal(str(kgs_to_usd_rate()))
        return (Decimal(1) / rate) if rate > 0 else None
    except Exception:  # noqa: BLE001
        return None


def basis() -> dict | None:
    """Самый дешёвый кредит пакетов в сомах, курс, общая наценка — или None."""
    from ai import pricing

    cfg = pricing.current_config()
    credit = pricing.credit_basis(cfg)
    rate = _kgs_per_usd(cfg)
    if credit is None or credit.usd <= 0 or not rate:
        return None
    if cfg.markup:
        markup = max(cfg.markup_pct, cfg.floor_pct)
    else:
        from ai.video_cost import min_margin

        share = Decimal(1) - Decimal(str(min_margin()))
        markup = (Decimal(1) / share - 1) * HUNDRED if share > 0 else Decimal(0)
    return {"cfg": cfg, "credit_usd": Decimal(credit.usd), "kgs_per_usd": rate,
            "credit_kgs": Decimal(credit.usd) * rate, "markup": markup}


def _cost_per_credit_kgs(b: dict, markup: Decimal) -> Decimal:
    """Себестоимость одного кредита в сомах при наценке markup, с комиссией OpenRouter."""
    return b["credit_kgs"] * HUNDRED / (HUNDRED + markup) * (HUNDRED + OPENROUTER_FEE_PCT) / HUNDRED


def _q(value: Decimal, places: str = "0.01") -> str:
    return str(value.quantize(Decimal(places), rounding=ROUND_HALF_UP))


def period_economics(plan, period: str, b: dict, fees: Decimal, thin: list) -> dict | None:
    price = plan.price_for(period)
    if price is None:
        return None
    days = PERIOD_DAYS[period]
    credits = credits_per_days(plan.weekly_credits, days)
    if credits <= 0:
        return None
    price = Decimal(price)
    per_credit = price / credits
    net = price * (HUNDRED - fees) / HUNDRED
    cost = _cost_per_credit_kgs(b, b["markup"]) * credits
    margin = (net - cost) / price * HUNDRED if price > 0 else Decimal(0)
    months = Decimal(days) / Decimal(30)
    # Наценка, при которой норма, потраченная целиком на такую модель, ещё не в минус.
    need = b["credit_kgs"] * (HUNDRED + OPENROUTER_FEE_PCT) / HUNDRED / (net / credits)
    safe_markup = max(Decimal(0), (need - 1) * HUNDRED).quantize(Decimal(1), rounding=ROUND_CEILING)
    worst = []
    for model, own in thin:
        cost_thin = _cost_per_credit_kgs(b, own) * credits
        worst.append({"id": model.pk, "name": model.name, "markup_pct": _q(own, "1"),
                      "margin_pct": _q((net - cost_thin) / price * HUNDRED, "0.1")})
    return {
        "period": period,
        "price": _q(price),
        "price_per_month": _q(price / months),
        "credits": credits,
        "price_per_credit": _q(per_credit, "0.0001"),
        "vs_packages_pct": _q((Decimal(1) - per_credit / b["credit_kgs"]) * HUNDRED, "0.1"),
        "cost_at_full_use": _q(cost),
        "net_revenue": _q(net),
        "profit_at_full_use": _q(net - cost),
        "margin_at_full_use_pct": _q(margin, "0.1"),
        "safe_markup_pct": int(safe_markup),
        "thin_models": worst,
    }


def plan_economics(plans) -> dict:
    """Экономика всех тарифов по обоим периодам + допущения расчёта."""
    b = basis()
    if b is None:
        return {"available": False}
    fees = fee_pct()
    thin = []
    if b["cfg"].markup:
        try:
            from plans.sale import _thin_models

            thin = _thin_models(b["cfg"], b["markup"])
        except Exception:  # noqa: BLE001
            logger.warning("subscriptions: модели с низкой наценкой не прочитаны", exc_info=True)
    rows = {}
    for plan in plans:
        rows[str(plan.pk)] = {p: period_economics(plan, p, b, fees, thin) for p in (PERIOD_MONTH, PERIOD_YEAR)}
    return {
        "available": True,
        "assumptions": {
            "markup_pct": _q(b["markup"], "1"),
            "credit_kgs": _q(b["credit_kgs"], "0.0001"),
            "kgs_per_usd": _q(b["kgs_per_usd"], "0.01"),
            "openrouter_fee_pct": _q(OPENROUTER_FEE_PCT, "0.1"),
            "fee_pct": _q(fees, "0.1"),
            "cost_per_credit_kgs": _q(_cost_per_credit_kgs(b, b["markup"]), "0.0001"),
        },
        "plans": rows,
    }
