# -*- coding: utf-8 -*-
"""Денежный эквивалент кредитов (ТЗ Fara 03.12.2026): только показ, списания — в кредитах.

Держат тесты:
- кто не покупал (и с одними бонусами) — диапазон по обычным ценам продающихся тарифов;
- кто покупал — цена своего тарифа, средневзвешенная по оставшимся оплаченным кредитам;
  подарочные тратятся первыми, купленные — старые раньше новых;
- акции и снятые с продажи тарифы диапазон не меняют;
- каждое списание запоминает эквивалент в валюте человека на тот момент, и история его
  показывает; сбой расчёта списание не роняет.
"""
from __future__ import annotations

from datetime import timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from plans import history, money
from plans.models import TokenPackage, TokenTransaction
from plans.wallet import charge_tokens, clawback_tokens, credit_tokens

RATES = {"KGS": Decimal(1), "RUB": Decimal("0.95"), "USD": Decimal("0.0115")}
PRO, PREM, MAX = Decimal(499) / 500, Decimal(999) / 1200, Decimal(1999) / 2500


def _user(email, balance=0):
    user = get_user_model().objects.create_user(email=email, password="x-12345678")
    user.token_balance = balance
    user.save(update_fields=["token_balance"])
    return user


class _Base(TestCase):
    def setUp(self):
        money.forget_tariffs()
        self.pro = TokenPackage.objects.create(name="Про", name_en="Pro", tokens=500, price=Decimal("499"),
                                               is_active=True, sort_order=20)
        self.prem = TokenPackage.objects.create(name="Премиум", tokens=1200, price=Decimal("999"),
                                                is_active=True, sort_order=30)
        self.max = TokenPackage.objects.create(name="Максимум", tokens=2500, price=Decimal("1999"),
                                               is_active=True, sort_order=40)
        patcher = mock.patch("plans.money.rates", return_value=dict(RATES))
        patcher.start()
        self.addCleanup(patcher.stop)
        self.addCleanup(money.forget_tariffs)
        self.user = _user("m@example.com")

    def buy(self, pkg, user=None):
        credit_tokens(user or self.user, pkg.tokens + pkg.bonus_tokens, "purchase",
                      meta={"order_id": f"o-{pkg.pk}-{TokenTransaction.objects.count()}", "package_id": pkg.pk,
                            "tokens": pkg.tokens, "bonus_tokens": pkg.bonus_tokens})

    def gift(self, n, reason="daily_bonus", user=None):
        credit_tokens(user or self.user, n, reason, meta={})

    def own(self, user=None):
        return money.paid_state(user or self.user)


class RangeTests(_Base):
    def test_never_paid_sees_range_of_active_tariffs(self):
        self.assertIsNone(self.own())
        self.assertEqual(money.tariff_range(), (MAX, PRO))
        lo, hi = money.kgs_bounds(self.user, 38)
        self.assertEqual((lo, hi), (MAX * 38, PRO * 38))
        self.assertEqual((round(lo), round(hi)), (30, 38))

    def test_bonus_only_user_still_sees_range(self):
        self.gift(50, "welcome")
        self.gift(20, "promo")
        self.gift(30, "referral")
        self.assertIsNone(self.own())

    def test_inactive_tariff_and_sale_do_not_change_range(self):
        TokenPackage.objects.create(name="MASTER", tokens=6500, price=Decimal("4999"), is_active=False)
        self.max.sale_percent = 50
        self.max.sale_ends_at = timezone.now() + timedelta(days=1)
        self.max.save()
        self.assertEqual(money.tariff_range(), (MAX, PRO))

    def test_price_change_resets_cached_range(self):
        self.assertEqual(money.tariff_range()[1], PRO)
        self.pro.price = Decimal("600")
        self.pro.save()
        self.assertEqual(money.tariff_range()[1], Decimal(600) / 500)
        self.pro.delete()
        self.assertEqual(money.tariff_range()[1], PREM)

    def test_bonus_tokens_count_as_package_credits(self):
        self.max.bonus_tokens = 500
        self.max.save()
        self.assertEqual(money.tariff_range()[0], Decimal(1999) / 3000)

    def test_no_tariffs_no_equivalent(self):
        TokenPackage.objects.all().update(is_active=False)
        money.forget_tariffs()
        self.assertIsNone(money.tariff_range())
        self.assertIsNone(money.kgs_bounds(self.user, 38))
        self.assertIsNone(money.snapshot(self.user, 38))


