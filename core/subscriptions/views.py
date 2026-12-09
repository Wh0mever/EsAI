"""Подписки на сайте: /api/subscriptions/.

  GET  ""          тарифы (если продажа открыта этому человеку) и его подписка
  POST checkout/   {plan_id, period: month|year, method?, return_to?} → ссылка на оплату

Своя подписка видна всегда, даже если продажу закрыли: купленное работает до конца срока.
"""
from __future__ import annotations

import logging
from decimal import ROUND_HALF_UP, Decimal

from rest_framework import permissions
from rest_framework import status as drf_status
from rest_framework.response import Response
from rest_framework.views import APIView
from rest_framework_simplejwt.authentication import JWTAuthentication

from . import access, checkout, service, showcase
from .checkout import CheckoutError, start_checkout
from .models import PERIOD_DAYS, PERIOD_MONTH, PERIOD_YEAR, SubscriptionPlan, credits_per_days

logger = logging.getLogger("subscriptions")


class _OptionalJWT(JWTAuthentication):
    """Кривой или протухший токен на витрине — просто гость, а не 401."""

    def authenticate(self, request):
        try:
            return super().authenticate(request)
        except Exception:  # noqa: BLE001
            return None


def _credit_kgs() -> Decimal | None:
    try:
        from .economics import basis

        b = basis()
        return b["credit_kgs"] if b else None
    except Exception:  # noqa: BLE001
        logger.warning("subscriptions: основа цены кредита не прочитана", exc_info=True)
        return None


def plan_json(plan, units: list[dict], credit_kgs: Decimal | None, reach_units: dict | None = None,
              rub_rate: Decimal | None = None) -> dict:
    periods = {}
    for period in (PERIOD_MONTH, PERIOD_YEAR):
        price = plan.price_for(period)
        if price is None:
            continue
        credits = credits_per_days(plan.weekly_credits, PERIOD_DAYS[period])
        months = Decimal(PERIOD_DAYS[period]) / Decimal(30)
        row = {"price": str(price), "credits": credits,
               "price_per_month": str((Decimal(price) / months).quantize(Decimal(1), rounding=ROUND_HALF_UP))}
        if credit_kgs and credits:
            saving = (Decimal(1) - (Decimal(price) / credits) / credit_kgs) * 100
            row["vs_packages_pct"] = int(saving.quantize(Decimal(1), rounding=ROUND_HALF_UP))
        if rub_rate:
            # Рубли считает сервер тем же курсом и округлением, что и оплата через ЮKassa:
            # курс в браузере мог не загрузиться (там запасной), и карточка разошлась бы с оплатой.
            rub = checkout.rub_amount(price, rub_rate)
            row["price_rub"] = str(rub)
            row["price_per_month_rub"] = str((rub / months).quantize(Decimal(1), rounding=ROUND_HALF_UP))
        periods[period] = row
    monthly = credits_per_days(plan.weekly_credits, PERIOD_DAYS[PERIOD_MONTH])
    return {
        "id": plan.pk,
        "code": plan.code,
        "name": plan.name,
        "name_en": plan.name_en,
        "name_kg": plan.name_kg,
        "description": plan.description,
        "description_en": plan.description_en,
        "description_kg": plan.description_kg,
        "weekly_credits": plan.weekly_credits,
        "monthly_credits": monthly,
        "featured": plan.featured,
        "currency": plan.currency,
        "periods": periods,
        "examples": showcase.examples_for(plan.weekly_credits, monthly, units),
        # «До X видео / изображений / текстовых запросов» в неделю (Fara 09.12).
        "reach": showcase.reach_for(plan.weekly_credits, reach_units),
    }


class SubscriptionsView(APIView):
    authentication_classes = [_OptionalJWT]
    permission_classes = [permissions.AllowAny]

    def get(self, request):
        user = request.user if getattr(request.user, "is_authenticated", False) else None
        mode = access.mode()
        visible = access.visible_to(user, mode) if user else mode == "on"
        current = None
        if user is not None:
            try:
                service.roll_if_due(user)
            except Exception:  # noqa: BLE001 — витрина важнее досрочного пересчёта недели
                logger.warning("subscriptions: неделя не пересчитана user=%s", user.pk, exc_info=True)
            current = service.status_for(user)
        plans = []
        if visible:
            units = showcase.unit_prices()
            reach_units = showcase.reach_units()
            credit_kgs = _credit_kgs()
            rate = checkout.rub_rate()
            plans = [plan_json(p, units, credit_kgs, reach_units, rate)
                     for p in SubscriptionPlan.objects.filter(is_active=True).order_by("sort_order", "id")
                     if p.price_for(PERIOD_MONTH) or p.price_for(PERIOD_YEAR)]
        return Response({
            "visible": bool(visible and plans),
            "can_buy": bool(user is not None and access.can_buy(user, mode)),
            "staff_preview": bool(mode == "staff" and visible and plans),
            "plans": plans,
            "current": current,
        })


class CheckoutView(APIView):
    authentication_classes = [JWTAuthentication]
    permission_classes = [permissions.IsAuthenticated]

    def post(self, request):
        from plans.views import safe_return_path

        if not access.can_buy(request.user):
            return Response({"detail": "subscriptions_closed"}, status=drf_status.HTTP_403_FORBIDDEN)
        data = request.data or {}
        try:
            plan = SubscriptionPlan.objects.get(pk=int(data.get("plan_id")), is_active=True)
        except (SubscriptionPlan.DoesNotExist, TypeError, ValueError):
            return Response({"detail": "plan_unavailable"}, status=drf_status.HTTP_404_NOT_FOUND)
        period = str(data.get("period") or "").strip().lower()
        try:
            result = start_checkout(request, plan, period, method=str(data.get("method") or ""),
                                    pay_currency=str(data.get("pay_currency") or ""),
                                    return_to=safe_return_path(data.get("return_to"), default="/pricing"))
        except CheckoutError as exc:
            return Response({"detail": exc.code, **exc.extra}, status=exc.status)
        return Response(result)
