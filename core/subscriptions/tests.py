# -*- coding: utf-8 -*-
"""Подписки (ТЗ Fara 08.12.2026, C2): недельная норма, оплата, возврат, витрина, админка.

Время в тестах с неделями — свои часы (django.utils.timezone.now подменён): журнал
кредитов, недели и сроки подписки живут в одном времени, и «прошла неделя» — это
просто шаг часов.
"""
import importlib
import uuid
from datetime import datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal
from unittest import mock
from urllib.parse import urlencode

import requests
from django.apps import apps as global_apps
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.db import transaction
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from payments.freedompay import make_api_signature
from payments.models import Payment
from plans.models import TokenPackage, TokenTransaction
from plans.wallet import charge_tokens, clawback_tokens, credit_tokens, transferable_tokens

from . import access, economics, service, showcase
from .models import (PERIOD_DAYS, WEEK, AllowanceWindow, Subscription, SubscriptionCharge,
                     SubscriptionPlan, credits_per_days)

User = get_user_model()
T0 = datetime(2026, 12, 1, 9, 0, tzinfo=dt_timezone.utc)
SECRET = "secret"
FP_SETTINGS = dict(FREEDOM_PAY_MERCHANT_ID="m1", FREEDOM_PAY_TOKEN=SECRET,
                   FREEDOM_PAY_INIT_PAYMENT_URL="https://fp.example/init_payment.php",
                   YOOKASSA_SHOP_ID="", YOOKASSA_SECRET_KEY="")
LIST = "/api/subscriptions/"
CHECKOUT = "/api/subscriptions/checkout/"
MANAGE = "/api/manage/subscriptions/"
POSTBACK = "/api/payments/tokens/postback/"


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now

    def tick(self, **kw):
        self.now = self.now + timedelta(**kw)
        return self.now

    def at(self, moment):
        self.now = moment
        return self.now


class ClockMixin:
    def start_clock(self, start=T0):
        self.clock = Clock(start)
        patcher = mock.patch("django.utils.timezone.now", self.clock)
        patcher.start()
        self.addCleanup(patcher.stop)


def make_plan(code="plus", weekly=350, month="990", year="9990", **kw):
    kw.setdefault("name", code.title())
    kw.setdefault("is_active", True)
    return SubscriptionPlan.objects.create(
        code=code, weekly_credits=weekly,
        price_month=Decimal(month) if month else None,
        price_year=Decimal(year) if year else None, **kw)


def make_payment(user, plan, period="month", *, amount=None, weekly=None):
    price = Decimal(amount) if amount is not None else plan.price_for(period)
    product = {"kind": "subscription", "plan_id": plan.pk, "plan_code": plan.code,
               "plan_name": plan.name, "period": period, "days": PERIOD_DAYS.get(period, 0),
               "weekly_credits": weekly or plan.weekly_credits, "price": str(price)}
    return Payment.objects.create(
        user=user, amount=price, currency="KGS",
        order_id=f"sub-{user.pk}-{plan.pk}{period[:1]}-{uuid.uuid4().hex[:10]}",
        request={"product": product}, response={})


def pay(payment):
    """Как постбэк FreedomPay: под замком платежа, через общую точку исполнения."""
    from payments.views import _credit_token_package_for_payment

    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        locked.success = True
        _credit_token_package_for_payment(locked, locked.order_id)
        locked.save()
    return locked


def refund(payment):
    from payments.views import _clawback_token_package_for_payment

    with transaction.atomic():
        locked = Payment.objects.select_for_update().get(pk=payment.pk)
        _clawback_token_package_for_payment(locked, locked.order_id, {})
        locked.success = False
        locked.save()
    return locked


def balance(user):
    return int(User.objects.filter(pk=user.pk).values_list("token_balance", flat=True).first() or 0)


def _fp_ok(*args, **kwargs):
    resp = mock.MagicMock(status_code=200)
    order_id = (kwargs.get("data") or {}).get("pg_order_id")
    resp.json.return_value = {"pg_status": "ok", "pg_redirect_url": f"https://pay.example/{order_id}"}
    return resp


class _Quiet:
    """Уведомления об оформлении (сайт + Telegram) к делу большинства тестов не относятся."""

    def quiet(self):
        patcher = mock.patch("subscriptions.service.notify_activation")
        self.notify = patcher.start()
        self.addCleanup(patcher.stop)


# ------------------------------------------------------------------ арифметика

class MathTests(SimpleTestCase):
    def test_credits_per_period(self):
        self.assertEqual(credits_per_days(350, 30), 1500)      # 4 недели + 2/7 недели
        self.assertEqual(credits_per_days(350, 365), 18250)    # 52 недели + 1/7
        self.assertEqual(credits_per_days(168, 30), 720)
        self.assertEqual(credits_per_days(1400, 30), 6000)
        self.assertEqual(credits_per_days(0, 30), 0)

    def test_window_credits(self):
        t = T0
        self.assertEqual(service.window_credits(350, t, t + WEEK), 350)
        self.assertEqual(service.window_credits(350, t, t + timedelta(days=8)), 350)
        self.assertEqual(service.window_credits(350, t, t + timedelta(days=2)), 100)
        self.assertEqual(service.window_credits(350, t, t + timedelta(days=3, hours=12)), 175)
        # Короткий хвост — хотя бы кредит, пустой отрезок — ничего.
        self.assertEqual(service.window_credits(350, t, t + timedelta(microseconds=1)), 1)
        self.assertEqual(service.window_credits(350, t, t), 0)
        self.assertEqual(service.window_credits(350, t, t - timedelta(days=1)), 0)

    def test_plan_prices(self):
        plan = SubscriptionPlan(code="x", name="X", weekly_credits=350, price_month=Decimal("990"),
                                price_year=None)
        self.assertEqual(plan.price_for("month"), Decimal("990"))
        self.assertIsNone(plan.price_for("year"))
        self.assertIsNone(plan.price_for("week"))
        plan.price_month = Decimal("0")
        self.assertIsNone(plan.price_for("month"))
        self.assertEqual(plan.credits_for("year"), 18250)


# ------------------------------------------------------------------ оформление