class PaidTests(_Base):
    def test_single_tariff_buyer_sees_his_tariff(self):
        self.gift(50, "welcome")
        self.buy(self.pro)
        own = self.own()
        self.assertEqual(own["per_credit"], PRO)
        self.assertEqual([n["ru"] for n in own["tariffs"]], ["Про"])
        self.assertEqual(own["paid_credits"], 500)
        self.assertEqual(money.kgs_bounds(self.user, 38), (PRO * 38, PRO * 38))

    def test_gifts_are_spent_first(self):
        self.gift(100, "welcome")
        self.buy(self.pro)
        charge_tokens(self.user, 150, "chat")
        self.assertEqual(self.own()["paid_credits"], 450)

    def test_remaining_paid_credits_are_newest_purchases(self):
        self.buy(self.pro)
        self.buy(self.max)
        charge_tokens(self.user, 200, "chat")
        own = self.own()
        self.assertEqual(own["paid_credits"], 2800)
        self.assertEqual(own["per_credit"], (MAX * 2500 + PRO * 300) / 2800)
        self.assertEqual([n["ru"] for n in own["tariffs"]], ["Максимум", "Про"])
        charge_tokens(self.user, 500, "chat")
        own = self.own()
        self.assertEqual(own["per_credit"], MAX)
        self.assertEqual([n["ru"] for n in own["tariffs"]], ["Максимум"])

    def test_all_paid_spent_keeps_last_tariff_price(self):
        self.buy(self.prem)
        charge_tokens(self.user, 1200, "chat")
        self.gift(30, "admin")
        own = self.own()
        self.assertEqual(own["paid_credits"], 0)
        self.assertEqual(own["per_credit"], PREM)
        self.assertEqual(own["paid_kgs"], 0)

    def test_transfer_out_and_chargeback_reduce_paid(self):
        self.buy(self.pro)
        charge_tokens(self.user, 100, "transfer_out")
        self.assertEqual(self.own()["paid_credits"], 400)
        clawback_tokens(self.user, 50, "refund", meta={"kind": "chargeback_clawback"})
        self.assertEqual(self.own()["paid_credits"], 350)

    def test_referral_clawback_does_not_touch_paid(self):
        self.buy(self.pro)
        self.gift(100, "referral")
        clawback_tokens(self.user, 100, "refund", meta={"kind": "referral_clawback"})
        self.assertEqual(self.own()["paid_credits"], 500)

    def test_paid_money_is_by_tariff_prices(self):
        self.buy(self.pro)
        self.buy(self.max)
        own = self.own()
        self.assertEqual(own["paid_kgs"], PRO * 500 + MAX * 2500)

    def test_unknown_package_falls_back_to_known_lots(self):
        self.buy(self.pro)
        credit_tokens(self.user, 300, "purchase", meta={"order_id": "x", "package_id": 99999})
        own = self.own()
        self.assertEqual(own["per_credit"], PRO)
        self.assertEqual(own["paid_credits"], 800)

    def test_subscriber_sees_subscription_price(self):
        from subscriptions import service
        from subscriptions.tests import make_payment, make_plan

        plan = make_plan(code="plus", weekly=300, month="990")
        with mock.patch("subscriptions.service.notify_activation"):
            service.activate_for_payment(make_payment(self.user, plan))
        own = self.own()
        self.assertEqual(own["per_credit"], Decimal("990") / plan.credits_for("month"))
        self.assertEqual([n["ru"] for n in own["tariffs"]], ["Plus"])


