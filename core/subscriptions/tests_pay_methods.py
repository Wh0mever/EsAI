# -*- coding: utf-8 -*-
"""Подписка единым QR (GoPay) и в рублях (ЮKassa) — Fara 09.12.

Ни один тест не ходит в сеть: GoPay — «банк» с памятью из payments.tests_gopay_flow,
у ЮKassa подменены create_payment / fetch_payment, у FreedomPay — requests.post.

Главное: QR подписки и рублёвая оплата оформляют подписку ровно один раз и
только на подтверждённую сумму; рубли не складываются с сомами в выручке;
QR подписки не трогает открытый QR пакета (за ним может стоять скидка).
"""
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from payments.gopay import service as gopay_service
from payments.models import GoPayInvoice, Payment
from payments.tests_gopay_flow import FLOW_SETTINGS, NETWORK_DOWN, FlowCase
from payments.views import apply_yookassa_state

from .models import Subscription, SubscriptionCharge
from .tests import CHECKOUT, LIST, _fp_ok, balance, make_plan, pay, make_payment
from .views_manage import revenue_kgs

PENDING = "/api/plans/purchase/pending/"
SUB_SETTINGS = dict(FLOW_SETTINGS, SUBSCRIPTIONS_MODE="on")
RUB_CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                          "LOCATION": "subscriptions-rub-tests"}}
RUB_SETTINGS = dict(SUBSCRIPTIONS_MODE="on", CACHES=RUB_CACHES,
                    YOOKASSA_SHOP_ID="shop", YOOKASSA_SECRET_KEY="secret",
                    CURRENCY_KGS_TO_RUB_RATE=1.1,
                    FREEDOM_PAY_MERCHANT_ID="m1", FREEDOM_PAY_TOKEN="secret",
                    FREEDOM_PAY_INIT_PAYMENT_URL="https://fp.example/init_payment.php",
                    SITE_BASE_URL="https://esai.example")


# ------------------------------------------------------------------ единый QR

