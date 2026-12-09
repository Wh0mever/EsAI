"""Админка подписок: /api/manage/subscriptions/.

  GET   ""               режим, допущения, тарифы с экономикой, сводка, последние подписки
  PATCH settings/        {mode?: off|staff|on, fee_pct?: 0…50}
  POST  plans/           новый тариф
  PATCH plans/<id>/      правка тарифа (удаления нет — тариф выключают: на нём висят подписки)

Смотреть может любой сотрудник; включать продажу и менять цены — только главный
администратор (IsSuperuser): это деньги. Каждая правка — в журнале действий.
"""
from __future__ import annotations

import logging
import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Count
from django.utils import timezone
from rest_framework import status
from rest_framework.response import Response

from adminapi.permissions import IsSuperuser
from adminapi.runtime import set_runtime
from adminapi.views import StaffAPIView
from audit.services import log_admin_action

from . import access, economics, showcase
from .models import Subscription, SubscriptionCharge, SubscriptionPlan

logger = logging.getLogger("subscriptions")

TEXT_FIELDS = {"name": 60, "name_en": 60, "name_kg": 60,
               "description": 200, "description_en": 200, "description_kg": 200}
MAX_WEEKLY = 1_000_000
MAX_PRICE = Decimal("999999.99")


def _bad(detail: str, http_status=status.HTTP_400_BAD_REQUEST, **extra) -> Response:
    return Response({"detail": detail, **extra}, status=http_status)


def _plan_row(plan) -> dict:
    return {
        "id": plan.pk, "code": plan.code,
        **{f: getattr(plan, f) for f in TEXT_FIELDS},
        "weekly_credits": plan.weekly_credits,
        "price_month": None if plan.price_month is None else str(plan.price_month),
        "price_year": None if plan.price_year is None else str(plan.price_year),
        "currency": plan.currency, "is_active": plan.is_active, "featured": plan.featured,
        "sort_order": plan.sort_order,
        "subscribers": getattr(plan, "live_count", None),
    }


def _sub_row(sub) -> dict:
    return {
        "id": sub.pk, "user_id": sub.user_id, "email": getattr(sub.user, "email", ""),
        "plan": sub.plan.name, "period": sub.period, "weekly_credits": sub.weekly_credits,
        # Оплата в рублях (ЮKassa) записана в рублях: без валюты 1 300 ₽ читались бы как сомы.
        "price": str(sub.price), "currency": (sub.currency or "KGS").upper(), "status": sub.status,
        "starts_at": sub.starts_at.isoformat(), "ends_at": sub.ends_at.isoformat(),
        "live": sub.is_live(),
    }


def revenue_kgs(charges) -> Decimal:
    """Выручка в сомах. Рублёвая оплата (ЮKassa) идёт по цене тарифа в сомах, от
    которой по курсу витрины и считалась её сумма: складывать рубли с сомами нельзя."""
    total = Decimal(0)
    for amount, currency, request in charges.values_list("amount", "currency", "payment__request"):
        if (currency or "KGS").upper() == "KGS":
            total += Decimal(amount or 0)
            continue
        request = request if isinstance(request, dict) else {}
        product = request.get("product") if isinstance(request.get("product"), dict) else {}
        try:
            total += Decimal(str(product.get("price") or request.get("kgs_price") or 0))
        except (InvalidOperation, TypeError, ValueError):
            logger.warning("subscriptions: у рублёвой оплаты нет цены в сомах")
    return total.quantize(Decimal("0.01"))


def _parse_price(raw, field: str):
    if raw in (None, ""):
        return None
    try:
        value = Decimal(str(raw).replace(",", ".").replace(" ", ""))
    except (InvalidOperation, ValueError):
        raise ValueError(field) from None
    if not value.is_finite() or value <= 0 or value > MAX_PRICE:
        raise ValueError(field)
    return value.quantize(Decimal("0.01"))


def _apply(plan, data: dict) -> dict:
    """Перенести поля из запроса в тариф. Возвращает ошибки {поле: текст}."""
    errors = {}
    for field, limit in TEXT_FIELDS.items():
        if field in data:
            value = str(data.get(field) or "").replace("\x00", "").strip()
            if field == "name" and not value:
                errors[field] = "Название обязательно."
            elif len(value) > limit:
                errors[field] = f"Не длиннее {limit} знаков."
            else:
                setattr(plan, field, value)
    if "code" in data:
        code = str(data.get("code") or "").strip().lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,31}", code):
            errors["code"] = "Код — латиница, цифры, «-» и «_», до 32 знаков."
        elif SubscriptionPlan.objects.filter(code=code).exclude(pk=plan.pk).exists():
            errors["code"] = "Такой код уже есть."
        else:
            plan.code = code
    if "weekly_credits" in data:
        try:
            weekly = int(str(data.get("weekly_credits")).strip())
            if not 1 <= weekly <= MAX_WEEKLY:
                raise ValueError
            plan.weekly_credits = weekly
        except (TypeError, ValueError):
            errors["weekly_credits"] = "Кредитов в неделю — целое число от 1."
    for field in ("price_month", "price_year"):
        if field in data:
            try:
                setattr(plan, field, _parse_price(data.get(field), field))
            except ValueError:
                errors[field] = "Цена — число больше нуля (пусто — периода нет)."
    for field in ("is_active", "featured"):
        if field in data:
            setattr(plan, field, bool(data.get(field)))
    if "sort_order" in data:
        try:
            plan.sort_order = int(data.get("sort_order"))
        except (TypeError, ValueError):
            errors["sort_order"] = "Порядок — целое число."
    if plan.is_active and plan.price_month is None and plan.price_year is None:
        errors["price_month"] = "У продаваемого тарифа нужна цена хотя бы за месяц или за год."
    return errors