class ActivationTests(_Quiet, ClockMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.start_clock()
        self.quiet()
        self.user = User.objects.create_user(email="sub@example.com", password="x")
        self.plan = make_plan()

    def test_payment_starts_subscription_and_grants_first_week(self):
        payment = pay(make_payment(self.user, self.plan))
        sub = Subscription.objects.get(user=self.user)
        self.assertEqual((sub.plan_id, sub.period, sub.weekly_credits, sub.status),
                         (self.plan.pk, "month", 350, "active"))
        self.assertEqual((sub.starts_at, sub.ends_at), (T0, T0 + timedelta(days=30)))
        self.assertEqual(sub.price, Decimal("990"))
        charge = SubscriptionCharge.objects.get(subscription=sub)
        self.assertEqual((charge.kind, charge.payment_id, charge.days, charge.amount),
                         ("start", payment.pk, 30, Decimal("990")))
        window = AllowanceWindow.objects.get(subscription=sub)
        self.assertEqual((window.index, window.credits, window.closed_at), (0, 350, None))
        self.assertEqual((window.starts_at, window.ends_at), (T0, T0 + WEEK))
        grant = TokenTransaction.objects.get(user=self.user, reason="subscription")
        self.assertEqual(grant.delta, 350)
        self.assertEqual((grant.meta["window_id"], grant.meta["subscription_id"]), (window.pk, sub.pk))
        self.assertEqual(balance(self.user), 350)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_paid)
        self.assertIsNotNone(self.user.first_paid_at)
        self.assertTrue(payment.response["token_purchase_applied"])
        self.assertTrue(payment.response["subscription_applied"])
        self.assertEqual(payment.response["subscription_id"], sub.pk)
        self.notify.assert_called_once_with(payment.user, sub.pk, "start")
        # Пакет кредитов по такому платежу не начисляется.
        self.assertFalse(TokenTransaction.objects.filter(user=self.user, reason="purchase").exists())

    def test_same_payment_is_fulfilled_once(self):
        from payments.views import _credit_token_package_for_payment

        payment = pay(make_payment(self.user, self.plan))
        # Даже если флаг «исполнен» потерялся — второй раз ничего не начисляется.
        payment.response = {}
        _credit_token_package_for_payment(payment, payment.order_id)
        self.assertTrue(payment.response["token_purchase_applied"])
        self.assertEqual(Subscription.objects.count(), 1)
        self.assertEqual(SubscriptionCharge.objects.count(), 1)
        self.assertEqual(TokenTransaction.objects.filter(reason="subscription").count(), 1)
        self.assertEqual(balance(self.user), 350)

    def test_broken_product_is_refused(self):
        for over in ({"period": "week"}, {"weekly_credits": 0}):
            with self.subTest(over=over):
                payment = make_payment(self.user, self.plan)
                payment.request["product"].update(over)
                with self.assertRaises(ValueError):
                    service.activate_for_payment(payment, payment.order_id)
        self.assertFalse(Subscription.objects.exists())

    def test_deferred_notification_goes_after_commit(self):
        payment = make_payment(self.user, self.plan)
        with self.captureOnCommitCallbacks(execute=True) as callbacks:
            with transaction.atomic():
                service.activate_for_payment(payment, payment.order_id, defer_notify=True)
                self.notify.assert_not_called()
        self.assertEqual(len(callbacks), 1)
        self.notify.assert_called_once()

    def test_package_payment_is_untouched(self):
        package = TokenPackage.objects.create(name="A", tokens=500, price=Decimal("490"))
        payment = Payment.objects.create(user=self.user, amount=Decimal("490"), currency="KGS",
                                         order_id="tokpkg-1-1-abc", response={},
                                         request={"token_purchase": {"package_id": package.pk, "tokens": 500}})
        with mock.patch("payments.views._notify_balance_topup"):
            pay(payment)
        self.assertEqual(balance(self.user), 500)
        self.assertFalse(Subscription.objects.exists())


class NotifyTests(ClockMixin, TestCase):
    def setUp(self):
        self.start_clock()
        self.user = User.objects.create_user(email="n@example.com", password="x")
        self.plan = make_plan(name="Плюс")

    def test_site_and_telegram_messages(self):
        from users.models import Notification

        with mock.patch("subscriptions.service.notify_activation"):
            sub = service.activate_for_payment(make_payment(self.user, self.plan))
        with mock.patch("botapi.tasks.notify") as tg:
            service.notify_activation(self.user, sub.pk, "start")
        tg.assert_called_once()
        args = tg.call_args.args
        self.assertEqual((args[0], args[1]), (self.user, "topup"))
        self.assertIn("Плюс", args[2])
        self.assertIn("350", args[2])
        self.assertTrue(Notification.objects.filter(title="Подписка «Плюс» оформлена").exists())

    def test_queued_message_names_start_date(self):
        with mock.patch("subscriptions.service.notify_activation"):
            sub = service.activate_for_payment(make_payment(self.user, self.plan))
        with mock.patch("botapi.tasks.notify") as tg:
            service.notify_activation(self.user, sub.pk, "queued")
        self.assertIn("начнётся", tg.call_args.args[2])

    def test_telegram_failure_does_not_raise(self):
        with mock.patch("subscriptions.service.notify_activation"):
            sub = service.activate_for_payment(make_payment(self.user, self.plan))
        with mock.patch("botapi.tasks.notify", side_effect=RuntimeError("down")):
            service.notify_activation(self.user, sub.pk, "renew")


# ------------------------------------------------------------------ норма недели