@override_settings(**SUB_SETTINGS)
class SubscriptionQrTests(FlowCase):
    def setUp(self):
        super().setUp()
        notify = mock.patch("subscriptions.service.notify_activation")
        notify.start()
        self.addCleanup(notify.stop)
        self.plan = make_plan()

    def checkout(self, client=None, **data):
        body = {"plan_id": self.plan.pk, "period": "month", "method": "elqr"}
        body.update(data)
        return (client or self.client).post(CHECKOUT, body, format="json")

    def test_qr_checkout_answers_with_an_invoice_for_our_screen(self):
        r = self.checkout(return_to="/studio")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.data["kind"], r.data["provider"], r.data["ui_state"]),
                         ("qr", "gopay", "awaiting_payment"))
        self.assertEqual((r.data["amount"], r.data["currency"]), ("990.00", "KGS"))
        self.assertEqual(r.data["subscription"], {"plan_id": self.plan.pk, "period": "month",
                                                  "days": 30, "weekly_credits": 350})
        self.assertEqual(r.data["package"]["name"], "Подписка «Plus» · месяц")
        # Разом кредиты не приходят — «пакетных» кредитов у подписки нет.
        self.assertEqual(r.data["credits"], {"total": 0, "credited": 0})
        payment = Payment.objects.get(order_id=r.data["order_id"])
        self.assertTrue(payment.order_id.startswith(f"sub-{self.user.pk}-{self.plan.pk}m-"))
        self.assertLessEqual(len(payment.order_id), 32)
        self.assertEqual((payment.provider, payment.amount, payment.currency, payment.success),
                         ("gopay", Decimal("990"), "KGS", False))
        self.assertEqual(payment.request["product"]["kind"], "subscription")
        self.assertEqual(payment.request["pay_method"], "elqr")
        self.assertEqual(payment.request["return_to"], "/studio")
        self.assertEqual(self.bank.count("/v1/payments"), 1)
        self.assertEqual(self.bank.bodies("/v1/payments")[0]["order_id"], payment.order_id)

    def test_english_buyer_sees_an_english_label(self):
        self.plan.name_en = "Plus EN"
        self.plan.save(update_fields=["name_en"])
        r = self.client.post(f"{CHECKOUT}?lang=en",
                             {"plan_id": self.plan.pk, "period": "year", "method": "elqr"},
                             format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["package"]["name"], "Plus EN subscription · 1 year")
        self.assertEqual((r.data["amount"], r.data["subscription"]["days"]), ("9990.00", 365))

    def test_second_click_returns_the_same_qr(self):
        first = self.checkout()
        second = self.checkout()
        self.assertEqual(second.status_code, 200, second.content)
        self.assertEqual(second.data["order_id"], first.data["order_id"])
        self.assertTrue(second.data["resumed"])
        self.assertEqual(self.bank.count("/v1/payments"), 1)

    def test_paid_qr_activates_the_subscription_once(self):
        r = self.checkout()
        invoice = GoPayInvoice.objects.get(payment__order_id=r.data["order_id"])
        self.bank.pay(invoice)
        self.assertEqual(gopay_service.refresh_invoice(invoice), "credited")
        sub = Subscription.objects.get(user=self.user)
        self.assertEqual((sub.status, sub.weekly_credits, sub.price, sub.currency),
                         ("active", 350, Decimal("990.00"), "KGS"))
        self.assertEqual(balance(self.user), 350)
        # Повторная проверка — не второе оформление.
        gopay_service.refresh_invoice(invoice)
        self.assertEqual(SubscriptionCharge.objects.count(), 1)
        self.assertEqual(balance(self.user), 350)
        # Экран оплаты видит «оплачено» и норму подписки.
        status = self.client.get(f"/api/plans/purchase/qr/{invoice.payment.order_id}/")
        self.assertEqual(status.data["ui_state"], "paid")
        self.assertEqual(status.data["subscription"]["weekly_credits"], 350)

    def test_qr_paid_with_another_amount_is_not_activated(self):
        r = self.checkout()
        invoice = GoPayInvoice.objects.get(payment__order_id=r.data["order_id"])
        self.bank.pay(invoice, amount="9.00")
        self.assertEqual(gopay_service.refresh_invoice(invoice), "mismatch")
        self.assertFalse(Subscription.objects.exists())
        self.assertEqual(balance(self.user), 0)

    def test_new_subscription_qr_supersedes_the_old_one_but_not_a_package_qr(self):
        package_qr = self.make_invoice()
        first = self.checkout()
        second = self.checkout(period="year")
        self.assertNotEqual(second.data["order_id"], first.data["order_id"])
        old = GoPayInvoice.objects.get(payment__order_id=first.data["order_id"])
        self.assertIsNotNone(old.cancel_requested_at)
        self.assertEqual(old.flags.get("abandoned"), "superseded")
        self.assertIsNone(self.reload(package_qr).cancel_requested_at)

    def test_closed_method_and_test_env_for_buyers_are_refused(self):
        with override_settings(KGS_METHODS_MODE="off"):
            r = self.checkout()
        self.assertEqual((r.status_code, r.data["detail"]), (400, "method_unavailable"))
        with override_settings(GOPAY_ENV="test"):
            r = self.checkout()
            self.assertEqual((r.status_code, r.data["detail"]), (400, "method_unavailable"))
            staff = APIClient()
            staff.force_authenticate(self.staff)
            ok = self.checkout(client=staff)
        self.assertEqual(ok.status_code, 200, ok.content)
        self.assertTrue(Payment.objects.get(order_id=ok.data["order_id"]).is_test)
        self.assertFalse(Payment.objects.filter(user=self.user).exists())

    def test_gopay_failure_is_a_clear_refusal_and_releases_the_lock(self):
        self.bank.always("/v1/payments", NETWORK_DOWN)
        r = self.checkout()
        self.assertEqual(r.status_code, 502)
        self.assertIn(r.data["detail"], ("qr_request_failed", "qr_config_error"))
        payment = Payment.objects.get(user=self.user)
        self.assertTrue(payment.error.startswith("gopay_create_failed:"))
        self.assertIsNone(cache.get(f"gopay:create:{self.user.id}:sub{self.plan.pk}m"))
        self.assertFalse(Subscription.objects.exists())

    def test_another_plan_is_still_blocked_until_the_current_ends(self):
        other = make_plan(code="pro", weekly=1400, month="2990", year="")
        pay(make_payment(self.user, other))
        r = self.checkout()
        self.assertEqual((r.status_code, r.data["detail"]), (409, "change_after_end"))
        self.assertEqual(self.bank.count("/v1/payments"), 0)

    def test_pending_banner_names_the_subscription_while_its_price_holds(self):
        r = self.checkout()
        pending = self.client.get(PENDING).data["pending"]
        self.assertEqual((pending["kind"], pending["order_id"]), ("qr", r.data["order_id"]))
        self.assertEqual(pending["package"], "Подписка «Plus» · месяц")
        # Цену тарифа поменяли — к прежнему QR больше не зовём.
        self.plan.price_month = Decimal("1190")
        self.plan.save(update_fields=["price_month"])
        self.assertIsNone(self.client.get(PENDING).data["pending"])


# ------------------------------------------------------------------ рубли

