"""Оформление подписки: платёж FreedomPay (карта, приложения банков, QR на их странице).

Деньги идут тем же путём, что пакеты кредитов (plans.views.TokenPurchaseView):
та же подпись запроса, те же адреса возврата и уведомления, та же сверка. Отличия:
- в Payment.request лежит "product" (что куплено), а не "token_purchase";
- номер заказа sub-…: сверка пакетов по номеру начислила бы пакет;
- без скидок «при уходе» и акций: цена подписки и так ниже пакетов.
Исполнение — subscriptions.service.activate_for_payment из общей точки
payments.views._credit_token_package_for_payment.
"""
from __future__ import annotations

import logging
import uuid
from datetime import timedelta
from decimal import Decimal

import requests
from django.conf import settings
from django.db import transaction
from django.urls import reverse
from django.utils import timezone

from .models import PERIOD_DAYS, PERIOD_MONTH, SubscriptionPlan

logger = logging.getLogger("subscriptions")

# Сколько ссылка на оплату считается живой — и к ней возвращают, а не заводят новую.
RESUME_MINUTES = 30
LINK_LIFETIME_SECONDS = (RESUME_MINUTES + 15) * 60


class CheckoutError(Exception):
    def __init__(self, code: str, status: int = 400, **extra):
        super().__init__(code)
        self.code = code
        self.status = status
        self.extra = extra


def order_id_for(user, plan, period: str) -> str:
    # GoPay принимает номер заказа до 32 знаков — держим тот же предел.
    return f"sub-{user.pk}-{plan.pk}{'m' if period == PERIOD_MONTH else 'y'}-{uuid.uuid4().hex[:10]}"


def _pending(user, plan, period: str, price: Decimal, method: str):
    """Та же подписка, начатая недавно и не оплаченная: вернуть прежнюю ссылку.

    Как у пакетов (plans.views): ссылка, по которой FreedomPay уже отвечал
    (была попытка оплаты), или с ошибкой заведения не годится; способ оплаты
    должен совпасть — нажавшему «картой» нельзя отдать ссылку на приложение банка.
    """
    from payments.models import Payment

    since = timezone.now() - timedelta(minutes=RESUME_MINUTES)
    for payment in (Payment.objects.filter(user=user, success=False, created_at__gte=since,
                                           order_id__startswith="sub-")
                    .order_by("-id")[:10]):
        if payment.error:
            continue
        request, response = payment.request or {}, payment.response or {}
        if response.get("callbacks") or str(request.get("pay_method") or "") != method:
            continue
        product = request.get("product") or {}
        url = response.get("redirect_url")
        if (url and product.get("plan_id") == plan.pk and product.get("period") == period
                and Decimal(str(product.get("price") or "0")) == price
                and int(product.get("weekly_credits") or 0) == plan.weekly_credits):
            return payment, url
    return None, None


def change_blocked(user, plan, period: str):
    """Действующая подписка другого тарифа или периода: сменить можно после её конца.

    Возвращает её (для текста отказа) или None — можно оформлять (нет подписки или
    продление той же). Если у того же тарифа с тех пор поменялась норма, оплата
    тоже проходит: новые условия начнутся, когда закончится текущий срок
    (service.activate_for_payment ставит такую подписку следом).
    """
    from .service import last_subscription

    last = last_subscription(user)
    if last is None:
        return None
    if last.plan_id == plan.pk and last.period == period:
        return None
    return last


