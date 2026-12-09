"""Оформление подписки: те же три пути оплаты, что у пакетов кредитов.

* сомы, FreedomPay — карта или приложение банка на их странице;
* сомы, единый QR — GoPay и наш экран с кодом (Fara 09.12: «надо же и qr»);
* рубли — ЮKassa, сумма по тому же курсу, что на витрине (Fara 09.12: «и рубли тоже»).

Деньги идут тем же путём, что пакеты кредитов (plans.views.TokenPurchaseView):
та же подпись запроса, те же адреса возврата и уведомления, та же сверка. Отличия:
- в Payment.request лежит "product" (что куплено), а не "token_purchase";
- номер заказа sub-…: сверка пакетов по номеру начислила бы пакет;
- без скидок «при уходе» и акций: цена подписки и так ниже пакетов.
Исполнение — subscriptions.service.activate_for_payment из общей точки
payments.views._credit_token_package_for_payment: туда приходят и постбэк
FreedomPay, и ответ GoPay «оплачено», и вебхук со сверкой ЮKassa.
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
from .service import PRODUCT_KIND

logger = logging.getLogger("subscriptions")

# Сколько ссылка на оплату считается живой — и к ней возвращают, а не заводят новую.
RESUME_MINUTES = 30
LINK_LIFETIME_SECONDS = (RESUME_MINUTES + 15) * 60
# Описание платежа в ЮKassa — до 128 знаков.
YOOKASSA_DESCRIPTION_MAX = 128
PAY_CURRENCIES = ("", "KGS", "RUB")


class CheckoutError(Exception):
    def __init__(self, code: str, status: int = 400, **extra):
        super().__init__(code)
        self.code = code
        self.status = status
        self.extra = extra


def order_id_for(user, plan, period: str) -> str:
    # GoPay принимает номер заказа до 32 знаков — держим тот же предел.
    return f"sub-{user.pk}-{plan.pk}{'m' if period == PERIOD_MONTH else 'y'}-{uuid.uuid4().hex[:10]}"


def product_for(plan, period: str, price: Decimal) -> dict:
    """Что покупается: снимок тарифа на момент оплаты. По нему и оформляется подписка."""
    return {
        "kind": PRODUCT_KIND,
        "plan_id": plan.pk,
        "plan_code": plan.code,
        "plan_name": plan.name,
        "period": period,
        "days": PERIOD_DAYS[period],
        "weekly_credits": int(plan.weekly_credits),
        "price": str(price),
    }


def plan_name_for(plan, lang: str) -> str:
    """Название тарифа на языке витрины (как на карточке: pickName на сайте)."""
    if lang == "en" and (plan.name_en or "").strip():
        return plan.name_en.strip()
    if lang == "kg" and (plan.name_kg or "").strip():
        return plan.name_kg.strip()
    return plan.name


def label_for(plan_name: str, period: str, lang: str = "ru") -> str:
    """«Подписка «Plus» · месяц» — так покупка называется на экране QR и в плашке
    «незавершённая оплата»: слово «пакет» тут было бы неправдой."""
    month = period == PERIOD_MONTH
    if lang == "en":
        return f"{plan_name} subscription · {'1 month' if month else '1 year'}"
    if lang == "kg":
        return f"«{plan_name}» жазылуусу · {'1 ай' if month else '1 жыл'}"
    return f"Подписка «{plan_name}» · {'месяц' if month else 'год'}"


def still_priced(product: dict) -> bool:
    """Тариф продаётся на тех же условиях, что записаны в платеже.

    Цену или норму поменяли в админке — к прежней оплате не возвращаем: на
    витрине уже другая сумма. Сама оплата, если всё же придёт, оформится по
    записанным условиям (service.activate_for_payment).
    """
    try:
        plan = SubscriptionPlan.objects.filter(pk=int(product.get("plan_id")), is_active=True).first()
        price = plan.price_for(str(product.get("period") or "")) if plan else None
        return bool(price is not None
                    and Decimal(str(product.get("price") or "0")) == price
                    and int(product.get("weekly_credits") or 0) == int(plan.weekly_credits))
    except (TypeError, ValueError, ArithmeticError):
        return False


def rub_rate() -> Decimal | None:
    """Курс сом → рубль: тот же, что показывает витрина (plans/currency-rate/)."""
    try:
        from adminapi.runtime import get_runtime

        rate = Decimal(str(get_runtime("currency_kgs_to_rub_rate", settings.CURRENCY_KGS_TO_RUB_RATE)))
    except Exception:  # noqa: BLE001 — настройки недоступны: курс из окружения
        try:
            rate = Decimal(str(settings.CURRENCY_KGS_TO_RUB_RATE))
        except Exception:  # noqa: BLE001
            return None
    return rate if rate.is_finite() and rate > 0 else None


def rub_amount(price, rate: Decimal) -> Decimal:
    """Цена в рублях по курсу витрины — до копеек, как её спишет ЮKassa. Этой же функцией
    считает и витрина подписок (views.plan_json): на карточке ровно сумма оплаты."""
    return (Decimal(price) * rate).quantize(Decimal("0.01"))


def _pending(user, plan, period: str, price: Decimal, method: str, *, currency: str = "KGS",
             rate: Decimal | None = None):
    """Та же подписка, начатая недавно и не оплаченная: вернуть прежнюю ссылку.

    Как у пакетов (plans.views): ссылка, по которой платёжная система уже отвечала
    (была попытка оплаты), или с ошибкой заведения не годится; способ оплаты
    должен совпасть — нажавшему «картой» нельзя отдать ссылку на приложение банка.
    Валюта тоже: начатая в рублях оплата — не та же, что в сомах, а рублёвая
    ссылка годится, только пока не поменялся курс (иначе на витрине другая сумма).
    """
    from payments.models import Payment

    since = timezone.now() - timedelta(minutes=RESUME_MINUTES)
    for payment in (Payment.objects.filter(user=user, success=False, created_at__gte=since,
                                           order_id__startswith="sub-", currency=currency)
                    .order_by("-id")[:10]):
        if payment.error:
            continue
        request, response = payment.request or {}, payment.response or {}
        if response.get("callbacks") or str(request.get("pay_method") or "") != method:
            continue
        if rate is not None and str(request.get("rate_kgs_to_rub") or "") != str(rate):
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
                   pay_currency: str = "", return_to: str = "/pricing") -> dict:
    """Начать оплату подписки. CheckoutError — отказ.

    pay_currency "RUB" — ЮKassa (способ оплаты в сомах тогда ничего не значит);
    иначе сомы: method "elqr" — единый QR (в ответе счёт для нашего экрана, а не
    ссылка), другой способ или пусто — страница FreedomPay.
    """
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
    pay_currency = str(pay_currency or "").strip().upper()
    if pay_currency not in PAY_CURRENCIES:
        raise CheckoutError("currency_unavailable")
    blocking = change_blocked(user, plan, period)
    if blocking is not None:
        raise CheckoutError("change_after_end", 409, ends_at=blocking.ends_at.isoformat(),
                            plan=blocking.plan.name)

    if pay_currency == "RUB":
        return _checkout_yookassa(request, plan, period, price, return_to)
    method = str(method or "").strip().lower()
    if method == "elqr":
        return _checkout_gopay(request, plan, period, price, return_to)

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

    product = product_for(plan, period, price)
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


# ------------------------------------------------------------------ единый QR (GoPay)

def _is_subscription_invoice(invoice) -> bool:
    from .service import is_subscription_payment

    return is_subscription_payment(getattr(invoice, "payment", None))


def _resumable_qr(user, plan, period: str, price: Decimal, env: str):
    """Неоплаченный QR той же подписки, к которому можно вернуться, или None.

    Те же правила, что у пакетов (payments.gopay.service.find_resumable): ни
    оплаченный, ни закрытый, ни оставленный, ни заведённый в другой среде, ни
    почти истёкший счёт не возвращаем; плюс условия тарифа должны совпасть.
    """
    from payments.gopay.service import RESUME_MIN_SECONDS_LEFT
    from payments.models import GoPayInvoice

    candidates = (GoPayInvoice.objects.select_related("payment")
                  .filter(payment__user=user, payment__success=False,
                          payment__order_id__startswith="sub-",
                          status__in=GoPayInvoice.OPEN_STATES,
                          cancel_requested_at__isnull=True, env=env,
                          expires_at__gt=timezone.now() + timedelta(seconds=RESUME_MIN_SECONDS_LEFT))
                  .order_by("-created_at", "-id"))[:10]
    for invoice in candidates:
        product = (invoice.payment.request or {}).get("product") or {}
        try:
            same = (product.get("plan_id") == plan.pk and product.get("period") == period
                    and Decimal(str(product.get("price") or "0")) == price
                    and invoice.payment.amount == price
                    and int(product.get("weekly_credits") or 0) == plan.weekly_credits)
        except (TypeError, ValueError, ArithmeticError):
            same = False
        if same:
            return invoice
    return None


def _checkout_gopay(request, plan, period: str, price: Decimal, return_to: str) -> dict:
    """Счёт единого QR (GoPay) для нашего экрана оплаты — как у пакетов.

    Повторяет правила plans.views.TokenPurchaseView._purchase_via_gopay: сначала
    GoPay, блокировки потом (сетевой вызов под замком строки подвесил бы вебхук и
    сверку); те же пределы частоты — общие с пакетами, чтобы подписка не удваивала
    человеку число попыток; одно создание за раз; «тест только сотрудникам».

    Отличия: скидок у подписки нет — нечего и переносить; вытесняются только
    прежние QR подписок этого человека. QR пакета, если он открыт, не трогаем:
    за ним может быть закреплена скидка «при уходе».

    Подписка оформляется не здесь, а когда GoPay ответит COMMITTED на наш запрос
    статуса (payments/gopay/service.py → _credit_token_package_for_payment).
    """
    from django.core.cache import cache

    from core.langutils import request_lang
    from payments import kgs_methods
    from payments.gopay import config as gopay_config
    from payments.gopay import service as gopay_service
    from payments.gopay.client import GoPayError
    from payments.gopay.views import _enqueue_cancel
    from payments.models import Payment
    from payments.views import _log_payment_event
    from plans.views import _bucket_hits, _client_ip, _gopay_buyer_email, _gopay_return_url

    gopay_logger = logging.getLogger("payments.gopay")
    user = request.user
    if not kgs_methods.is_available("elqr", user):
        raise CheckoutError("method_unavailable")
    env = gopay_config.env()
    if env == gopay_config.ENV_TEST and not gopay_config.is_staff_user(user):
        raise CheckoutError("method_unavailable")
    if price > Decimal("999999.99"):
        # Больше GoPay не примет (сумма — до восьми знаков до запятой).
        raise CheckoutError("method_unavailable")
    lifetime = gopay_config.lifetime_seconds()

    if _bucket_hits(f"gopay:purchase:{user.id}", 60) > 10:
        raise CheckoutError("qr_too_often", 429)

    existing = _resumable_qr(user, plan, period, price, env)
    if existing is not None:
        return gopay_service.invoice_json(existing, resumed=True)

    stale = [inv for inv in gopay_service.open_invoices_for(user) if _is_subscription_invoice(inv)]
    if gopay_service.open_at_provider_count(user) >= gopay_service.MAX_OPEN_AT_PROVIDER:
        raise CheckoutError("qr_too_many_open_invoices", 429)

    ip = _client_ip(request)
    if ip and _bucket_hits(f"gopay:purchase:ip:{ip}", 600) > 60:
        raise CheckoutError("qr_too_often", 429)
    if _bucket_hits("gopay:purchase:all", 60) > 200:
        if cache.add("gopay:purchase:all:alert", 1, 60):
            gopay_logger.error("gopay: больше 200 новых счетов за минуту — создание приостановлено")
        raise CheckoutError("qr_too_often", 429)

    # Одно создание за раз на тариф и срок. Замок снимается на КАЖДОМ выходе:
    # после успеха — когда запись платежа станет видна другим запросам.
    guard_key = f"gopay:create:{user.id}:sub{plan.pk}{period[:1]}"
    if not cache.add(guard_key, "1", 90):
        raise CheckoutError("qr_too_often", 429)
    created = False
    try:
        order_id = order_id_for(user, plan, period)
        if len(order_id) > 32:
            # Предел GoPay. При нынешних номерах недостижим, но молча обрезанный
            # номер заказа — это платёж, который не найти.
            gopay_logger.error("gopay: номер заказа подписки длиннее 32 символов user=%s plan=%s",
                               user.id, plan.pk)
            raise CheckoutError("qr_config_error", 502)
        lang = request_lang(request)
        payment = Payment.objects.create(
            user=user, provider="gopay", amount=price, currency="KGS", order_id=order_id,
            description=f"Subscription {plan.code}/{period} (qr)",
            # Тестовая среда: оформление проверяется целиком, но в выручку не идёт.
            is_test=(env == gopay_config.ENV_TEST),
            request={
                "provider": "gopay",
                "pay_method": "elqr",
                "product": product_for(plan, period, price),
                "return_to": return_to,
                "base_amount": str(price),
                "gopay": {"env": env, "lifetime": lifetime,
                          "package_name": label_for(plan_name_for(plan, lang), period, lang)},
            },
            response={})

        try:
            period_text = "месяц" if period == PERIOD_MONTH else "год"
            invoice = gopay_service.create_invoice(
                payment,
                description=(f"EsAI: подписка «{plan.name}» на {period_text} — "
                             f"{plan.weekly_credits} кредитов в неделю")[:255],
                lifetime_seconds=lifetime,
                buyer_email=_gopay_buyer_email(user),
                success_url=_gopay_return_url(return_to, "tokens_success"),
                failure_url=_gopay_return_url(return_to, "tokens_failed"),
            )
        except GoPayError as exc:
            # В ошибке платежа — только наш короткий код: ни текста GoPay, ни ключей.
            payment.error = f"gopay_create_failed:{exc.code}"[:200]
            payment.save(update_fields=["error"])
            _log_payment_event(payment, "gopay_create_failed")
            gopay_logger.warning("gopay: счёт подписки не создан order=%s code=%s kind=%s",
                                 order_id, exc.code, exc.kind)
            if exc.kind == "rate_limited":
                raise CheckoutError("qr_too_often", 429) from None
            if exc.kind in ("auth", "org_inactive", "not_configured", "mismatch"):
                raise CheckoutError("qr_config_error", 502) from None
            raise CheckoutError("qr_request_failed", 502) from None

        # Новый QR есть — прежние QR подписок вытесняем (после запроса к GoPay,
        # чтобы под сетевым вызовом не держать ни одной существовавшей строки).
        for inv in stale:
            if gopay_service.mark_abandoned(inv, "superseded"):
                transaction.on_commit(lambda i=inv.id: _enqueue_cancel(i, "superseded"))
        _log_payment_event(payment, "gopay_created")
        invoice.payment = payment
        answer = gopay_service.invoice_json(invoice)
        created = True
        return answer
    finally:
        if created:
            transaction.on_commit(lambda: cache.delete(guard_key))
        else:
            cache.delete(guard_key)


# ------------------------------------------------------------------ рубли (ЮKassa)

def _checkout_yookassa(request, plan, period: str, price: Decimal, return_to: str) -> dict:
    """Оплата подписки в рублях через ЮKassa — как у пакетов (_purchase_via_yookassa).

    Цена тарифа хранится в сомах: рубли считаем по курсу витрины и записываем его в
    платёж. Подписка оформляется не здесь, а на вебхуке или сверке, после того как
    API ЮKassa подтвердит оплату именно этой суммы (payments.views.apply_yookassa_state).
    """
    from payments import yookassa as yk
    from payments.models import Payment
    from payments.views import _frontend_absolute_url

    user = request.user
    if not yk.is_configured():
        raise CheckoutError("yookassa_config_missing", 502)
    rate = rub_rate()
    if rate is None:
        raise CheckoutError("currency_rate_invalid", 502)
    amount = rub_amount(price, rate)
    if amount <= 0:
        raise CheckoutError("plan_unavailable", 404)

    existing, url = _pending(user, plan, period, price, "", currency="RUB", rate=rate)
    if url:
        return {"redirect_url": url, "order_id": existing.order_id, "amount": str(existing.amount),
                "currency": existing.currency, "resumed": True}

    order_id = order_id_for(user, plan, period)
    payment = Payment.objects.create(
        user=user, provider="yookassa", amount=amount, currency="RUB", order_id=order_id,
        description=f"Subscription {plan.code}/{period} (YooKassa)", is_test=settings.DEBUG,
        request={
            "provider": "yookassa",
            "product": product_for(plan, period, price),
            "kgs_price": str(price),
            "base_amount": str(price),
            "rate_kgs_to_rub": str(rate),
            "return_to": return_to,
        },
        response={})

    period_text = "месяц" if period == PERIOD_MONTH else "год"
    try:
        data = yk.create_payment(
            amount=format(amount, "f"),
            currency="RUB",
            description=f"EsAI: подписка «{plan.name}» на {period_text}"[:YOOKASSA_DESCRIPTION_MAX],
            return_url=_frontend_absolute_url(request, return_to, {"payment": "tokens_success"}),
            metadata={"order_id": order_id, "user_id": str(user.pk)},
            # Ключ идемпотентности = номер заказа: повтор запроса не заведёт второй платёж.
            idempotence_key=order_id,
        )
    except Exception as exc:  # noqa: BLE001 — любая ошибка создания = отказ покупателю
        payment.error = f"yookassa_create_failed:{type(exc).__name__}"[:200]
        payment.save(update_fields=["error"])
        logger.warning("subscriptions: платёж ЮKassa не создан order=%s err=%s", order_id,
                       type(exc).__name__)
        raise CheckoutError("yookassa_request_failed", 502) from None

    data = data if isinstance(data, dict) else {}
    url = (data.get("confirmation") or {}).get("confirmation_url")
    payment.response = {"yookassa_create": data, "redirect_url": url}
    if not url:
        payment.error = "yookassa_confirmation_url_missing"
        payment.save(update_fields=["response", "error"])
        raise CheckoutError("yookassa_request_failed", 502)
    # id платежа ЮKassa связывает вебхук и сверку с нашим заказом.
    payment.request = {**(payment.request or {}), "yookassa_payment_id": data.get("id")}
    payment.save(update_fields=["response", "request"])
    return {"redirect_url": url, "order_id": order_id, "amount": str(amount), "currency": "RUB"}
