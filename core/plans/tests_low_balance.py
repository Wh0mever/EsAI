# -*- coding: utf-8 -*-
"""Напоминания о кредитах (ТЗ 09.11 и 04.12.2026): пороги 20 %/10 % от баланса в начале цикла,
один раз за цикл, держится до закрытия; предложение первой покупки не чаще раза в 24 часа;
события аналитики и отчёт с покупками."""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken, RefreshToken

from payments.models import Payment

from .low_balance import level_for, mark_shown, pending_notice, record
from .models import CreditNoticeEvent, TokenTransaction

TEST_CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                           "LOCATION": "low-balance-tests"}}


def _set_balance(user, value):
    user.token_balance = value
    user.save(update_fields=["token_balance"])


def _buy(user, credits, order_id=""):
    _set_balance(user, user.token_balance + credits)
    if user.first_paid_at is None:
        user.first_paid_at = timezone.now()
        user.save(update_fields=["first_paid_at"])
    return TokenTransaction.objects.create(user=user, delta=credits, reason="purchase",
                                           balance_after=user.token_balance,
                                           meta={"order_id": order_id} if order_id else None)


@override_settings(CACHES=TEST_CACHES)
class BuyerWarningTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email="low@example.com", password="x")

    def test_levels(self):
        self.assertIsNone(level_for(51, 250))
        self.assertEqual(level_for(50, 250), 20)
        self.assertEqual(level_for(26, 250), 20)
        self.assertEqual(level_for(25, 250), 10)
        self.assertEqual(level_for(0, 250), 10)
        self.assertIsNone(level_for(0, 0))

    def test_base_includes_carried_balance(self):
        # Пример из ТЗ: осталось 100, купили 1 200 → база 1 300, пороги 260 и 130.
        _set_balance(self.user, 100)
        tx = _buy(self.user, 1200)
        _set_balance(self.user, 261)
        self.assertIsNone(pending_notice(self.user))
        _set_balance(self.user, 260)
        self.assertEqual(pending_notice(self.user),
                         {"kind": "low", "level": 20, "cycle": tx.id, "base": 1300, "shown": False})
        _set_balance(self.user, 130)
        self.assertEqual(pending_notice(self.user)["level"], 10)

    def test_bonus_does_not_start_cycle(self):
        tx = _buy(self.user, 250)
        _set_balance(self.user, 40)
        TokenTransaction.objects.create(user=self.user, delta=5, reason="daily_bonus", balance_after=45)
        self.assertEqual(pending_notice(self.user)["cycle"], tx.id)

    def test_unlimited_no_notice(self):
        _buy(self.user, 250)
        _set_balance(self.user, 10)
        self.user.is_unlimited = True
        self.user.save(update_fields=["is_unlimited"])
        self.assertIsNone(pending_notice(self.user))

    def test_shown_stays_until_closed_then_cycle_resets(self):
        tx = _buy(self.user, 250)
        _set_balance(self.user, 50)
        self.assertTrue(record(self.user, "credits_warning_20_shown", cycle=tx.id, section="/chat")["ok"])
        # Показано — держится на других страницах/устройствах, но второй показ не пишется.
        self.assertTrue(pending_notice(self.user)["shown"])
        record(self.user, "credits_warning_20_shown", cycle=tx.id, section="/studio")
        self.assertEqual(CreditNoticeEvent.objects.filter(event="credits_warning_20_shown").count(), 1)
        record(self.user, "credits_warning_20_closed", cycle=tx.id)
        self.assertIsNone(pending_notice(self.user))  # закрыли — не возвращается
        _set_balance(self.user, 20)
        n = pending_notice(self.user)
        self.assertEqual((n["level"], n["shown"]), (10, False))
        record(self.user, "credits_warning_topup_click", level=10, cycle=tx.id, source="button")
        self.assertIsNone(pending_notice(self.user))
        _set_balance(self.user, 45)  # бонус поднял до 18 % — 20 % после 10 % не показываем
        self.assertIsNone(pending_notice(self.user))
        tx2 = _buy(self.user, 500)  # пополнение — новый цикл, статусы сброшены
        _set_balance(self.user, 100)
        self.assertEqual(pending_notice(self.user),
                         {"kind": "low", "level": 20, "cycle": tx2.id, "base": 545, "shown": False})

    def test_drop_straight_to_ten(self):
        tx = _buy(self.user, 250)
        _set_balance(self.user, 5)
        self.assertEqual(pending_notice(self.user)["level"], 10)
        record(self.user, "credits_warning_10_closed", cycle=tx.id)
        _set_balance(self.user, 40)
        self.assertIsNone(pending_notice(self.user))

    def test_stale_cycle_rejected_and_legacy_endpoint(self):
        tx = _buy(self.user, 250)
        _buy(self.user, 250)
        self.assertFalse(record(self.user, "credits_warning_20_shown", cycle=tx.id)["ok"])
        self.assertFalse(mark_shown(self.user, 15, tx.id))
        self.assertFalse(CreditNoticeEvent.objects.exists())

    def test_event_fields(self):
        tx = _buy(self.user, 250)
        _set_balance(self.user, 40)
        record(self.user, "credits_warning_20_shown", cycle=tx.id, section="/video-studio", source="banner")
        e = CreditNoticeEvent.objects.get()
        self.assertEqual((e.user_id, e.kind, e.balance, e.section, e.source, e.cycle_id),
                         (self.user.id, "20", 40, "/video-studio", "banner", tx.id))