def _yk_created(order_id="", **_):
    return {"id": "yk-sub-1", "status": "pending",
            "confirmation": {"confirmation_url": "https://yoomoney.example/checkout/yk-sub-1"}}


def _fresh(order_id, value="1089.00", currency="RUB", status="succeeded", paid=True):
    return {"id": "yk-sub-1", "status": status, "paid": paid,
            "amount": {"value": value, "currency": currency},
            "metadata": {"order_id": order_id}}


@override_settings(**RUB_SETTINGS)
class SubscriptionRubTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        notify = mock.patch("subscriptions.service.notify_activation")
        self.notify = notify.start()
        self.addCleanup(notify.stop)
        self.user = get_user_model().objects.create_user(email="rub-sub@example.com", password="x")
        self.plan = make_plan()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def checkout(self, **data):
        body = {"plan_id": self.plan.pk, "period": "month", "pay_currency": "RUB"}
        body.update(data)
        with mock.patch("payments.yookassa.create_payment", side_effect=_yk_created) as create:
            r = self.client.post(CHECKOUT, body, format="json")
        return r, create

    def test_rub_checkout_goes_to_yookassa_at_the_showcase_rate(self):
        r, create = self.checkout(method="elqr", return_to="/studio")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["currency"], "RUB")
        self.assertEqual(r.data["amount"], "1089.00")           # 990 сом × 1.1
        self.assertEqual(r.data["redirect_url"], "https://yoomoney.example/checkout/yk-sub-1")
        payment = Payment.objects.get(order_id=r.data["order_id"])
        self.assertEqual((payment.provider, payment.amount, payment.currency),
                         ("yookassa", Decimal("1089.00"), "RUB"))
        self.assertEqual(payment.request["product"]["price"], "990.00")
        self.assertEqual(payment.request["rate_kgs_to_rub"], "1.1")
        self.assertEqual(payment.request["yookassa_payment_id"], "yk-sub-1")
        # Рубли — всегда ЮKassa: способ оплаты в сомах тут ничего не значит.
        self.assertNotIn("pay_method", payment.request)
        kwargs = create.call_args.kwargs
        self.assertEqual((kwargs["amount"], kwargs["currency"]), ("1089.00", "RUB"))
        self.assertEqual(kwargs["metadata"]["order_id"], payment.order_id)
        self.assertEqual(kwargs["idempotence_key"], payment.order_id)
        self.assertEqual(kwargs["return_url"], "https://esai.example/studio?payment=tokens_success")
        self.assertLessEqual(len(kwargs["description"]), 128)

    def test_card_shows_the_ruble_sum_the_checkout_charges(self):
        """Рубли на карточке считает сервер тем же курсом и округлением, что и оплата:
        запасной курс в браузере больше не может развести карточку и сумму в ЮKassa."""
        self.plan.price_year = Decimal("9990")
        self.plan.save(update_fields=["price_year"])
        periods = self.client.get(LIST).data["plans"][0]["periods"]
        self.assertEqual((periods["month"]["price_rub"], periods["month"]["price_per_month_rub"]),
                         ("1089.00", "1089"))
        self.assertEqual((periods["year"]["price_rub"], periods["year"]["price_per_month_rub"]),
                         ("10989.00", "903"))                   # 10 989 ₽ / (365/30) ≈ 903, как у сомов
        r, _ = self.checkout()
        self.assertEqual(r.data["amount"], periods["month"]["price_rub"])
        year, _ = self.checkout(period="year")
        self.assertEqual(year.data["amount"], periods["year"]["price_rub"])
        with override_settings(CURRENCY_KGS_TO_RUB_RATE=0):
            bad = self.client.get(LIST).data["plans"][0]["periods"]["month"]
        self.assertNotIn("price_rub", bad)                      # курса нет — рублей на карточке нет

    def test_second_click_reuses_the_link_until_the_rate_changes(self):
        first, _ = self.checkout()
        second, create = self.checkout()
        self.assertEqual(second.data["order_id"], first.data["order_id"])
        self.assertTrue(second.data["resumed"])
        create.assert_not_called()
        with override_settings(CURRENCY_KGS_TO_RUB_RATE=1.2):
            third, create = self.checkout()
        self.assertNotEqual(third.data["order_id"], first.data["order_id"])
        self.assertEqual(third.data["amount"], "1188.00")
        create.assert_called_once()

    def test_som_and_ruble_links_are_never_swapped(self):
        with mock.patch("subscriptions.checkout.requests.post", side_effect=_fp_ok):
            som = self.client.post(CHECKOUT, {"plan_id": self.plan.pk, "period": "month"},
                                   format="json")
        rub, _ = self.checkout()
        self.assertNotEqual(rub.data["order_id"], som.data["order_id"])
        self.assertNotIn("resumed", rub.data)
        with mock.patch("subscriptions.checkout.requests.post", side_effect=_fp_ok) as post:
            again = self.client.post(CHECKOUT, {"plan_id": self.plan.pk, "period": "month"},
                                     format="json")
        self.assertEqual(again.data["order_id"], som.data["order_id"])
        self.assertEqual(again.data["currency"], "KGS")
        post.assert_not_called()

    def test_paid_ruble_order_activates_the_subscription_once(self):
        r, _ = self.checkout()
        payment = Payment.objects.get(order_id=r.data["order_id"])
        self.assertEqual(apply_yookassa_state(payment, _fresh(payment.order_id), source="yookassa_webhook"),
                         "credited")
        sub = Subscription.objects.get(user=self.user)
        self.assertEqual((sub.status, sub.weekly_credits, sub.price, sub.currency),
                         ("active", 350, Decimal("1089.00"), "RUB"))
        self.assertEqual(balance(self.user), 350)
        # Повтор вебхука и сверка — не второе оформление.
        apply_yookassa_state(payment, _fresh(payment.order_id), source="yookassa_reconcile")
        self.assertEqual(SubscriptionCharge.objects.count(), 1)
        self.assertEqual(balance(self.user), 350)

    def test_ruble_activation_notifies_only_after_commit(self):
        """Уведомление — после коммита, как у карты и QR: внутри транзакции с заблокированным
        платежом его сбой на PostgreSQL откатил бы и оплаченное оформление."""
        r, _ = self.checkout()
        payment = Payment.objects.get(order_id=r.data["order_id"])
        with self.captureOnCommitCallbacks(execute=False) as callbacks:
            self.assertEqual(apply_yookassa_state(payment, _fresh(payment.order_id),
                                                  source="yookassa_webhook"), "credited")
            self.notify.assert_not_called()
        self.assertEqual(Subscription.objects.get(user=self.user).status, "active")
        for callback in callbacks:
            callback()
        self.notify.assert_called_once()

    def test_webhook_goes_through_the_api_answer(self):
        r, _ = self.checkout()
        order_id = r.data["order_id"]
        with mock.patch("payments.yookassa.fetch_payment", return_value=_fresh(order_id)):
            hook = APIClient().post("/api/payments/yookassa/webhook/",
                                    {"event": "payment.succeeded", "object": {"id": "yk-sub-1"}},
                                    format="json")
        self.assertEqual(hook.status_code, 200)
        self.assertTrue(Payment.objects.get(order_id=order_id).success)
        self.assertEqual(Subscription.objects.get(user=self.user).status, "active")

    def test_wrong_ruble_amount_is_not_activated(self):
        r, _ = self.checkout()
        payment = Payment.objects.get(order_id=r.data["order_id"])
        # Сумма в сомах вместо рублей — не та оплата.
        self.assertEqual(apply_yookassa_state(payment, _fresh(payment.order_id, value="990.00"),
                                              source="yookassa_webhook"), "mismatch")
        self.assertFalse(Subscription.objects.exists())
        self.assertEqual(balance(self.user), 0)

    def test_refusals(self):
        with override_settings(YOOKASSA_SHOP_ID=""):
            r, create = self.checkout()
        self.assertEqual((r.status_code, r.data["detail"]), (502, "yookassa_config_missing"))
        create.assert_not_called()
        r, _ = self.checkout(pay_currency="USD")
        self.assertEqual((r.status_code, r.data["detail"]), (400, "currency_unavailable"))
        with mock.patch("payments.yookassa.create_payment", side_effect=RuntimeError("down")):
            r = self.client.post(CHECKOUT, {"plan_id": self.plan.pk, "period": "month",
                                            "pay_currency": "RUB"}, format="json")
        self.assertEqual((r.status_code, r.data["detail"]), (502, "yookassa_request_failed"))
        self.assertEqual(Payment.objects.get(order_id__startswith="sub-").error,
                         "yookassa_create_failed:RuntimeError")
        self.assertFalse(Subscription.objects.exists())

    def test_admin_revenue_counts_rubles_at_the_som_price(self):
        pay(make_payment(self.user, self.plan))                    # 990 сом
        r, _ = self.checkout()
        payment = Payment.objects.get(order_id=r.data["order_id"])
        apply_yookassa_state(payment, _fresh(payment.order_id), source="yookassa_webhook")
        self.assertEqual(SubscriptionCharge.objects.count(), 2)
        self.assertEqual(revenue_kgs(SubscriptionCharge.objects.all()), Decimal("1980.00"))