class SubscriptionsManageView(StaffAPIView):
    def get(self, request):
        now = timezone.now()
        live = Subscription.objects.filter(status=Subscription.STATUS_ACTIVE, starts_at__lte=now,
                                           ends_at__gt=now)
        plans = list(SubscriptionPlan.objects.order_by("sort_order", "id"))
        counts = dict(live.values_list("plan_id").annotate(n=Count("id")).values_list("plan_id", "n"))
        for plan in plans:
            plan.live_count = int(counts.get(plan.pk, 0))
        since = now - timedelta(days=30)
        # Проверки сотрудников в тестовой среде GoPay (is_test) — не продажи: в выручку и счёт оплат не идут.
        charges = (SubscriptionCharge.objects.filter(created_at__gte=since, refunded_at__isnull=True)
                   .exclude(payment__is_test=True))
        recent = (Subscription.objects.select_related("plan", "user").order_by("-created_at", "-id")[:50])
        try:
            econ = economics.plan_economics(plans)
        except Exception:  # noqa: BLE001 — экономика не должна закрывать страницу
            logger.exception("subscriptions: экономика не посчитана")
            econ = {"available": False}
        return Response({
            "mode": access.mode(),
            "settings_mode": access.settings_mode(),
            # Менять (режим, тарифы, цены) — только главный администратор: кнопки
            # остальным выключены сразу, а не после отказа 403.
            "can_edit": bool(request.user.is_superuser),
            "fee_pct": str(economics.fee_pct()),
            "plans": [_plan_row(p) for p in plans],
            "economics": econ,
            "examples": showcase.unit_prices(),
            # Что видит покупатель на карточке: «До X видео / изображений / текстовых запросов»
            # (Fara 09.12) — кредитов за единицу у эталонных моделей; X = неделя // credits.
            "reach": [{"kind": kind, "model": name, "credits": str(per_unit)}
                      for kind, (per_unit, name) in showcase.reach_units().items()],
            "stats": {
                "live": live.count(),
                "charges_30d": charges.count(),
                "revenue_30d": str(revenue_kgs(charges)),
            },
            "recent": [_sub_row(s) for s in recent],
        })


class SettingsView(StaffAPIView):
    permission_classes = [IsSuperuser]

    def patch(self, request):
        data = request.data or {}
        before = {"mode": access.mode(), "fee_pct": str(economics.fee_pct())}
        changes = {}
        if "mode" in data:
            mode = str(data.get("mode") or "").strip().lower()
            if mode not in access.MODES:
                return _bad("Режим — off, staff или on.", errors={"mode": "off, staff или on"})
            changes[access.RUNTIME_MODE_KEY] = mode
        if "fee_pct" in data:
            try:
                fee = Decimal(str(data.get("fee_pct")).replace(",", "."))
                if not fee.is_finite() or fee < 0 or fee > 50:
                    raise InvalidOperation
            except (InvalidOperation, ValueError):
                return _bad("Комиссии и налоги — от 0 до 50 %.", errors={"fee_pct": "0…50"})
            changes[economics.FEE_KEY] = format(fee.normalize(), "f")
        if not changes:
            return _bad("Нечего менять.")
        with transaction.atomic():
            for key, value in changes.items():
                set_runtime(key, value)
            log_admin_action(request.user, "settings.edit", before={"subscriptions": before},
                             after={"subscriptions": changes}, request=request)
        return Response({"mode": access.mode(), "fee_pct": str(economics.fee_pct())})


class PlansView(StaffAPIView):
    permission_classes = [IsSuperuser]

    def post(self, request):
        data = request.data or {}
        plan = SubscriptionPlan(weekly_credits=0)
        for field in ("name", "code", "weekly_credits"):
            if data.get(field) in (None, ""):
                return _bad("Заполните название, код и кредиты в неделю.",
                            errors={field: "Обязательное поле."})
        errors = _apply(plan, data)
        if errors:
            return _bad("Проверьте поля.", errors=errors)
        with transaction.atomic():
            plan.save()
            log_admin_action(request.user, "settings.edit", target=plan,
                             after={"subscription_plan": _plan_row(plan)}, request=request)
        showcase.invalidate()
        return Response(_plan_row(plan), status=status.HTTP_201_CREATED)


class PlanDetailView(StaffAPIView):
    permission_classes = [IsSuperuser]

    def patch(self, request, pk: int):
        with transaction.atomic():
            plan = SubscriptionPlan.objects.select_for_update().filter(pk=pk).first()
            if plan is None:
                return _bad("Тариф не найден.", status.HTTP_404_NOT_FOUND)
            before = _plan_row(plan)
            errors = _apply(plan, request.data or {})
            if errors:
                return _bad("Проверьте поля.", errors=errors)
            plan.save()
            log_admin_action(request.user, "settings.edit", target=plan,
                             before={"subscription_plan": before},
                             after={"subscription_plan": _plan_row(plan)}, request=request)
        return Response(_plan_row(plan))