class AllowanceTests(_Quiet, ClockMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.start_clock()
        self.quiet()
        self.user = User.objects.create_user(email="a@example.com", password="x")
        self.plan = make_plan()
        credit_tokens(self.user, 1000, "purchase", meta={"order_id": "tokpkg-a"})
        self.clock.tick(minutes=1)
        self.payment = pay(make_payment(self.user, self.plan))
        self.sub = Subscription.objects.get(user=self.user)
        self.clock.tick(minutes=1)

    def _spend(self, amount, reason="chat"):
        charge_tokens(self.user, amount, reason)
        self.clock.tick(minutes=1)

    def _next_week(self):
        self.clock.at(T0 + WEEK + timedelta(minutes=5))
        return service.roll_user(self.user)

    def test_allowance_is_spent_first_and_the_rest_burns(self):
        self.assertEqual(balance(self.user), 1350)
        self._spend(100)
        self.assertEqual(service.allowance_left(self.user), 250)
        out = self._next_week()
        self.assertEqual(out, {"closed": 1, "burned": 250, "opened": 1})
        first = AllowanceWindow.objects.get(subscription=self.sub, index=0)
        self.assertEqual(first.burned, 250)
        self.assertIsNotNone(first.closed_at)
        burn = TokenTransaction.objects.get(user=self.user, reason="subscription_expire")
        self.assertEqual(burn.delta, -250)
        # Купленные кредиты не сгорают; новая неделя — новая норма.
        self.assertEqual(balance(self.user), 1000 + 350)
        self.assertEqual(service.allowance_left(self.user), 350)

    def test_bought_credits_never_burn(self):
        self._spend(400)
        self.assertEqual(service.allowance_left(self.user), 0)
        out = self._next_week()
        self.assertEqual(out["burned"], 0)
        self.assertEqual(balance(self.user), 950 + 350)

    def test_burn_spares_credits_promised_to_running_generations(self):
        with mock.patch("subscriptions.service.reserved_tokens", return_value=1200):
            out = self._next_week()
        # Свободно 1350 − 1200 = 150: сгорает только столько.
        self.assertEqual(out["burned"], 150)
        self.assertEqual(balance(self.user), 1350 - 150 + 350)

    def test_spends_after_week_end_before_closing_still_use_allowance(self):
        self.clock.at(T0 + WEEK + timedelta(hours=1))
        self._spend(100)
        out = service.roll_user(self.user)
        self.assertEqual(out["burned"], 250)

    def test_allowance_is_not_transferable(self):
        self.assertEqual(transferable_tokens(self.user), 1000)
        self._spend(100)
        self.assertEqual(transferable_tokens(self.user), 1000)
        self._spend(300)  # норма кончилась, 50 ушло из купленного
        self.assertEqual(transferable_tokens(self.user), 950)

    def test_transfer_and_refund_do_not_use_allowance(self):
        self._spend(500, reason="transfer_out")
        self.assertEqual(service.allowance_left(self.user), 350)
        clawback_tokens(self.user, 500, "refund", meta={"order_id": "tokpkg-a"})
        self.clock.tick(minutes=1)
        self.assertEqual(balance(self.user), 350)
        self.assertEqual(service.allowance_left(self.user), 350)
        out = self._next_week()
        self.assertEqual(out["burned"], 350)
        self.assertEqual(balance(self.user), 350)

    def test_allowance_left_never_exceeds_balance(self):
        clawback_tokens(self.user, 1200, "admin")
        self.clock.tick(minutes=1)
        self.assertEqual(balance(self.user), 150)
        # Ручное списание — это трата: из нормы ушло 350, остаток 0.
        self.assertEqual(service.allowance_left(self.user), 0)

    def test_allowance_left_never_raises(self):
        with mock.patch("subscriptions.service._fold", side_effect=RuntimeError("db")):
            self.assertEqual(service.allowance_left(self.user), 0)
        self.assertEqual(service.allowance_left(None), 0)

    def test_status_for_shows_week(self):
        self._spend(50)
        status = service.status_for(self.user)
        self.assertTrue(status["active"])
        self.assertEqual(status["plan"]["code"], "plus")
        self.assertEqual(status["week"], {"index": 1, "credits": 350, "left": 300,
                                          "ends_at": (self.sub.starts_at + WEEK).isoformat()})
        self.assertNotIn("next", status)


class CreatorCreditsTogetherTests(_Quiet, ClockMixin, TestCase):
    """Норма тратится раньше Creator Credits: одно списание не уменьшает обе цифры."""

    def setUp(self):
        cache.clear()
        self.start_clock()
        self.quiet()
        self.user = User.objects.create_user(email="cc@example.com", password="x")
        credit_tokens(self.user, 100, "purchase", meta={"order_id": "tokpkg-c"})
        self.clock.tick(minutes=1)
        charge_tokens(self.user, 100, "chat")          # купленное потрачено до всего остального
        self.clock.tick(minutes=1)
        credit_tokens(self.user, 50, "creator_credit",
                      meta={"category": "content", "note": "", "by_id": None, "grant_id": "g1"})
        self.clock.tick(minutes=1)
        self.plan = make_plan(code="mini", weekly=70, month="200", year=None)
        pay(make_payment(self.user, self.plan))
        self.clock.tick(minutes=1)

    def test_spend_goes_to_allowance_before_creator_credits(self):
        from creators.credits import remaining as creator_left

        charge_tokens(self.user, 50, "chat")
        self.clock.tick(minutes=1)
        self.assertEqual(balance(self.user), 70)
        self.assertEqual(service.allowance_left(self.user), 20)
        self.assertEqual(creator_left(self.user), 50)
        # 70 на балансе = 20 нормы + 50 Creator Credits: переводить нечего.
        self.assertEqual(transferable_tokens(self.user), 0)

    def test_big_spend_takes_allowance_then_creator_credits(self):
        from creators.credits import remaining as creator_left

        charge_tokens(self.user, 100, "chat")
        self.clock.tick(minutes=1)
        self.assertEqual(service.allowance_left(self.user), 0)
        self.assertEqual(creator_left(self.user), 20)
        self.assertEqual(transferable_tokens(self.user), 0)

    def test_burn_does_not_touch_creator_credits(self):
        from creators.credits import remaining as creator_left

        charge_tokens(self.user, 50, "chat")
        self.clock.at(T0 + WEEK + timedelta(hours=1))
        out = service.roll_user(self.user)
        self.assertEqual(out["burned"], 20)
        self.assertEqual(creator_left(self.user), 50)
        self.assertEqual(balance(self.user), 50 + 70)
        self.assertEqual(transferable_tokens(self.user), 0)


# ------------------------------------------------------------------ недели и сроки

class RollTests(_Quiet, ClockMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.start_clock()
        self.quiet()
        self.user = User.objects.create_user(email="r@example.com", password="x")
        self.plan = make_plan()

    def test_month_brings_exactly_the_promised_credits(self):
        pay(make_payment(self.user, self.plan))
        sub = Subscription.objects.get()
        for week in range(1, 5):
            self.clock.at(T0 + WEEK * week + timedelta(minutes=1))
            self.assertEqual(service.roll_user(self.user)["opened"], 1)
        last = AllowanceWindow.objects.get(subscription=sub, index=4)
        # Последняя неделя месяца — два дня: норма 350 × 2/7 = 100.
        self.assertEqual((last.credits, last.ends_at), (100, T0 + timedelta(days=30)))
        self.clock.at(T0 + timedelta(days=30, minutes=1))
        out = service.roll_user(self.user)
        self.assertEqual((out["closed"], out["opened"]), (1, 0))
        granted = sum(TokenTransaction.objects.filter(user=self.user, reason="subscription")
                      .values_list("delta", flat=True))
        self.assertEqual(granted, credits_per_days(350, 30))
        self.assertEqual(balance(self.user), 0)
        self.assertIsNone(service.status_for(self.user))
        self.assertIsNone(service.roll_if_due(self.user))

    def test_missed_weeks_are_not_granted_backwards(self):
        pay(make_payment(self.user, self.plan))
        self.clock.at(T0 + timedelta(days=15))
        out = service.roll_user(self.user)
        self.assertEqual((out["closed"], out["opened"]), (1, 1))
        self.assertEqual(list(AllowanceWindow.objects.values_list("index", flat=True)), [0, 2])

    def test_task_rolls_everyone_due(self):
        other = User.objects.create_user(email="r2@example.com", password="x")
        pay(make_payment(self.user, self.plan))
        pay(make_payment(other, self.plan))
        self.clock.at(T0 + WEEK + timedelta(minutes=1))
        self.assertEqual(sorted(service.due_user_ids()), sorted([self.user.pk, other.pk]))
        from .tasks import roll_weeks

        result = roll_weeks()
        self.assertEqual((result["status"], result["users"], result["closed"], result["opened"]),
                         ("ok", 2, 2, 2))
        self.assertEqual(service.due_user_ids(), [])

    def test_task_is_single_flight(self):
        from .tasks import LOCK, roll_weeks

        cache.add(LOCK, "1", timeout=60)
        self.assertEqual(roll_weeks(), {"status": "busy"})

    def test_one_failing_user_does_not_stop_others(self):
        other = User.objects.create_user(email="r3@example.com", password="x")
        pay(make_payment(self.user, self.plan))
        pay(make_payment(other, self.plan))
        self.clock.at(T0 + WEEK + timedelta(minutes=1))
        real = service.roll_user

        def flaky(user, now=None):
            if user.pk == self.user.pk:
                raise RuntimeError("boom")
            return real(user, now)

        with mock.patch("subscriptions.service.roll_user", side_effect=flaky):
            stats = service.roll_due()
        self.assertEqual((stats["users"], stats["failed"]), (1, 1))

    def test_deactivated_account_gets_no_new_weeks(self):
        pay(make_payment(self.user, self.plan))
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.clock.at(T0 + WEEK + timedelta(minutes=1))
        stats = service.roll_due()
        self.assertEqual((stats["closed"], stats["opened"]), (1, 0))

    def test_year_has_52_full_weeks_and_a_day(self):
        pay(make_payment(self.user, self.plan, "year"))
        sub = Subscription.objects.get()
        self.assertEqual(sub.ends_at, T0 + timedelta(days=365))
        self.clock.at(T0 + WEEK * 52 + timedelta(minutes=1))
        service.roll_user(self.user)
        last = AllowanceWindow.objects.get(subscription=sub, index=52)
        self.assertEqual(last.credits, 50)


class RenewalTests(_Quiet, ClockMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.start_clock()
        self.quiet()
        self.user = User.objects.create_user(email="ren@example.com", password="x")
        self.plan = make_plan()
        self.first = pay(make_payment(self.user, self.plan))
        self.sub = Subscription.objects.get()

    def test_renewal_extends_and_completes_the_short_last_week(self):
        self.clock.at(T0 + timedelta(days=28, minutes=1))
        service.roll_user(self.user)
        short = AllowanceWindow.objects.get(subscription=self.sub, index=4)
        self.assertEqual(short.credits, 100)
        before = balance(self.user)
        self.clock.tick(minutes=1)
        pay(make_payment(self.user, self.plan))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.ends_at, T0 + timedelta(days=60))
        self.assertEqual(SubscriptionCharge.objects.filter(subscription=self.sub).count(), 2)
        self.assertEqual(SubscriptionCharge.objects.latest("id").kind, "renew")
        short.refresh_from_db()
        self.assertEqual((short.credits, short.ends_at), (350, T0 + timedelta(days=35)))
        self.assertEqual(balance(self.user) - before, 250)
        top_up = TokenTransaction.objects.filter(reason="subscription").latest("id")
        self.assertTrue(top_up.meta["top_up"])
        self.notify.assert_called_with(mock.ANY, self.sub.pk, "renew")

    def test_early_renewal_changes_only_the_end(self):
        self.clock.at(T0 + timedelta(days=3))
        pay(make_payment(self.user, self.plan))
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.ends_at, T0 + timedelta(days=60))
        self.assertEqual(AllowanceWindow.objects.get().credits, 350)
        self.assertEqual(balance(self.user), 350)

    def test_other_plan_waits_for_the_current_one(self):
        pro = make_plan(code="pro", weekly=700, month="1990", year="19990")
        self.clock.at(T0 + timedelta(days=1))
        pay(make_payment(self.user, pro))
        queued = Subscription.objects.get(plan=pro)
        self.assertEqual((queued.starts_at, queued.ends_at),
                         (T0 + timedelta(days=30), T0 + timedelta(days=60)))
        self.assertEqual(SubscriptionCharge.objects.get(subscription=queued).kind, "queued")
        self.assertEqual(balance(self.user), 350)
        status = service.status_for(self.user)
        self.assertEqual((status["plan"]["code"], status["next"]["plan"]["code"]), ("plus", "pro"))
        self.clock.at(T0 + timedelta(days=30, minutes=1))
        service.roll_user(self.user)
        status = service.status_for(self.user)
        self.assertEqual((status["plan"]["code"], status["weekly_credits"]), ("pro", 700))
        self.assertEqual(status["week"]["credits"], 700)

    def test_changed_weekly_norm_starts_after_current_term(self):
        self.plan.weekly_credits = 400
        self.plan.save()
        self.clock.at(T0 + timedelta(days=2))
        pay(make_payment(self.user, self.plan))
        self.assertEqual(Subscription.objects.count(), 2)
        nxt = Subscription.objects.exclude(pk=self.sub.pk).get()
        self.assertEqual((nxt.weekly_credits, nxt.starts_at), (400, self.sub.ends_at))

    def test_new_subscription_after_the_old_one_ended(self):
        self.clock.at(T0 + timedelta(days=31))
        pay(make_payment(self.user, self.plan))
        self.assertEqual(Subscription.objects.count(), 2)
        fresh = Subscription.objects.latest("id")
        self.assertEqual(fresh.starts_at, T0 + timedelta(days=31))
        # Неделя прежней подписки закрылась до начала новой.
        self.assertFalse(AllowanceWindow.objects.filter(subscription=self.sub, closed_at__isnull=True).exists())


# ------------------------------------------------------------------ возврат

class RefundTests(_Quiet, ClockMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.start_clock()
        self.quiet()
        self.user = User.objects.create_user(email="ref@example.com", password="x")
        self.plan = make_plan()
        self.payment = pay(make_payment(self.user, self.plan))
        self.sub = Subscription.objects.get()
        self.clock.tick(hours=1)

    def test_refund_of_the_only_payment_cancels_and_burns_the_week(self):
        charge_tokens(self.user, 100, "chat")
        self.clock.tick(minutes=1)
        payment = refund(self.payment)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, "refunded")
        self.assertIsNotNone(self.sub.cancelled_at)
        window = AllowanceWindow.objects.get()
        self.assertEqual((window.burned, window.closed_at is not None), (250, True))
        self.assertEqual(balance(self.user), 0)
        self.assertIsNotNone(SubscriptionCharge.objects.get().refunded_at)
        self.assertTrue(payment.response["token_purchase_clawed_back"])
        self.assertEqual(payment.response["subscription_refund"], {"revoked": True, "burned": 250})
        self.assertTrue(payment.response["paid_tier_revoked"])
        self.user.refresh_from_db()
        self.assertFalse(self.user.is_paid)
        # Больше ни недель, ни нормы.
        self.clock.at(T0 + WEEK + timedelta(minutes=1))
        self.assertEqual(service.roll_user(self.user)["opened"], 0)
        self.assertIsNone(service.status_for(self.user))
        # Повторный возврат ничего не меняет.
        refund(payment)
        self.assertEqual(service.revoke_for_payment(payment), {"found": True, "already": True})
        self.assertEqual(TokenTransaction.objects.filter(reason="subscription_expire").count(), 1)

    def test_refund_of_renewal_shortens_the_term(self):
        self.clock.at(T0 + timedelta(days=2))
        second = pay(make_payment(self.user, self.plan))
        self.clock.tick(minutes=1)
        payment = refund(second)
        self.sub.refresh_from_db()
        self.assertEqual((self.sub.status, self.sub.ends_at), ("active", T0 + timedelta(days=30)))
        self.assertTrue(payment.response["subscription_refund"]["shortened"])
        self.assertEqual(balance(self.user), 350)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_paid)

    def test_refund_of_renewal_after_the_first_term_cancels(self):
        self.clock.at(T0 + timedelta(days=2))
        second = pay(make_payment(self.user, self.plan))
        self.clock.at(T0 + timedelta(days=40))
        service.roll_user(self.user)
        refund(second)
        self.sub.refresh_from_db()
        self.assertEqual(self.sub.status, "refunded")
        self.assertEqual(balance(self.user), 0)

    def test_other_payments_keep_paid_tier(self):
        Payment.objects.create(user=self.user, amount=Decimal("490"), currency="KGS",
                               order_id="tokpkg-x", success=True)
        refund(self.payment)
        self.user.refresh_from_db()
        self.assertTrue(self.user.is_paid)

    def test_refund_before_activation_is_noted(self):
        pending = make_payment(self.user, make_plan(code="pro", weekly=700, month="1990"))
        payment = refund(pending)
        self.assertTrue(payment.response["token_purchase_clawed_back"])
        self.assertEqual(payment.response["subscription_refund"], {})


