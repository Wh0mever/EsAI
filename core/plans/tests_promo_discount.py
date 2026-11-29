# -*- coding: utf-8 -*-
"""Промокод-ссылка со скидкой на покупку (PromoCode.kind=discount).

Скидка выдаётся строкой ExitDiscountOffer(source=promo) и дальше идёт тем же
путём, что скидка «при уходе»: цена ниже при оплате в сомах, погашение после
оплаты, одна скидочная покупка на человека.
"""
from datetime import timedelta
from decimal import Decimal
from unittest.mock import MagicMock, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from payments.models import Payment
from payments.views import _mark_exit_discount_redeemed
from plans.models import ExitDiscountOffer, PromoActivation, PromoCode, TokenPackage
from users.models import NotificationDelivery
from users.services import activate_promo, maybe_activate_promo_on_signup

TEST_CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                           "LOCATION": "plans-promo-discount-tests"}}
User = get_user_model()


def _fp_ok(*args, **kwargs):
    resp = MagicMock(status_code=200)
    order_id = (kwargs.get("data") or {}).get("pg_order_id")
    resp.json.return_value = {"pg_status": "ok", "pg_redirect_url": f"https://pay.example/{order_id}"}
    return resp


@override_settings(CACHES=TEST_CACHES, FREEDOM_PAY_MERCHANT_ID="m1", FREEDOM_PAY_TOKEN="secret",
                   FREEDOM_PAY_INIT_PAYMENT_URL="https://fp.example/init_payment.php",
                   SITE_BASE_URL="https://esai.kg")
class PromoDiscountTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = User.objects.create_user(email="new@example.com", password="x")
        self.pkg = TokenPackage.objects.create(name="Старт", tokens=250, price=Decimal("299"))
        self.promo = PromoCode.objects.create(code="REG15", kind="discount", bonus_credits=0,
                                              discount_percent=15, discount_days=7,
                                              new_users_only=True, max_activations=2)
        self.client = APIClient()
        self.client.force_authenticate(self.user)

    # --- админка ---
    def test_admin_creates_discount_promo_with_link(self):
        staff = User.objects.create_user(email="staff@example.com", password="x", is_staff=True)
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(staff)}")
        r = api.post("/api/manage/promo-codes/", {"code": "black20", "kind": "discount",
                                                  "discount_percent": 20, "discount_days": 3,
                                                  "max_activations": 100, "new_users_only": True}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(r.data["code"], "BLACK20")
        self.assertEqual(r.data["bonus_credits"], 0)
        self.assertEqual(r.data["link"], "https://esai.kg/auth/signin?promo=BLACK20")
        bad = api.post("/api/manage/promo-codes/", {"code": "nope", "kind": "discount"}, format="json")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("discount_percent", str(bad.data))
        old = api.post("/api/manage/promo-codes/", {"code": "credits50", "bonus_credits": 50}, format="json")
        self.assertEqual(old.status_code, 201, old.content)  # кредиты — как раньше
        self.assertEqual(old.data["kind"], "credits")

    # --- активация ---
    def test_activation_grants_discount_not_credits(self):
        before = self.user.token_balance
        ok, msg, credited = activate_promo(self.user, "reg15")
        self.assertTrue(ok, msg)
        self.assertEqual(credited, 0)
        self.user.refresh_from_db()
        self.assertEqual(self.user.token_balance, before)
        offer = ExitDiscountOffer.objects.get(user=self.user)
        self.assertEqual((offer.source, offer.promo_id, offer.percent), ("promo", self.promo.pk, 15))
        self.assertAlmostEqual((offer.expires_at - timezone.now()).total_seconds(), 7 * 86400, delta=60)
        self.assertEqual(PromoActivation.objects.get(user=self.user).credited, 0)
        self.promo.refresh_from_db()
        self.assertEqual(self.promo.used_count, 1)
        self.assertTrue(NotificationDelivery.objects.filter(recipient=self.user,
                                                            notification__title__contains="15%").exists())

    def test_signup_cookie_activates_discount(self):
        request = MagicMock()
        request.COOKIES = {"esai_promo": "REG15"}
        maybe_activate_promo_on_signup(request, self.user)
        self.assertTrue(ExitDiscountOffer.objects.filter(user=self.user, source="promo").exists())

    def test_status_shows_promo_discount(self):
        activate_promo(self.user, "REG15")
        r = self.client.get("/api/plans/exit-discount/status/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.data["active"]["percent"], 15)
        self.assertEqual(r.data["active"]["source"], "promo")
        self.assertEqual(r.data["active"]["code"], "REG15")
        self.assertFalse(r.data["eligible_for_popup"])  # попап «при уходе» поверх не предлагаем

    # --- деньги ---
    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_purchase_is_discounted_and_redeemed_once(self, post):
        activate_promo(self.user, "REG15")
        r = self.client.post("/api/plans/purchase/", {"package_id": self.pkg.id}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(r.data["amount"], "254.15")  # 299 − 15 %
        pay = Payment.objects.get(order_id=r.data["order_id"])
        self.assertEqual(pay.request["exit_discount"]["source"], "promo")
        self.assertEqual(pay.request["exit_discount"]["promo_code"], "REG15")
        pay.success = True
        pay.save(update_fields=["success"])
        _mark_exit_discount_redeemed(pay)
        offer = ExitDiscountOffer.objects.get(user=self.user)
        self.assertIsNotNone(offer.redeemed_at)
        # Вторая покупка — полная цена: скидка одна.
        r2 = self.client.post("/api/plans/purchase/", {"package_id": self.pkg.id}, format="json")
        self.assertEqual(r2.data["amount"], "299.00")

    def test_second_discount_code_after_redeem_is_refused_and_not_spent(self):
        activate_promo(self.user, "REG15")
        ExitDiscountOffer.objects.filter(user=self.user).update(redeemed_at=timezone.now())
        other = PromoCode.objects.create(code="AGAIN10", kind="discount", bonus_credits=0,
                                         discount_percent=10, discount_days=3)
        ok, msg, _ = activate_promo(self.user, "AGAIN10")
        self.assertFalse(ok)
        self.assertIn("уже использовали", msg)
        other.refresh_from_db()
        self.assertEqual(other.used_count, 0)
        self.assertFalse(PromoActivation.objects.filter(promo=other).exists())

    @patch("plans.views.requests.post", side_effect=_fp_ok)
    def test_expired_discount_pays_full(self, post):
        activate_promo(self.user, "REG15")
        ExitDiscountOffer.objects.filter(user=self.user).update(expires_at=timezone.now() - timedelta(minutes=1))
        r = self.client.post("/api/plans/purchase/", {"package_id": self.pkg.id}, format="json")
        self.assertEqual(r.data["amount"], "299.00")

    # --- ограничения кода ---
    def test_limits_new_users_and_max_activations(self):
        paid = User.objects.create_user(email="paid@example.com", password="x", is_paid=True)
        ok, msg, _ = activate_promo(paid, "REG15")
        self.assertFalse(ok)
        self.assertIn("новым", msg)
        for i in range(2):
            u = User.objects.create_user(email=f"u{i}@example.com", password="x")
            self.assertTrue(activate_promo(u, "REG15")[0])
        late = User.objects.create_user(email="late@example.com", password="x")
        ok, msg, _ = activate_promo(late, "REG15")
        self.assertFalse(ok)
        self.assertIn("Лимит", msg)

    def test_exit_funnel_stats_ignore_promo(self):
        staff = User.objects.create_user(email="staff2@example.com", password="x", is_staff=True)
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(staff)}")
        activate_promo(self.user, "REG15")
        r = api.get("/api/manage/exit-discount/stats/")
        self.assertEqual((r.data["shown"], r.data["claimed"]), (0, 0))

    # --- баннер на странице входа ---
    def test_public_promo_info(self):
        anon = APIClient()
        r = anon.get("/api/users/promo/info/", {"code": "reg15"})
        self.assertEqual(r.data, {"valid": True, "kind": "discount", "code": "REG15", "percent": 15,
                                  "days": 7, "new_users_only": True})
        self.assertEqual(anon.get("/api/users/promo/info/", {"code": "nope"}).data, {"valid": False})
        self.promo.expires_at = timezone.now() - timedelta(days=1)
        self.promo.save(update_fields=["expires_at"])
        self.assertEqual(anon.get("/api/users/promo/info/", {"code": "REG15"}).data, {"valid": False})