@override_settings(CACHES=TEST_CACHES)
class FirstPurchasePromptTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email="free@example.com", password="x")

    def test_only_when_free_credits_spent(self):
        _set_balance(self.user, 3)
        self.assertIsNone(pending_notice(self.user))
        _set_balance(self.user, 0)
        self.assertEqual(pending_notice(self.user), {"kind": "first", "cycle": 0, "new": True})

    def test_once_per_24h_and_closed_stays_closed(self):
        _set_balance(self.user, 0)
        r = record(self.user, "credits_first_purchase_prompt_shown", section="/chat")
        self.assertTrue(r["ok"])
        n = pending_notice(self.user)
        self.assertEqual((n["new"], n["cycle"]), (False, r["cycle"]))  # держится до закрытия
        record(self.user, "credits_first_purchase_prompt_closed")
        self.assertIsNone(pending_notice(self.user))
        # Не раньше чем через сутки.
        later = timezone.now() + timedelta(hours=23)
        self.assertIsNone(pending_notice(self.user, now=later))
        self.assertEqual(pending_notice(self.user, now=timezone.now() + timedelta(hours=25))["new"], True)

    def test_bonus_hides_prompt_and_purchase_ends_scenario(self):
        _set_balance(self.user, 0)
        record(self.user, "credits_first_purchase_prompt_shown")
        _set_balance(self.user, 5)  # ежедневный бонус вернул кредиты
        self.assertIsNone(pending_notice(self.user))
        _buy(self.user, 250)
        _set_balance(self.user, 0)
        self.assertEqual(pending_notice(self.user)["kind"], "low")  # теперь — сценарий покупателя
        self.assertFalse(record(self.user, "credits_first_purchase_prompt_shown")["ok"])


@override_settings(CACHES=TEST_CACHES)
class NoticeApiTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(email="api@example.com", password="x")
        self.api = APIClient()
        self.api.credentials(HTTP_AUTHORIZATION=f"Bearer {RefreshToken.for_user(self.user).access_token}")

    def test_balance_and_events(self):
        tx = _buy(self.user, 250)
        self.assertIsNone(self.api.get("/api/plans/balance/").json()["low_balance"])
        _set_balance(self.user, 30)
        self.assertEqual(self.api.get("/api/plans/balance/").json()["low_balance"]["level"], 20)
        r = self.api.post("/api/plans/balance/notice-event/",
                          {"event": "credits_warning_20_shown", "cycle": tx.id, "section": "/chat"}, format="json")
        self.assertEqual(r.json(), {"ok": True, "cycle": tx.id})
        self.assertEqual(self.api.post("/api/plans/balance/notice-event/", {"event": "hack"},
                                       format="json").status_code, 400)
        self.assertEqual(APIClient().post("/api/plans/balance/notice-event/", {}, format="json").status_code, 401)
        # Старый адрес (вкладка со старой версией сайта) по-прежнему отвечает.
        legacy = self.api.post("/api/plans/balance/low-seen/", {"level": 20, "cycle": tx.id}, format="json")
        self.assertEqual(legacy.json(), {"ok": True})

    def test_report_links_purchases(self):
        staff = get_user_model().objects.create_user(email="staff@example.com", password="x", is_staff=True)
        admin = APIClient()
        admin.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(staff)}")
        _set_balance(self.user, 0)
        record(self.user, "credits_first_purchase_prompt_shown", section="/studio")
        record(self.user, "credits_first_purchase_prompt_click", source="button")
        Payment.objects.create(user=self.user, amount=299, currency="KGS", order_id="ord-1", success=True)
        _buy(self.user, 250, order_id="ord-1")
        body = admin.get("/api/manage/credit-notices/?days=30").json()
        self.assertEqual(body["events"]["credits_first_purchase_prompt_shown"], {"count": 1, "users": 1})
        self.assertEqual(body["first_purchase"]["bought"], 1)
        self.assertEqual(body["first_purchase"]["bought_after_click"], 1)
        self.assertEqual(body["first_purchase"]["revenue"], {"KGS": "299.00"})
        self.assertEqual(body["repeat_purchase"]["saw"], 0)
        self.assertEqual(APIClient().get("/api/manage/credit-notices/").status_code, 401)