class SnapshotTests(_Base):
    def last(self, reason="chat"):
        return TokenTransaction.objects.filter(user=self.user, reason=reason).latest("id")

    def test_charge_stores_range_in_display_currency(self):
        self.gift(100, "welcome")
        type(self.user).objects.filter(pk=self.user.pk).update(display_currency="RUB")
        charge_tokens(self.user, 38, "cartoon_scene", meta={"scene": 7})
        meta = self.last("cartoon_scene").meta
        self.assertEqual(meta["scene"], 7)
        self.assertEqual(meta["money"]["cur"], "RUB")
        self.assertAlmostEqual(meta["money"]["lo"], float(MAX * 38 * RATES["RUB"]), places=5)
        self.assertAlmostEqual(meta["money"]["hi"], float(PRO * 38 * RATES["RUB"]), places=5)

    def test_buyer_charge_is_exact_and_default_currency_is_som(self):
        self.buy(self.pro)
        charge_tokens(self.user, 38, "chat")
        snap = self.last().meta["money"]
        self.assertEqual(snap["cur"], "KGS")
        self.assertAlmostEqual(snap["lo"], float(PRO * 38), places=5)
        self.assertEqual(snap["lo"], snap["hi"])

    def test_stale_user_object_uses_saved_currency(self):
        self.gift(100)
        stale = type(self.user).objects.get(pk=self.user.pk)
        type(self.user).objects.filter(pk=self.user.pk).update(display_currency="USD")
        charge_tokens(stale, 10, "chat")
        self.assertEqual(self.last().meta["money"]["cur"], "USD")

    def test_not_spending_and_free_rows_have_no_equivalent(self):
        self.gift(500)
        charge_tokens(self.user, 0, "cartoon_voice", meta={"scene": 1})
        charge_tokens(self.user, 10, "transfer_out", meta={"to": 2})
        clawback_tokens(self.user, 10, "admin", meta={"note": "x"})
        self.assertEqual(self.last("cartoon_voice").meta, {"scene": 1})
        self.assertNotIn("money", self.last("transfer_out").meta)
        self.assertNotIn("money", self.last("admin").meta)

    def test_partial_clawback_scales_equivalent(self):
        self.gift(10)
        self.assertEqual(clawback_tokens(self.user, 20, "vstudio_video", meta={"partial": True}), 10)
        snap = self.last("vstudio_video").meta["money"]
        self.assertAlmostEqual(snap["lo"], float(MAX * 10), places=5)
        self.assertAlmostEqual(snap["hi"], float(PRO * 10), places=5)

    def test_failed_calculation_never_breaks_charge(self):
        self.gift(100)
        with mock.patch("plans.money.kgs_bounds", side_effect=RuntimeError("boom")):
            charge_tokens(self.user, 10, "chat", meta={"m": 1})
        self.assertEqual(self.last().meta, {"m": 1})
        self.user.refresh_from_db()
        self.assertEqual(self.user.token_balance, 90)

    def test_history_shows_stored_equivalent(self):
        self.gift(100)
        charge_tokens(self.user, 38, "chat")
        TokenTransaction.objects.create(user=self.user, delta=-5, reason="chat", balance_after=57, meta={})
        TokenTransaction.objects.create(user=self.user, delta=-5, reason="chat", balance_after=52,
                                        meta={"money": {"cur": "EUR", "lo": 1, "hi": 2}})
        items = [i for i in history.build(self.user)["items"] if i["source"] == "credits" and i["credits"] < 0]
        with_money = [i for i in items if "money" in i]
        self.assertEqual(len(with_money), 1)
        self.assertEqual(with_money[0]["credits"], -38)
        self.assertEqual(with_money[0]["money"]["cur"], "KGS")
        # Позже сменились курс и валюта человека — в истории сумма та же.
        type(self.user).objects.filter(pk=self.user.pk).update(display_currency="RUB")
        again = [i for i in history.build(self.user)["items"] if "money" in i][0]
        self.assertEqual(again["money"], with_money[0]["money"])


class ApiTests(_Base):
    def test_credit_value_for_guest(self):
        data = APIClient().get("/api/plans/credit-value/").json()
        self.assertIsNone(data["own"])
        self.assertEqual(Decimal(data["range"]["min"]), MAX)
        self.assertEqual(Decimal(data["range"]["max"]), PRO)
        self.assertEqual(data["display_currency"], "")

    def test_credit_value_ignores_broken_token(self):
        client = APIClient()
        client.credentials(HTTP_AUTHORIZATION="Bearer broken")
        response = client.get("/api/plans/credit-value/")
        self.assertEqual(response.status_code, 200)

    def test_credit_value_for_buyer(self):
        self.buy(self.prem)
        client = APIClient()
        client.force_authenticate(self.user)
        response = client.get("/api/plans/credit-value/")
        self.assertEqual(response["Cache-Control"], "private, no-store")
        own = response.json()["own"]
        self.assertEqual(Decimal(own["per_credit"]), PREM)
        self.assertEqual(own["paid_credits"], 1200)
        self.assertEqual(own["tariffs"][0]["ru"], "Премиум")

    def test_display_currency_saved(self):
        client = APIClient()
        client.force_authenticate(self.user)
        self.assertEqual(client.post("/api/plans/display-currency/", {"currency": "rub"}, format="json").json(),
                         {"currency": "RUB"})
        self.user.refresh_from_db()
        self.assertEqual(self.user.display_currency, "RUB")
        self.assertEqual(client.get("/api/plans/credit-value/").json()["display_currency"], "RUB")
        self.assertEqual(client.post("/api/plans/display-currency/", {"currency": "EUR"},
                                     format="json").status_code, 400)
        # Старое поле оплаты FreedomPay не трогаем.
        self.assertEqual(self.user.selected_currency, "USD")

    def test_display_currency_needs_login(self):
        self.assertEqual(APIClient().post("/api/plans/display-currency/", {"currency": "RUB"},
                                          format="json").status_code, 401)