# ------------------------------------------------------------------ сверка и постбэк

@override_settings(**FP_SETTINGS)
class ReconcileTests(_Quiet, TestCase):
    def setUp(self):
        cache.clear()
        self.quiet()
        self.user = User.objects.create_user(email="rc@example.com", password="x")
        self.plan = make_plan()
        self.payment = make_payment(self.user, self.plan)

    def _status(self, **over):
        st = {"pg_status": "ok", "pg_transaction_status": "ok", "pg_amount": "990", "pg_currency": "KGS"}
        st.update(over)
        return st

    def test_status_check_activates_subscription_once(self):
        from payments.tasks import reconcile_pending_token_payments

        with mock.patch("payments.tasks.fetch_payment_status", return_value=self._status()):
            result = reconcile_pending_token_payments()
            self.assertEqual(result["credited"], 1)
            again = reconcile_pending_token_payments()
        self.assertEqual(again["checked"], 0)
        self.payment.refresh_from_db()
        self.assertTrue(self.payment.success)
        self.assertTrue(self.payment.response["subscription_applied"])
        self.assertEqual(self.payment.response["callbacks"][-1]["type"], "status_reconcile")
        self.assertEqual(Subscription.objects.count(), 1)
        self.assertEqual(balance(self.user), 350)
        # Пакет по номеру заказа не начислен.
        self.assertFalse(TokenTransaction.objects.filter(reason="purchase").exists())

    def test_verify_says_already_after_postback(self):
        from payments.tasks import _verify_and_credit

        pay(self.payment)
        self.payment.refresh_from_db()
        with mock.patch("payments.tasks.fetch_payment_status", return_value=self._status()):
            self.assertEqual(_verify_and_credit(self.payment), "already")
        self.assertEqual(Subscription.objects.count(), 1)

    def test_amount_mismatch_is_not_activated(self):
        from payments.tasks import _verify_and_credit

        with mock.patch("payments.tasks.fetch_payment_status", return_value=self._status(pg_amount="1")):
            self.assertEqual(_verify_and_credit(self.payment), "amount_mismatch")
        self.assertFalse(Subscription.objects.exists())

    def test_failure_is_recorded_and_retried(self):
        from payments.tasks import _verify_and_credit

        with mock.patch("payments.tasks.fetch_payment_status", return_value=self._status()), \
                mock.patch("subscriptions.service.activate_for_payment", side_effect=RuntimeError("db")):
            self.assertEqual(_verify_and_credit(self.payment), "failed")
        self.payment.refresh_from_db()
        self.assertFalse(self.payment.success)
        self.assertTrue(self.payment.error.startswith("token_purchase_apply_failed"))
        with mock.patch("payments.tasks.fetch_payment_status", return_value=self._status()):
            self.assertEqual(_verify_and_credit(self.payment), "credited")
        self.assertEqual(Subscription.objects.count(), 1)