def start_checkout(request, plan: SubscriptionPlan, period: str, *, method: str = "",
                   return_to: str = "/pricing") -> dict:
    """Завести платёж и ссылку на страницу оплаты FreedomPay. CheckoutError — отказ."""
    from core.langutils import request_lang
    from payments import kgs_methods
    from payments.freedompay import make_api_signature, normalize_kg_phone
    from payments.models import Payment
    from payments.views import _parse_fp_response

    user = request.user
    if period not in PERIOD_DAYS:
        raise CheckoutError("period_invalid")
    price = plan.price_for(period)
    if not plan.is_active or price is None or plan.weekly_credits <= 0:
        raise CheckoutError("plan_unavailable", 404)
    currency = (plan.currency or "KGS").upper()
    if currency != "KGS":
        raise CheckoutError("plan_unavailable", 404)
    blocking = change_blocked(user, plan, period)
    if blocking is not None:
        raise CheckoutError("change_after_end", 409, ends_at=blocking.ends_at.isoformat(),
                            plan=blocking.plan.name)

    method = str(method or "").strip().lower()
    method_params = {}
    if method:
        method_params = kgs_methods.fp_params(method, user)
        if method_params is None:
            raise CheckoutError("method_unavailable")

    existing, url = _pending(user, plan, period, price, method)
    if url:
        return {"redirect_url": url, "order_id": existing.order_id, "amount": str(existing.amount),
                "currency": existing.currency, "resumed": True}

    merchant_id = (settings.FREEDOM_PAY_MERCHANT_ID or settings.FP_MERCHANT_ID or "").strip()
    secret = (settings.FREEDOM_PAY_TOKEN or "").strip()
    init_url = (settings.FREEDOM_PAY_INIT_PAYMENT_URL or "").strip()
    if not (merchant_id and secret and init_url):
        raise CheckoutError("freedompay_config_missing", 502)

    order_id = order_id_for(user, plan, period)
    period_text = "месяц" if period == PERIOD_MONTH else "год"
    payload = {
        "pg_merchant_id": merchant_id,
        "pg_amount": format(price, "f"),
        "pg_currency": currency,
        "pg_order_id": order_id,
        "pg_user_id": str(user.pk),
        "pg_description": f"EsAI: подписка «{plan.name}» на {period_text} — {plan.weekly_credits} кредитов в неделю",
        "pg_language": "en" if request_lang(request) == "en" else "ru",
        "pg_user_contact_email": (user.email or "")[:120],
        "pg_salt": uuid.uuid4().hex,
        "pg_success_url": request.build_absolute_uri(reverse("payments:freedompay-tokens-success")),
        "pg_failure_url": request.build_absolute_uri(reverse("payments:freedompay-tokens-failure")),
        "pg_result_url": request.build_absolute_uri(reverse("payments:freedompay-tokens-postback")),
        "pg_request_method": "POST",
        "pg_testing_mode": int(settings.DEBUG),
        # Ссылка не живёт сутки: к ней возвращают полчаса, потом заводится новая.
        "pg_lifetime": str(LINK_LIFETIME_SECONDS),
    }
    if method in ("", "card"):
        phone = normalize_kg_phone(getattr(user, "tel", ""))
        if phone:
            payload["pg_user_phone"] = phone
    payload.update(method_params)
    payload["pg_sig"] = make_api_signature("init_payment", payload, secret)

    product = {
        "kind": "subscription",
        "plan_id": plan.pk,
        "plan_code": plan.code,
        "plan_name": plan.name,
        "period": period,
        "days": PERIOD_DAYS[period],
        "weekly_credits": int(plan.weekly_credits),
        "price": str(price),
    }
    request_payload = {"product": product, "fp_payload": payload, "return_to": return_to,
                       "base_amount": str(price)}
    if method:
        request_payload["pay_method"] = method
    with transaction.atomic():
        payment = Payment.objects.create(
            user=user, amount=price, currency=currency, order_id=order_id,
            description=f"Subscription {plan.code}/{period}", is_test=settings.DEBUG,
            request=request_payload, response={})

    def _init():
        response = requests.post(init_url, data=payload, timeout=30)
        try:
            body = response.json()
        except ValueError:
            body = _parse_fp_response(response.text)
        return response, body

    try:
        response, body = _init()
        if "pg_user_phone" in payload and (
                response.status_code >= 400
                or not (body.get("pg_redirect_url") or body.get("redirect_url") or body.get("payment_url"))):
            # Номер из профиля не должен стоить оплаты: без него — ещё раз.
            payload.pop("pg_user_phone")
            payload.pop("pg_sig")
            payload["pg_sig"] = make_api_signature("init_payment", payload, secret)
            payment.save(update_fields=["request"])
            response, body = _init()
    except requests.RequestException as exc:
        payment.error = str(exc)[:500]
        payment.save(update_fields=["error"])
        raise CheckoutError("freedompay_request_failed", 502) from None

    payment.response = {"subscription_init": body}
    if response.status_code >= 400:
        payment.error = body.get("pg_error_description") or body.get("pg_error_message") or "freedompay_http_error"
        payment.save(update_fields=["response", "error"])
        raise CheckoutError("freedompay_request_failed", 502)
    url = body.get("pg_redirect_url") or body.get("redirect_url") or body.get("payment_url")
    if not url:
        payment.error = "freedompay_redirect_url_missing"
        payment.save(update_fields=["response", "error"])
        raise CheckoutError("freedompay_request_failed", 502)
    payment.response["redirect_url"] = url
    payment.save(update_fields=["response"])
    return {"redirect_url": url, "order_id": order_id, "amount": str(price), "currency": currency}
