# -*- coding: utf-8 -*-
"""Акция на пакеты кредитов (ТЗ Fara 06.12.2026, plans/sale.py).

Что здесь проверяется — по деньгам:
* витрина и оплата называют одну и ту же сумму: по акции списывается цена по
  акции любым способом (карта и банки в сомах, единый QR, рубли, крипта);
* акция кончилась — снова обычная цена, хотя бы страницу никто не обновлял;
* к ссылке, заведённой по прежней цене, не возвращают (ни при повторном
  нажатии, ни баннером «продолжить оплату»);
* личная скидка (промокод, прежняя «при уходе») с акцией не складывается:
  действует более выгодная, менее выгодная не тратится;
* окно «скидки при уходе» на время акции не предлагается вовсе;
* админка: процент и срок проверяются, «всем пакетам» — разом или никому.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient, APIRequestFactory, force_authenticate

from payments.models import Payment
from plans.models import ExitDiscountOffer, TokenPackage
from plans.sale import (SALE_MAX_PERCENT, any_sale_active, package_price, price_basis, sale_errors,
                        sale_price, showcase_fields)

TEST_CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                           "LOCATION": "plans-package-sale-tests"}}
FP = dict(FREEDOM_PAY_MERCHANT_ID="m1", FREEDOM_PAY_TOKEN="secret",
          FREEDOM_PAY_INIT_PAYMENT_URL="https://fp.example/init_payment.php",
          YOOKASSA_SHOP_ID="", YOOKASSA_SECRET_KEY="", KGS_METHODS_MODE="off")


def _fp_ok(*args, **kwargs):
    resp = MagicMock(status_code=200)
    order_id = (kwargs.get("data") or {}).get("pg_order_id")
    resp.json.return_value = {"pg_status": "ok", "pg_redirect_url": f"https://pay.example/{order_id}"}
    return resp


def _sale(package, percent=20, hours=2):
    TokenPackage.objects.filter(pk=package.pk).update(
        sale_percent=percent, sale_ends_at=timezone.now() + timedelta(hours=hours))
    package.refresh_from_db()


def _end_sale(package):
    TokenPackage.objects.filter(pk=package.pk).update(sale_ends_at=timezone.now() - timedelta(seconds=1))
    package.refresh_from_db()


# ============================================================== расчёт ===

class SalePriceTests(TestCase):
    def test_rounding_down_in_favour_of_buyer(self):
        self.assertEqual(sale_price(Decimal("490"), 20), Decimal("392.00"))
        # 490 × 0,85 = 416,5 — на карточке не бывает «416,5 сом».
        self.assertEqual(sale_price(Decimal("490"), 15), Decimal("416.00"))
        # Цена с копейками — до копейки вниз: 4,99 × 0,85 = 4,2415.
        self.assertEqual(sale_price(Decimal("4.99"), 15), Decimal("4.24"))

    def test_impossible_sales(self):
        for percent in (0, -5, SALE_MAX_PERCENT + 1, None, "x"):
            self.assertIsNone(sale_price(Decimal("490"), percent), percent)
        self.assertIsNone(sale_price(Decimal("0"), 20))
        # 1 сом со скидкой 50% — это 0 сом: такой акции нет.
        self.assertIsNone(sale_price(Decimal("1"), 50))

    def test_sale_works_only_until_its_end(self):
        pkg = TokenPackage.objects.create(name="A", tokens=500, price=Decimal("490"))
        now = timezone.now()
        self.assertFalse(package_price(pkg, now).on_sale)
        pkg.sale_percent = 20
        self.assertFalse(package_price(pkg, now).on_sale, "без даты окончания акции нет")
        pkg.sale_ends_at = now + timedelta(minutes=1)
        pp = package_price(pkg, now)
        self.assertEqual((pp.price, pp.list_price, pp.percent), (Decimal("392.00"), Decimal("490.00"), 20))
        later = package_price(pkg, now + timedelta(minutes=1))
        self.assertEqual((later.price, later.on_sale), (Decimal("490.00"), False))

    def test_price_basis_of_old_and_new_payments(self):
        def pay(**kw):
            return Payment(user=None, amount=kw.pop("amount", Decimal("490")), currency=kw.pop("currency", "KGS"),
                           request=kw.pop("request", {}))
        self.assertEqual(price_basis(pay(request={"base_amount": "392.00"}, amount=Decimal("343"))),
                         Decimal("392.00"))
        self.assertEqual(price_basis(pay(request={"kgs_price": "490.00"}, amount=Decimal("5.6"),
                                         currency="RUB")), Decimal("490.00"))
        self.assertEqual(price_basis(pay(request={"exit_discount": {"original_amount": "490.00"}},
                                         amount=Decimal("392"))), Decimal("490.00"))
        self.assertEqual(price_basis(pay()), Decimal("490.00"))
        self.assertIsNone(price_basis(pay(currency="USD")))

    def test_admin_checks(self):
        now = timezone.now()
        self.assertEqual(sale_errors(0, None, Decimal("490"), now), {})
        self.assertIn("sale_ends_at", sale_errors(20, None, Decimal("490"), now))
        self.assertIn("sale_ends_at", sale_errors(20, now - timedelta(minutes=1), Decimal("490"), now))
        self.assertIn("sale_percent", sale_errors(SALE_MAX_PERCENT + 1, now + timedelta(hours=1),
                                                  Decimal("490"), now))
        self.assertEqual(sale_errors(20, now + timedelta(hours=1), Decimal("490"), now), {})


# ============================================================== витрина ===

@override_settings(CACHES=TEST_CACHES)
class ShowcaseTests(TestCase):
    def setUp(self):
        cache.clear()
        self.a = TokenPackage.objects.create(name="Старт", tokens=500, price=Decimal("490"), sort_order=1)
        self.b = TokenPackage.objects.create(name="Про", tokens=1000, price=Decimal("990"), sort_order=2)
        self.client = APIClient()

    def test_packages_show_sale_price_old_price_and_countdown(self):
        _sale(self.a, 20, hours=2)
        rows = {row["name"]: row for row in self.client.get("/api/plans/packages/").data}
        a, b = rows["Старт"], rows["Про"]
        self.assertEqual((a["price"], a["list_price"]), ("392.00", "490.00"))
        self.assertEqual(a["sale"]["percent"], 20)
        self.assertTrue(7190 <= a["sale"]["seconds_left"] <= 7200, a["sale"])
        self.assertEqual((b["price"], b["list_price"], b["sale"]), ("990.00", "990.00", None))

    def test_value_endpoint_says_the_same(self):
        _sale(self.b, 10)
        rows = {row["id"]: row for row in self.client.get("/api/plans/packages/value/").data["packages"]}
        self.assertEqual((rows[self.b.id]["price"], rows[self.b.id]["list_price"]), ("891.00", "990.00"))
        self.assertEqual(rows[self.b.id]["sale"]["percent"], 10)
        self.assertIsNone(rows[self.a.id]["sale"])

    def test_ended_sale_disappears_without_anyone_touching_it(self):
        _sale(self.a, 20)
        _end_sale(self.a)
        row = self.client.get("/api/plans/packages/").data[0]
        self.assertEqual((row["price"], row["sale"]), ("490.00", None))
        self.assertFalse(any_sale_active())

    def test_hidden_package_sale_does_not_count(self):
        _sale(self.a, 20)
        self.assertTrue(any_sale_active())
        TokenPackage.objects.filter(pk=self.a.pk).update(is_active=False)
        self.assertFalse(any_sale_active())

    def test_showcase_fields_are_stable_within_one_answer(self):
        _sale(self.a, 20, hours=1)
        now = timezone.now()
        self.assertEqual(showcase_fields(self.a, now)["sale"]["seconds_left"], 3599)


# ======================================================= оплата картой ===

@override_settings(CACHES=TEST_CACHES, **FP)
class CardPurchaseTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(email="buyer@example.com", password="x")
        self.pkg = TokenPackage.objects.create(name="A", tokens=500, bonus_tokens=20, price=Decimal("490"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def buy(self, **extra):
        return self.client.post("/api/plans/purchase/", {"package_id": self.pkg.id, **extra}, format="json")

    def offer(self, percent, source="promo"):
        now = timezone.now()
        return ExitDiscountOffer.objects.create(
            user=self.user, shown_at=now, claimed_at=now, percent=percent, source=source,
            expires_at=now + timedelta(days=3))

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_sale_price_goes_to_the_bank_and_credits_stay(self, post):
        _sale(self.pkg, 20)
        r = self.buy()
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["amount"], "392.00")
        sent = post.call_args.kwargs["data"]
        self.assertEqual(sent["pg_amount"], "392.00")
        # Ссылка по цене акции не живёт сутки (иначе платили бы со скидкой после конца акции),
        # но и не короче окна возврата: у возвращённой на 29-й минуте ссылки остаётся 15 минут.
        self.assertEqual(sent["pg_lifetime"], "2700")
        payment = Payment.objects.get(order_id=r.data["order_id"])
        self.assertEqual(payment.amount, Decimal("392.00"))
        self.assertEqual(payment.request["base_amount"], "392.00")
        self.assertEqual(payment.request["sale"]["percent"], 20)
        self.assertEqual(payment.request["sale"]["list_amount"], "490.00")
        # Кредиты — те же, что и без акции.
        self.assertEqual((payment.request["token_purchase"]["tokens"],
                          payment.request["token_purchase"]["bonus_tokens"]), (500, 20))

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_without_sale_request_is_as_before(self, post):
        r = self.buy()
        self.assertEqual(r.data["amount"], "490.00")
        sent = post.call_args.kwargs["data"]
        self.assertNotIn("pg_lifetime", sent)
        payment = Payment.objects.get(order_id=r.data["order_id"])
        self.assertNotIn("sale", payment.request)
        self.assertEqual(payment.request["base_amount"], "490.00")

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_old_link_is_not_reused_after_price_changed(self, post):
        full = self.buy().data
        # Повторное нажатие без перемен — та же ссылка.
        self.assertTrue(self.buy().data.get("resumed"))

        _sale(self.pkg, 20)
        on_sale = self.buy().data
        self.assertFalse(on_sale.get("resumed"))
        self.assertNotEqual(on_sale["order_id"], full["order_id"])
        self.assertEqual(on_sale["amount"], "392.00")
        again = self.buy().data
        self.assertEqual((again.get("resumed"), again["order_id"]), (True, on_sale["order_id"]))

        _end_sale(self.pkg)
        after = self.buy().data
        self.assertFalse(after.get("resumed"))
        self.assertEqual(after["amount"], "490.00")

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_resume_banner_hides_link_with_old_price(self, post):
        old = self.buy().data
        pending = self.client.get("/api/plans/purchase/pending/").data["pending"]
        self.assertEqual(pending["order_id"], old["order_id"])
        _sale(self.pkg, 20)
        self.assertIsNone(self.client.get("/api/plans/purchase/pending/").data["pending"])
        new = self.buy().data
        pending = self.client.get("/api/plans/purchase/pending/").data["pending"]
        self.assertEqual((pending["order_id"], pending["amount"]), (new["order_id"], "392.00"))

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_weaker_personal_discount_is_not_spent(self, post):
        offer = self.offer(10)
        _sale(self.pkg, 20)
        r = self.buy()
        self.assertEqual(r.data["amount"], "392.00")
        payment = Payment.objects.get(order_id=r.data["order_id"])
        self.assertNotIn("exit_discount", payment.request)
        offer.refresh_from_db()
        self.assertIsNone(offer.applied_to_payment_id)
        # Повторное нажатие не плодит ссылки из-за неистраченной скидки.
        self.assertTrue(self.buy().data.get("resumed"))

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_stronger_personal_discount_counts_from_the_regular_price(self, post):
        offer = self.offer(30)
        _sale(self.pkg, 20)
        r = self.buy()
        # 490 × 0,7 = 343, а не 392 × 0,7: скидки не складываются.
        self.assertEqual(r.data["amount"], "343.00")
        payment = Payment.objects.get(order_id=r.data["order_id"])
        self.assertEqual(payment.request["exit_discount"]["original_amount"], "490.00")
        self.assertEqual(payment.request["exit_discount"]["percent"], 30)
        self.assertEqual(payment.request["base_amount"], "392.00")
        offer.refresh_from_db()
        self.assertEqual(offer.applied_to_payment_id, payment.pk)

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_full_price_link_dropped_when_personal_discount_beats_sale(self, post):
        _sale(self.pkg, 20)
        first = self.buy().data
        self.offer(30)
        second = self.buy().data
        self.assertNotEqual(second["order_id"], first["order_id"])
        self.assertEqual(second["amount"], "343.00")

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_personal_discount_link_survives_sale_start_while_it_is_better(self, post):
        # Личная −20 % (392), ссылка заведена. Началась акция −10 % (441): витрина и так
        # показывает 392 — к той же ссылке и возвращаем, а не заводим новую за 441.
        self.offer(20)
        first = self.buy().data
        self.assertEqual(first["amount"], "392.00")
        _sale(self.pkg, 10)
        again = self.buy().data
        self.assertEqual((again.get("resumed"), again["order_id"], again["amount"]),
                         (True, first["order_id"], "392.00"))
        pending = self.client.get("/api/plans/purchase/pending/").data["pending"]
        self.assertEqual((pending["order_id"], pending["amount"]), (first["order_id"], "392.00"))

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_personal_discount_link_survives_sale_end(self, post):
        # Ссылка с личной −20 % заведена во время акции −10 %; акция кончилась — личная
        # скидка по-прежнему 392, ссылка верна.
        _sale(self.pkg, 10)
        self.offer(20)
        first = self.buy().data
        self.assertEqual(first["amount"], "392.00")
        _end_sale(self.pkg)
        again = self.buy().data
        self.assertEqual((again.get("resumed"), again["order_id"]), (True, first["order_id"]))

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_personal_discount_link_dropped_when_sale_beats_it(self, post):
        # Личная −10 % (441), потом акция −30 % (343): ссылка за 441 уже дороже витрины.
        self.offer(10)
        first = self.buy().data
        self.assertEqual(first["amount"], "441.00")
        _sale(self.pkg, 30)
        again = self.buy().data
        self.assertNotEqual(again["order_id"], first["order_id"])
        self.assertEqual(again["amount"], "343.00")
        pending = self.client.get("/api/plans/purchase/pending/").data["pending"]
        self.assertEqual(pending["order_id"], again["order_id"])

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_personal_discount_link_dropped_when_regular_price_changed(self, post):
        self.offer(20)
        first = self.buy().data
        TokenPackage.objects.filter(pk=self.pkg.pk).update(price=Decimal("500"))
        again = self.buy().data
        self.assertNotEqual(again["order_id"], first["order_id"])


@override_settings(CACHES=TEST_CACHES, **{**FP, "CURRENCY_KGS_TO_RUB_RATE": "1.10"})
class RublePurchaseTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(email="buyer@example.com", password="x")
        self.pkg = TokenPackage.objects.create(name="A", tokens=500, price=Decimal("490"))
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    def test_rubles_pay_sale_price_by_the_same_rate(self):
        _sale(self.pkg, 20)
        created = {"id": "yk-1", "confirmation": {"confirmation_url": "https://yoomoney.example/pay"}}
        with patch("payments.yookassa.is_configured", return_value=True), \
                patch("payments.yookassa.create_payment", return_value=created) as create:
            r = self.client.post("/api/plans/purchase/", {"package_id": self.pkg.id, "pay_currency": "RUB"},
                                 format="json")
        self.assertEqual(r.status_code, 200, r.data)
        # 392 × 1,10 = 431,20 ₽ — как на витрине в рублях.
        self.assertEqual(r.data["amount"], "431.20")
        self.assertEqual(create.call_args.kwargs["amount"], "431.20")
        payment = Payment.objects.get(order_id=r.data["order_id"])
        self.assertEqual((payment.request["kgs_price"], payment.request["base_amount"]), ("392.00", "392.00"))
        self.assertEqual(payment.request["sale"]["percent"], 20)


# ================================================================ крипта ===

class CryptoPurchaseTests(TestCase):
    def test_crypto_invoice_uses_sale_price(self):
        from payments import tests_crypto as tc
        from plans.views import TokenPurchaseView

        with override_settings(SITE_BASE_URL="https://esai.test", CRYPTO_PAYMENTS_MODE="on",
                               NOWPAYMENTS_API_KEY="k", CRYPTO_ALLOWED_CURRENCIES="usdttrc20",
                               CACHES=tc.TEST_CACHES):
            cache.clear()
            user = get_user_model().objects.create_user(email="buyer@example.com", password="testpass123")
            package = TokenPackage.objects.create(name="Про", tokens=1000, price=Decimal("990"))
            _sale(package, 20)
            case = tc.PurchaseTests()
            adapter = case._adapter()
            request = APIRequestFactory().post(
                "/purchase/", {"package_id": package.id, "pay_currency": "USD", "crypto_currency": "usdttrc20"},
                format="json")
            force_authenticate(request, user=user)
            with patch("payments.crypto.registry.get_adapter", return_value=adapter), \
                    patch("payments.crypto.rates.kgs_to_usd",
                          side_effect=lambda kgs: ((Decimal(kgs) / Decimal("87.5")).quantize(Decimal("0.01")),
                                                   Decimal("87.5"))) as rate:
                response = TokenPurchaseView.as_view()(request)
        self.assertEqual(response.status_code, 200, response.data)
        self.assertEqual(rate.call_args.args[0], Decimal("792.00"))
        payment = Payment.objects.get(order_id=response.data["order_id"])
        self.assertEqual((payment.request["kgs_price"], payment.request["sale"]["percent"]), ("792.00", 20))


# ================================================== скидка «при уходе» ===

@override_settings(CACHES=TEST_CACHES, EXIT_DISCOUNT_ENABLED=True)
class ExitPopupTests(TestCase):
    def setUp(self):
        cache.clear()
        self.pkg = TokenPackage.objects.create(name="A", tokens=500, price=Decimal("490"))
        self.client = APIClient()
        self.headers = {"HTTP_X_DEVICE_KEY": "device-key-for-tests-0001"}

    def status(self):
        return self.client.get("/api/plans/exit-discount/status/", **self.headers).data

    def show(self):
        return self.client.post("/api/plans/exit-discount/show/", {"device_key": "device-key-for-tests-0001"},
                                format="json", **self.headers)

    def test_no_popup_while_sale_runs(self):
        self.assertTrue(self.status()["eligible_for_popup"])
        _sale(self.pkg, 20)
        self.assertFalse(self.status()["eligible_for_popup"])
        r = self.show()
        self.assertEqual((r.status_code, r.data["detail"]), (409, "exit_discount_off"))
        self.assertFalse(ExitDiscountOffer.objects.exclude(shown_at=None).exists())
        _end_sale(self.pkg)
        self.assertTrue(self.status()["eligible_for_popup"])
        self.assertEqual(self.show().status_code, 200)

    @override_settings(EXIT_DISCOUNT_ENABLED=False)
    def test_switched_off_discount_cannot_be_taken_by_direct_request(self):
        self.assertFalse(self.status()["eligible_for_popup"])
        self.assertEqual(self.show().status_code, 409)


# ================================================================ админка ===

@override_settings(CACHES=TEST_CACHES)
class AdminSaleTests(TestCase):
    def setUp(self):
        cache.clear()
        users = get_user_model().objects
        self.staff = users.create_user(email="staff@example.com", password="x", is_staff=True)
        self.a = TokenPackage.objects.create(name="Старт", tokens=500, price=Decimal("490"), sort_order=1)
        self.b = TokenPackage.objects.create(name="Про", tokens=1000, price=Decimal("990"), sort_order=2)
        self.hidden = TokenPackage.objects.create(name="Старый", tokens=10, price=Decimal("50"),
                                                  is_active=False, sort_order=3)
        self.client = APIClient()
        self.client.force_authenticate(self.staff)
        self.soon = (timezone.now() + timedelta(days=2)).isoformat()

    def patch(self, pkg, **body):
        return self.client.patch(f"/api/manage/packages/{pkg.id}/", body, format="json")

    def test_percent_needs_a_future_end(self):
        r = self.patch(self.a, sale_percent=20)
        self.assertEqual(r.status_code, 400)
        self.assertIn("sale_ends_at", r.data["detail"])
        past = (timezone.now() - timedelta(minutes=5)).isoformat()
        self.assertEqual(self.patch(self.a, sale_percent=20, sale_ends_at=past).status_code, 400)
        self.assertEqual(self.patch(self.a, sale_percent=SALE_MAX_PERCENT + 1, sale_ends_at=self.soon).status_code,
                         400)
        r = self.patch(self.a, sale_percent=20, sale_ends_at=self.soon)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["sale_now"]["price"], "392.00")
        self.assertTrue(r.data["sale_now"]["active"])
        self.assertEqual(APIClient().get("/api/plans/packages/").data[0]["price"], "392.00")

    def test_ended_sale_does_not_block_other_edits(self):
        _sale(self.a, 20)
        _end_sale(self.a)
        r = self.patch(self.a, name="Старт+", price="500")
        self.assertEqual(r.status_code, 200, r.data)
        # Снять акцию — и срок уходит вместе с процентом.
        r = self.patch(self.a, sale_percent=0)
        self.assertEqual((r.data["sale_percent"], r.data["sale_ends_at"]), (0, None))

    def test_one_sale_for_all_packages_and_off_again(self):
        r = self.client.post("/api/manage/packages/sale/", {"percent": 20, "ends_at": self.soon}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["updated"], 3)
        prices = [row["price"] for row in APIClient().get("/api/plans/packages/").data]
        self.assertEqual(prices, ["392.00", "792.00"])
        self.hidden.refresh_from_db()
        self.assertEqual(self.hidden.sale_percent, 20)

        r = self.client.post("/api/manage/packages/sale/", {"percent": 0}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertFalse(TokenPackage.objects.exclude(sale_percent=0).exists())
        self.assertFalse(TokenPackage.objects.exclude(sale_ends_at=None).exists())

    def test_all_or_nothing(self):
        # 1 сом со скидкой 50% — ноль: такой акции быть не может, и остальным её тоже не ставим.
        TokenPackage.objects.filter(pk=self.hidden.pk).update(price=Decimal("1"))
        r = self.client.post("/api/manage/packages/sale/", {"percent": 50, "ends_at": self.soon}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.data["detail"]["package"], "Старый")
        self.assertFalse(TokenPackage.objects.exclude(sale_percent=0).exists())

    def test_only_listed_packages(self):
        r = self.client.post("/api/manage/packages/sale/",
                             {"percent": 15, "ends_at": self.soon, "ids": [self.b.id]}, format="json")
        self.assertEqual((r.status_code, r.data["updated"]), (200, 1))
        self.a.refresh_from_db()
        self.b.refresh_from_db()
        self.assertEqual((self.a.sale_percent, self.b.sale_percent), (0, 15))

    def test_bad_input_is_refused_not_guessed(self):
        sale = "/api/manage/packages/sale/"
        # Строка "12" по буквам дала бы пакеты 1 и 2.
        r = self.client.post(sale, {"percent": 20, "ends_at": self.soon, "ids": str(self.a.id)}, format="json")
        self.assertEqual(r.status_code, 400, r.data)
        self.assertIn("ids", r.data["detail"])
        # Даты 30 февраля нет — отказ, а не 500.
        r = self.client.post(sale, {"percent": 20, "ends_at": "2027-02-30T10:00:00"}, format="json")
        self.assertEqual(r.status_code, 400, r.data)
        # 20.9 % молча в 20 % не превращаем.
        r = self.client.post(sale, {"percent": 20.9, "ends_at": self.soon}, format="json")
        self.assertEqual(r.status_code, 400, r.data)
        self.assertEqual(self.client.post(sale, {"percent": True, "ends_at": self.soon},
                                          format="json").status_code, 400)
        self.assertFalse(TokenPackage.objects.exclude(sale_percent=0).exists())
        # Целое число в виде 20.0 — это 20.
        r = self.client.post(sale, {"percent": 20.0, "ends_at": self.soon}, format="json")
        self.assertEqual(r.status_code, 200, r.data)

    def test_django_admin_follows_the_same_rules(self):
        from django.core.exceptions import ValidationError

        pkg = TokenPackage.objects.get(pk=self.a.pk)
        pkg.sale_percent, pkg.sale_ends_at = 20, timezone.now() - timedelta(minutes=5)
        with self.assertRaises(ValidationError):
            pkg.clean()  # новая акция с прошедшим сроком
        # Кончившаяся акция не мешает поправить название и цену.
        _sale(self.a, 20)
        _end_sale(self.a)
        pkg = TokenPackage.objects.get(pk=self.a.pk)
        pkg.name, pkg.price = "Старт+", Decimal("1")
        pkg.clean()

    def test_not_for_regular_users(self):
        user = get_user_model().objects.create_user(email="u@example.com", password="x")
        client = APIClient()
        client.force_authenticate(user)
        r = client.post("/api/manage/packages/sale/", {"percent": 20, "ends_at": self.soon}, format="json")
        self.assertEqual(r.status_code, 403)


# ============================================== предел скидки без убытка ===

@override_settings(CACHES=TEST_CACHES, VIDEO_MIN_MARGIN=0.4)
class BreakEvenTests(TestCase):
    """Подсказка в админке: до какой скидки генерации ещё окупаются (plans.sale.break_even).

    Пакеты: «Старт» 500 кр за 500 сом (1 сом за кредит) и «Макс» 2500 кр за 2000 сом
    (0,8 сом — самый дешёвый кредит, от него считаются цены генераций).
    """

    def setUp(self):
        cache.clear()
        self.small = TokenPackage.objects.create(name="Старт", tokens=500, price=Decimal("500"), sort_order=1)
        self.big = TokenPackage.objects.create(name="Макс", tokens=2500, price=Decimal("2000"), sort_order=2)
        TokenPackage.objects.create(name="Скрытый", tokens=10, price=Decimal("1"), is_active=False, sort_order=3)

    def test_legacy_video_floor(self):
        from ai import pricing
        from plans.sale import break_even

        # Видео не дешевле себестоимости / 0,6: себестоимость кредита ≤ 0,6 × 0,8 = 0,48 сом.
        with pricing.override_config(mode="legacy", kgs_per_usd=Decimal("87.5")):
            limit = break_even()
        self.assertEqual(limit["source"], "video_floor")
        self.assertEqual(limit["markup_pct"], 66)
        # «Макс»: 1 − 0,48 / 0,8 = 40 %; «Старт»: 1 − 0,48 / 1 = 52 %; скрытый пакет не считается.
        self.assertEqual(limit["by_package"], {self.small.pk: 52, self.big.pk: 40})
        self.assertEqual(limit["percent"], 40)

    def _model(self, name, **kw):
        from ai.models import GPTModels

        kw.setdefault("openrouter_id", f"t/{name}")
        kw.setdefault("is_active", True)
        kw.setdefault("category", "chat")
        return GPTModels.objects.create(name=name, max_tokens=100, markup_coefficient=1, **kw)

    def test_markup_mode_main_limit_by_common_markup(self):
        from ai import pricing
        from plans.sale import break_even

        self._model("a")
        # Своя наценка выше общей — запас больше, не исключение.
        self._model("rich", markup_pct=Decimal("90"))
        # Выключенная модель с наценкой 0 % ничего не трогает.
        self._model("off", is_active=False, markup_pct=Decimal("0"))
        with pricing.override_config(mode="markup", markup_pct=Decimal("30"), floor_pct=Decimal("25"),
                                     kgs_per_usd=Decimal("87.5")):
            limit = break_even()
        self.assertEqual((limit["source"], limit["markup_pct"]), ("markup", 30))
        # Себестоимость кредита ≤ 0,8 / 1,3 ≈ 0,615 сом: «Макс» — 23 %, «Старт» — 38 %.
        self.assertEqual(limit["by_package"], {self.small.pk: 38, self.big.pk: 23})
        self.assertEqual(limit["percent"], 23)
        self.assertEqual((limit["exceptions"], limit["exceptions_more"]), ([], 0))

    def test_thin_model_is_an_exception_not_the_limit(self):
        """Одна модель со своей низкой наценкой (на проде — Nano Banana, 10 %) не опускает предел
        для всех, а идёт отдельной строкой со своим пределом."""
        from ai import pricing
        from plans.sale import break_even

        self._model("a")
        # Своя наценка 10 % ниже порога 25 % — действует порог: 25 %.
        thin = self._model("Nano", markup_pct=Decimal("10"))
        with pricing.override_config(mode="markup", markup_pct=Decimal("30"), floor_pct=Decimal("25"),
                                     kgs_per_usd=Decimal("87.5")):
            limit = break_even()
        self.assertEqual(limit["percent"], 23)
        # 0,8 / 1,25 = 0,64 сом: «Макс» — 20 %, «Старт» — 36 %.
        self.assertEqual(limit["exceptions"], [{
            "id": thin.pk, "name": "Nano", "markup_pct": 25, "percent": 20,
            "by_package": {self.small.pk: 36, self.big.pk: 20},
        }])

    def test_free_models_do_not_count(self):
        """«:free» у OpenRouter стоит 0 — со скидкой в минус не уходит (на проде так предел был 0 %)."""
        from ai import pricing
        from plans.sale import break_even

        self._model("a")
        self._model("free", openrouter_id="t/free:free", markup_pct=Decimal("0"))
        with pricing.override_config(mode="markup", markup_pct=Decimal("70"), floor_pct=Decimal("0"),
                                     kgs_per_usd=Decimal("87.5")):
            limit = break_even()
        # 0,8 / 1,7 ≈ 0,47 сом: «Макс» — 41 % (как на проде), «Старт» — 52 %.
        self.assertEqual((limit["percent"], limit["markup_pct"]), (41, 70))
        self.assertEqual(limit["by_package"], {self.small.pk: 52, self.big.pk: 41})
        self.assertEqual(limit["exceptions"], [])

    def test_exceptions_are_sorted_and_capped(self):
        from ai import pricing
        from plans import sale

        for i in range(sale.BREAK_EVEN_EXCEPTIONS_SHOWN + 2):
            self._model(f"m{i}", markup_pct=Decimal(str(60 - i)))
        with pricing.override_config(mode="markup", markup_pct=Decimal("70"), floor_pct=Decimal("0"),
                                     kgs_per_usd=Decimal("87.5")):
            limit = sale.break_even()
        shown = limit["exceptions"]
        self.assertEqual(len(shown), sale.BREAK_EVEN_EXCEPTIONS_SHOWN)
        self.assertEqual(limit["exceptions_more"], 2)
        # Самые «тонкие» — первыми.
        self.assertEqual([row["markup_pct"] for row in shown], [54, 55, 56, 57, 58])
        self.assertTrue(all(row["percent"] < limit["percent"] for row in shown))

    def test_video_model_gone_from_openrouter_is_not_an_exception(self):
        from ai import pricing
        from plans.sale import break_even

        self._model("gone", openrouter_id="v/gone", category="video", markup_pct=Decimal("5"))
        listed = frozenset(f"v/m{i}" for i in range(6))
        with patch("ai.video_listing.listed_video_ids", return_value=listed), \
                pricing.override_config(mode="markup", markup_pct=Decimal("70"), floor_pct=Decimal("0"),
                                        kgs_per_usd=Decimal("87.5")):
            limit = break_even()
        self.assertEqual(limit["exceptions"], [])

    def test_legacy_mode_has_no_exceptions(self):
        from ai import pricing
        from plans.sale import break_even

        self._model("thin", markup_pct=Decimal("1"))
        with pricing.override_config(mode="legacy", kgs_per_usd=Decimal("87.5")):
            limit = break_even()
        self.assertEqual((limit["source"], limit["exceptions"]), ("video_floor", []))

    def test_no_packages_no_hint(self):
        from ai import pricing
        from plans.sale import break_even

        TokenPackage.objects.all().delete()
        with pricing.override_config(mode="legacy", kgs_per_usd=Decimal("87.5")):
            self.assertIsNone(break_even())

    def test_admin_endpoint(self):
        users = get_user_model().objects
        staff = users.create_user(email="staff@example.com", password="x", is_staff=True)
        client = APIClient()
        client.force_authenticate(staff)
        # Курс — без похода в сеть: живого курса «нет», берётся запасной.
        with patch("payments.crypto.rates.market_rate", return_value=None):
            r = client.get("/api/manage/packages/sale/")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertIn("break_even", r.data)
        # Ключи — номера пакетов строками (так их видит админка после JSON).
        self.assertEqual(r.data["break_even"]["percent"], min(r.data["break_even"]["by_package"].values()))
        user = users.create_user(email="u@example.com", password="x")
        client.force_authenticate(user)
        self.assertEqual(client.get("/api/manage/packages/sale/").status_code, 403)

    def test_failure_does_not_break_the_page(self):
        users = get_user_model().objects
        staff = users.create_user(email="staff@example.com", password="x", is_staff=True)
        client = APIClient()
        client.force_authenticate(staff)
        with patch("plans.sale.break_even", side_effect=RuntimeError("boom")):
            r = client.get("/api/manage/packages/sale/")
        self.assertEqual((r.status_code, r.data), (200, {"break_even": None}))