def _sig(script, params, secret=SECRET):
    import hashlib

    pieces = [script] + [str(params[k]) for k in sorted(params)] + [secret]
    return hashlib.md5(";".join(pieces).encode("utf-8")).hexdigest()


@override_settings(SUBSCRIPTIONS_MODE="on", KGS_METHODS_MODE="on", **FP_SETTINGS)
class CheckoutFlowTests(_Quiet, TestCase):
    """Оформление на сайте → постбэк FreedomPay → подписка; возврат → снята."""

    def setUp(self):
        cache.clear()
        self.quiet()
        self.user = User.objects.create_user(email="flow@example.com", password="x")
        self.plan = make_plan()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _checkout(self, **data):
        body = {"plan_id": self.plan.pk, "period": "month"}
        body.update(data)
        with mock.patch("subscriptions.checkout.requests.post", side_effect=_fp_ok) as post:
            r = self.client.post(CHECKOUT, body, format="json")
        return r, post

    def _postback(self, order_id, **over):
        params = {"pg_order_id": order_id, "pg_payment_id": "77", "pg_amount": "990",
                  "pg_currency": "KGS", "pg_result": "1", "pg_salt": "s1"}
        params.update(over)
        params["pg_sig"] = _sig("postback", params)
        return APIClient().post(POSTBACK, urlencode(params), content_type="application/x-www-form-urlencoded")

    def test_checkout_creates_signed_payment_with_snapshot(self):
        r, post = self._checkout(return_to="/studio")
        self.assertEqual(r.status_code, 200, r.content)
        order_id = r.data["order_id"]
        self.assertTrue(order_id.startswith(f"sub-{self.user.pk}-{self.plan.pk}m-"))
        self.assertLessEqual(len(order_id), 32)
        self.assertEqual(r.data["redirect_url"], f"https://pay.example/{order_id}")
        payment = Payment.objects.get(order_id=order_id)
        self.assertEqual((payment.amount, payment.currency, payment.success), (Decimal("990"), "KGS", False))
        product = payment.request["product"]
        self.assertEqual(product, {"kind": "subscription", "plan_id": self.plan.pk, "plan_code": "plus",
                                   "plan_name": "Plus", "period": "month", "days": 30,
                                   "weekly_credits": 350, "price": "990.00"})
        self.assertEqual(payment.request["return_to"], "/studio")
        sent = post.call_args.kwargs["data"]
        unsigned = {k: v for k, v in sent.items() if k != "pg_sig"}
        self.assertEqual(sent["pg_sig"], make_api_signature("init_payment", unsigned, SECRET))
        self.assertEqual((sent["pg_amount"], sent["pg_currency"], sent["pg_lifetime"]), ("990.00", "KGS", "2700"))
        self.assertTrue(sent["pg_result_url"].endswith(POSTBACK))
        self.assertIn("Plus", sent["pg_description"])

    def test_unsafe_return_path_falls_back_to_pricing(self):
        r, _ = self._checkout(return_to="https://evil.example/x")
        payment = Payment.objects.get(order_id=r.data["order_id"])
        self.assertEqual(payment.request["return_to"], "/pricing")

    def test_open_link_is_reused(self):
        first, _ = self._checkout()
        second, post = self._checkout()
        self.assertEqual(second.data["order_id"], first.data["order_id"])
        self.assertTrue(second.data["resumed"])
        post.assert_not_called()
        third, _ = self._checkout(period="year")
        self.assertNotEqual(third.data["order_id"], first.data["order_id"])

    def test_postback_activates_and_refund_cancels(self):
        r, _ = self._checkout()
        order_id = r.data["order_id"]
        resp = self._postback(order_id)
        self.assertEqual(resp.status_code, 200)
        payment = Payment.objects.get(order_id=order_id)
        self.assertTrue(payment.success)
        self.assertEqual(Subscription.objects.get().status, "active")
        self.assertEqual(balance(self.user), 350)
        # Повтор уведомления — не второе оформление.
        self._postback(order_id)
        self.assertEqual(SubscriptionCharge.objects.count(), 1)
        self.assertEqual(balance(self.user), 350)
        # Возврат денег.
        self._postback(order_id, pg_status="refunded")
        self.assertEqual(Subscription.objects.get().status, "refunded")
        self.assertEqual(balance(self.user), 0)

    def test_wrong_amount_is_not_activated(self):
        r, _ = self._checkout()
        self._postback(r.data["order_id"], pg_amount="9")
        self.assertFalse(Subscription.objects.exists())
        self.assertEqual(Payment.objects.get(order_id=r.data["order_id"]).error, "amount_mismatch")


# ------------------------------------------------------------------ оформление: отказы

@override_settings(SUBSCRIPTIONS_MODE="on", **FP_SETTINGS)
class CheckoutRulesTests(_Quiet, TestCase):
    def setUp(self):
        cache.clear()
        self.quiet()
        self.user = User.objects.create_user(email="rules@example.com", password="x")
        self.plan = make_plan()
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def _post(self, side_effect=_fp_ok, **data):
        body = {"plan_id": self.plan.pk, "period": "month"}
        body.update(data)
        with mock.patch("subscriptions.checkout.requests.post", side_effect=side_effect) as post:
            return self.client.post(CHECKOUT, body, format="json"), post

    def test_needs_login(self):
        r = APIClient().post(CHECKOUT, {"plan_id": self.plan.pk, "period": "month"}, format="json")
        self.assertEqual(r.status_code, 401)

    def test_closed_modes(self):
        with override_settings(SUBSCRIPTIONS_MODE="off"):
            r, _ = self._post()
        self.assertEqual((r.status_code, r.data["detail"]), (403, "subscriptions_closed"))
        with override_settings(SUBSCRIPTIONS_MODE="staff"):
            r, _ = self._post()
            self.assertEqual(r.status_code, 403)
            User.objects.filter(pk=self.user.pk).update(is_staff=True)
            self.user.refresh_from_db()
            self.client.force_authenticate(self.user)
            r, _ = self._post()
            self.assertEqual(r.status_code, 200, r.content)

    def test_bad_requests(self):
        r, _ = self._post(period="week")
        self.assertEqual((r.status_code, r.data["detail"]), (400, "period_invalid"))
        r, _ = self._post(plan_id="abc")
        self.assertEqual((r.status_code, r.data["detail"]), (404, "plan_unavailable"))
        off = make_plan(code="off", is_active=False)
        r, _ = self._post(plan_id=off.pk)
        self.assertEqual(r.status_code, 404)
        monthly = make_plan(code="monthly", year=None)
        r, _ = self._post(plan_id=monthly.pk, period="year")
        self.assertEqual((r.status_code, r.data["detail"]), (404, "plan_unavailable"))
        self.assertFalse(Payment.objects.exists())

    def test_plan_change_waits_for_the_end(self):
        pay(make_payment(self.user, self.plan))
        pro = make_plan(code="pro", weekly=700, month="1990", year="19990")
        r, _ = self._post(plan_id=pro.pk)
        self.assertEqual((r.status_code, r.data["detail"], r.data["plan"]), (409, "change_after_end", "Plus"))
        self.assertIn("ends_at", r.data)
        r, _ = self._post(period="year")
        self.assertEqual(r.status_code, 409)
        # Продление той же подписки — можно.
        r, _ = self._post()
        self.assertEqual(r.status_code, 200, r.content)

    def test_freedompay_errors(self):
        r, _ = self._post(side_effect=requests.ConnectionError("down"))
        self.assertEqual((r.status_code, r.data["detail"]), (502, "freedompay_request_failed"))
        self.assertEqual(Payment.objects.get().error, "down")

        def no_url(*args, **kwargs):
            resp = mock.MagicMock(status_code=200)
            resp.json.return_value = {"pg_status": "error", "pg_error_description": "bad"}
            return resp

        r, _ = self._post(side_effect=no_url, period="year")
        self.assertEqual(r.status_code, 502)
        self.assertEqual(Payment.objects.latest("id").error, "freedompay_redirect_url_missing")

    def test_phone_from_profile_is_dropped_when_refused(self):
        User.objects.filter(pk=self.user.pk).update(tel="0555123456")
        self.user.refresh_from_db()
        self.client.force_authenticate(self.user)
        calls = []

        def picky(*args, **kwargs):
            data = dict(kwargs["data"])
            calls.append(data)
            if "pg_user_phone" in data:
                resp = mock.MagicMock(status_code=200)
                resp.json.return_value = {"pg_status": "error"}
                return resp
            return _fp_ok(*args, **kwargs)

        r, _ = self._post(side_effect=picky)
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(calls[0]["pg_user_phone"], "996555123456")
        self.assertNotIn("pg_user_phone", calls[1])
        unsigned = {k: v for k, v in calls[1].items() if k != "pg_sig"}
        self.assertEqual(calls[1]["pg_sig"], make_api_signature("init_payment", unsigned, SECRET))


# ------------------------------------------------------------------ витрина

UNITS = [{"kind": "video", "model": "Seedance 2.0", "resolution": "720p", "seconds": 5, "credits": 120},
         {"kind": "text", "model": "GPT-5.4 mini", "resolution": "", "seconds": 0, "credits": 1},
         {"kind": "video", "model": "Дорогое", "resolution": "1080p", "seconds": 10, "credits": 5000}]
# «До X» (Fara 09.12): кредитов за единицу у эталонных моделей — самый дешёвый ролик, картинка, запрос.
REACH_UNITS = {"video": (Decimal("17"), "Seedance 2.0 Mini"), "image": (Decimal("22"), "FLUX.2"),
               "text": (Decimal("1"), "GPT-5.4 mini")}


class PublicViewTests(_Quiet, ClockMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.start_clock()
        self.quiet()
        self.plan = make_plan(featured=True, description="Для старта")
        make_plan(code="hidden", is_active=False)
        make_plan(code="noprice", month=None, year=None)
        self.user = User.objects.create_user(email="pub@example.com", password="x")
        for target, value in (("subscriptions.showcase.unit_prices", UNITS),
                              ("subscriptions.showcase.reach_units", REACH_UNITS),
                              ("subscriptions.views._credit_kgs", Decimal("0.8"))):
            patcher = mock.patch(target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _get(self, user=None):
        client = APIClient()
        if user is not None:
            client.force_authenticate(user)
        r = client.get(LIST)
        self.assertEqual(r.status_code, 200)
        return r.data

    @override_settings(SUBSCRIPTIONS_MODE="off")
    def test_off_shows_nothing(self):
        data = self._get()
        self.assertEqual((data["visible"], data["can_buy"], data["plans"], data["current"]),
                         (False, False, [], None))

    @override_settings(SUBSCRIPTIONS_MODE="on")
    def test_on_shows_plans_with_real_generations(self):
        data = self._get()
        self.assertTrue(data["visible"])
        self.assertFalse(data["can_buy"])
        self.assertEqual([p["code"] for p in data["plans"]], ["plus"])
        plan = data["plans"][0]
        self.assertEqual((plan["weekly_credits"], plan["monthly_credits"], plan["featured"]), (350, 1500, True))
        # Рубли — по курсу витрины (по умолчанию 0.95), до копеек, как спишет ЮKassa.
        self.assertEqual(plan["periods"]["month"], {"price": "990.00", "credits": 1500,
                                                    "price_per_month": "990", "vs_packages_pct": 18,
                                                    "price_rub": "940.50", "price_per_month_rub": "941"})
        self.assertEqual(plan["periods"]["year"], {"price": "9990.00", "credits": 18250,
                                                   "price_per_month": "821", "vs_packages_pct": 32,
                                                   "price_rub": "9490.50", "price_per_month_rub": "780"})
        examples = {e["model"]: e for e in plan["examples"]}
        self.assertEqual((examples["Seedance 2.0"]["per_week"], examples["Seedance 2.0"]["per_month"]), (2, 12))
        self.assertEqual(examples["GPT-5.4 mini"]["per_week"], 350)
        self.assertNotIn("Дорогое", examples)
        # Карточка: «До X видео / изображений / текстовых запросов» от недельного лимита 350.
        self.assertEqual(plan["reach"], {
            "video": {"count": 20, "unit_model_name": "Seedance 2.0 Mini"},   # 350 // 17
            "image": {"count": 15, "unit_model_name": "FLUX.2"},              # 350 // 22
            "text": {"count": 350, "unit_model_name": "GPT-5.4 mini"},
        })
        self.assertTrue(self._get(self.user)["can_buy"])

    @override_settings(SUBSCRIPTIONS_MODE="staff")
    def test_staff_preview(self):
        self.assertFalse(self._get()["visible"])
        self.assertFalse(self._get(self.user)["visible"])
        staff = User.objects.create_user(email="staff@example.com", password="x", is_staff=True)
        data = self._get(staff)
        self.assertEqual((data["visible"], data["can_buy"], data["staff_preview"]), (True, True, True))

    @override_settings(SUBSCRIPTIONS_MODE="off")
    def test_own_subscription_is_shown_even_when_sales_are_closed(self):
        pay(make_payment(self.user, self.plan))
        self.clock.tick(hours=1)
        charge_tokens(self.user, 30, "chat")
        current = self._get(self.user)["current"]
        self.assertTrue(current["active"])
        self.assertEqual(current["week"]["left"], 320)
        self.assertEqual(current["plan"]["code"], "plus")

    @override_settings(SUBSCRIPTIONS_MODE="on")
    def test_visit_rolls_a_late_week(self):
        pay(make_payment(self.user, self.plan))
        self.clock.at(T0 + WEEK + timedelta(minutes=1))
        current = self._get(self.user)["current"]
        self.assertEqual((current["week"]["index"], current["week"]["left"]), (2, 350))
        self.assertEqual(balance(self.user), 350)

    def test_broken_token_is_a_guest(self):
        r = APIClient().get(LIST, HTTP_AUTHORIZATION="Bearer broken")
        self.assertEqual(r.status_code, 200)
        self.assertIsNone(r.data["current"])


class ShowcaseTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_unit_prices_skip_missing_and_failing_models_and_are_cached(self):
        fake = mock.MagicMock()
        fake.name = "Model"

        def model(openrouter_id):
            if "grok" in openrouter_id:
                return None
            if "flux" in openrouter_id:
                raise RuntimeError("catalog down")
            return fake

        with mock.patch("subscriptions.showcase._model", side_effect=model), \
                mock.patch("subscriptions.showcase._video_unit", return_value=120), \
                mock.patch("plans.credit_value.credits_per_unit", return_value=Decimal("0.4")):
            units = showcase.unit_prices()
        kinds = [(u["kind"], u["credits"]) for u in units]
        self.assertEqual(kinds, [("video", 120), ("video", 120), ("image", 1), ("text", 1)])
        with mock.patch("subscriptions.showcase._model") as again:
            self.assertEqual(showcase.unit_prices(), units)
        again.assert_not_called()
        showcase.invalidate()
        self.assertIsNone(cache.get(showcase.CACHE_KEY))

    def test_examples_for(self):
        rows = showcase.examples_for(350, 1500, UNITS)
        self.assertEqual([(r["model"], r["per_week"], r["per_month"]) for r in rows],
                         [("Seedance 2.0", 2, 12), ("GPT-5.4 mini", 350, 1500)])

    def test_reach_is_the_package_calculator_on_the_weekly_limit_and_is_cached(self):
        # Основа общая с пакетами кредитов: plans.credit_value.unit_costs (Fara 09.12).
        with mock.patch("plans.credit_value.unit_costs", return_value=REACH_UNITS) as costs:
            units = showcase.reach_units()
            self.assertEqual(showcase.reach_units(), units)  # второй раз — из кэша
        costs.assert_called_once_with(("video", "image", "text"))
        self.assertEqual(units, REACH_UNITS)
        self.assertEqual(showcase.reach_for(1400, units), {
            "video": {"count": 82, "unit_model_name": "Seedance 2.0 Mini"},
            "image": {"count": 63, "unit_model_name": "FLUX.2"},
            "text": {"count": 1400, "unit_model_name": "GPT-5.4 mini"},
        })
        # Меньше одной единицы — строки нет, а не «До 0 видео».
        self.assertEqual(showcase.reach_for(20, units), {
            "video": {"count": 1, "unit_model_name": "Seedance 2.0 Mini"},
            "text": {"count": 20, "unit_model_name": "GPT-5.4 mini"},
        })
        showcase.invalidate()
        self.assertIsNone(cache.get(showcase.REACH_CACHE_KEY))

    def test_reach_survives_a_broken_calculator(self):
        with mock.patch("plans.credit_value.unit_costs", side_effect=RuntimeError("catalog down")):
            self.assertEqual(showcase.reach_units(), {})
        self.assertIsNone(cache.get(showcase.REACH_CACHE_KEY))  # не закэшировали провал
        self.assertEqual(showcase.reach_for(350, {}), {})


# ------------------------------------------------------------------ режимы

class AccessTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="acc@example.com", password="x")
        self.staff = User.objects.create_user(email="accs@example.com", password="x", is_staff=True)

    def test_modes(self):
        from django.contrib.auth.models import AnonymousUser

        self.assertFalse(access.can_buy(self.user, "off"))
        self.assertFalse(access.can_buy(self.user, "staff"))
        self.assertTrue(access.can_buy(self.staff, "staff"))
        self.assertTrue(access.can_buy(self.user, "on"))
        self.assertFalse(access.can_buy(AnonymousUser(), "on"))
        self.assertTrue(access.visible_to(None, "on"))
        self.assertFalse(access.visible_to(None, "staff"))

    @override_settings(SUBSCRIPTIONS_MODE="staff")
    def test_runtime_overrides_settings(self):
        from adminapi.runtime import set_runtime

        self.assertEqual(access.mode(), "staff")
        set_runtime(access.RUNTIME_MODE_KEY, "on")
        self.assertEqual(access.mode(), "on")
        set_runtime(access.RUNTIME_MODE_KEY, "nonsense")
        self.assertEqual(access.mode(), "staff")

    @override_settings(SUBSCRIPTIONS_MODE="weird")
    def test_bad_setting_means_off(self):
        self.assertEqual(access.settings_mode(), "off")


# ------------------------------------------------------------------ экономика

class EconomicsTests(TestCase):
    def setUp(self):
        cache.clear()
        TokenPackage.objects.create(name="Старт", tokens=500, price=Decimal("500"), sort_order=1)
        TokenPackage.objects.create(name="Макс", tokens=2500, price=Decimal("2000"), sort_order=2)
        self.plan = make_plan()

    def _econ(self, **cfg):
        from ai import pricing

        cfg.setdefault("mode", "markup")
        cfg.setdefault("markup_pct", Decimal("70"))
        cfg.setdefault("floor_pct", Decimal("0"))
        cfg.setdefault("kgs_per_usd", Decimal("87.5"))
        with pricing.override_config(**cfg):
            return economics.plan_economics([self.plan])

    def test_margin_at_full_use(self):
        econ = self._econ()
        self.assertTrue(econ["available"])
        self.assertEqual(econ["assumptions"], {"markup_pct": "70", "credit_kgs": "0.8000",
                                               "kgs_per_usd": "87.50", "openrouter_fee_pct": "5.5",
                                               "fee_pct": "5.0", "cost_per_credit_kgs": "0.4965"})
        month = econ["plans"][str(self.plan.pk)]["month"]
        self.assertEqual({k: month[k] for k in ("price", "credits", "price_per_credit", "vs_packages_pct",
                                                "net_revenue", "cost_at_full_use", "profit_at_full_use",
                                                "margin_at_full_use_pct", "safe_markup_pct")},
                         {"price": "990.00", "credits": 1500, "price_per_credit": "0.6600",
                          "vs_packages_pct": "17.5", "net_revenue": "940.50", "cost_at_full_use": "744.71",
                          "profit_at_full_use": "195.79", "margin_at_full_use_pct": "19.8",
                          "safe_markup_pct": 35})
        year = econ["plans"][str(self.plan.pk)]["year"]
        self.assertEqual((year["credits"], year["price_per_month"], year["margin_at_full_use_pct"]),
                         (18250, "821.10", "4.3"))

    def test_thin_model_shows_its_own_margin(self):
        from ai.models import GPTModels

        GPTModels.objects.create(name="Nano", openrouter_id="t/nano", is_active=True, category="chat",
                                 max_tokens=100, markup_coefficient=1, markup_pct=Decimal("10"))
        month = self._econ()["plans"][str(self.plan.pk)]["month"]
        self.assertEqual(month["thin_models"], [{"id": mock.ANY, "name": "Nano", "markup_pct": "10",
                                                 "margin_pct": "-21.3"}])

    def test_fee_assumption_is_editable(self):
        from adminapi.runtime import set_runtime

        set_runtime(economics.FEE_KEY, "0")
        month = self._econ()["plans"][str(self.plan.pk)]["month"]
        self.assertEqual(month["net_revenue"], "990.00")
        set_runtime(economics.FEE_KEY, "99")   # вне 0…50 — допущение по умолчанию
        self.assertEqual(economics.fee_pct(), Decimal("5"))

    def test_unavailable_without_packages(self):
        TokenPackage.objects.all().delete()
        self.assertEqual(self._econ(), {"available": False})


# ------------------------------------------------------------------ админка

class ManageTests(_Quiet, ClockMixin, TestCase):
    def setUp(self):
        cache.clear()
        self.start_clock()
        self.quiet()
        self.plan = make_plan()
        self.staff = User.objects.create_user(email="st@example.com", password="x", is_staff=True)
        self.boss = User.objects.create_user(email="boss@example.com", password="x", is_staff=True,
                                             is_superuser=True)
        self.user = User.objects.create_user(email="u@example.com", password="x")
        patcher = mock.patch("subscriptions.showcase.unit_prices", return_value=UNITS)
        patcher.start()
        self.addCleanup(patcher.stop)

    def _client(self, user):
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_only_staff_can_look(self):
        self.assertEqual(APIClient().get(MANAGE).status_code, 401)
        self.assertEqual(self._client(self.user).get(MANAGE).status_code, 403)
        pay(make_payment(self.user, self.plan))
        r = self._client(self.staff).get(MANAGE)
        self.assertEqual(r.status_code, 200)
        self.assertEqual((r.data["mode"], r.data["stats"]["live"], r.data["stats"]["charges_30d"]), ("off", 1, 1))
        self.assertEqual(r.data["stats"]["revenue_30d"], "990.00")
        self.assertEqual(r.data["plans"][0]["subscribers"], 1)
        self.assertEqual(r.data["recent"][0]["email"], "u@example.com")
        self.assertIn("economics", r.data)
        # Кнопки правки — только главному администратору.
        self.assertIs(r.data["can_edit"], False)
        self.assertIs(self._client(self.boss).get(MANAGE).data["can_edit"], True)

    def test_staff_test_payments_are_not_revenue(self):
        pay(make_payment(self.user, self.plan))                     # настоящая оплата, 990 сом
        trial = make_payment(self.staff, self.plan)
        trial.is_test = True                                         # проверка в тестовой среде GoPay
        trial.save(update_fields=["is_test"])
        pay(trial)
        self.assertEqual(SubscriptionCharge.objects.count(), 2)
        stats = self._client(self.staff).get(MANAGE).data["stats"]
        self.assertEqual((stats["charges_30d"], stats["revenue_30d"]), (1, "990.00"))

    def test_only_superuser_changes_settings(self):
        from audit.models import AdminActionLog

        self.assertEqual(self._client(self.staff).patch(MANAGE + "settings/", {"mode": "on"},
                                                        format="json").status_code, 403)
        boss = self._client(self.boss)
        r = boss.patch(MANAGE + "settings/", {"mode": "on", "fee_pct": "7,5"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.data["mode"], r.data["fee_pct"]), ("on", "7.5"))
        self.assertEqual(access.mode(), "on")
        self.assertTrue(AdminActionLog.objects.filter(actor=self.boss, action="settings.edit").exists())
        for bad in ({"mode": "maybe"}, {"fee_pct": "60"}, {"fee_pct": "x"}, {}):
            with self.subTest(bad=bad):
                self.assertEqual(boss.patch(MANAGE + "settings/", bad, format="json").status_code, 400)

    def test_create_plan(self):
        boss = self._client(self.boss)
        self.assertEqual(self._client(self.staff).post(MANAGE + "plans/", {}, format="json").status_code, 403)
        r = boss.post(MANAGE + "plans/", {"name": "Мега"}, format="json")
        self.assertEqual(r.status_code, 400)
        r = boss.post(MANAGE + "plans/", {"name": "Мега", "code": "Мега!", "weekly_credits": 5}, format="json")
        self.assertIn("code", r.data["errors"])
        r = boss.post(MANAGE + "plans/", {"name": "Мега", "code": "plus", "weekly_credits": 5}, format="json")
        self.assertIn("code", r.data["errors"])
        r = boss.post(MANAGE + "plans/", {"name": "Мега", "code": "mega", "weekly_credits": 5,
                                          "is_active": True}, format="json")
        self.assertIn("price_month", r.data["errors"])
        r = boss.post(MANAGE + "plans/", {"name": "Мега", "code": "mega", "weekly_credits": "2800",
                                          "price_month": "7 490", "is_active": True}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        plan = SubscriptionPlan.objects.get(code="mega")
        self.assertEqual((plan.weekly_credits, plan.price_month, plan.price_year, plan.is_active),
                         (2800, Decimal("7490.00"), None, True))

    def test_edit_plan(self):
        boss = self._client(self.boss)
        url = f"{MANAGE}plans/{self.plan.pk}/"
        r = boss.patch(url, {"price_month": "1 490,50", "featured": True}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.data["price_month"], r.data["featured"]), ("1490.50", True))
        for bad in ({"weekly_credits": 0}, {"name": ""}, {"price_year": "-5"},
                    {"price_month": "", "price_year": ""}, {"sort_order": "x"}):
            with self.subTest(bad=bad):
                self.assertEqual(boss.patch(url, bad, format="json").status_code, 400)
        self.assertEqual(boss.patch(f"{MANAGE}plans/999999/", {"name": "x"}, format="json").status_code, 404)
        self.plan.refresh_from_db()
        self.assertEqual(self.plan.price_month, Decimal("1490.50"))


# ------------------------------------------------------------------ тарифы по умолчанию

class SeedTests(TestCase):
    def test_seed_is_idempotent_and_dark(self):
        module = importlib.import_module("subscriptions.migrations.0002_seed_plans")
        module.seed(global_apps, None)
        module.seed(global_apps, None)
        plans = list(SubscriptionPlan.objects.order_by("sort_order").values_list(
            "code", "weekly_credits", "price_month", "price_year", "is_active", "featured"))
        self.assertEqual(plans, [
            ("start", 168, Decimal("490.00"), Decimal("4990.00"), False, False),
            ("plus", 350, Decimal("990.00"), Decimal("9990.00"), False, True),
            ("pro", 700, Decimal("1990.00"), Decimal("19990.00"), False, False),
            ("ultra", 1400, Decimal("3990.00"), Decimal("39990.00"), False, False),
        ])
