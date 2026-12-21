# -*- coding: utf-8 -*-
"""Сторож сайта и замок входа в админку (аудит 22.12.2026)."""
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.db import OperationalError, connection
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from adminapi import health, login_guard
from ai.models import GenerationLog, OpenRouterAccount
from mails.models import MailSendLog
from payments.models import Payment
from plans.wallet import credit_tokens

User = get_user_model()
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "health-tests"}}
QUEUES = {"celery", "media", "vstudio"}
GOOD_HOST = {"down": [], "site_code": "200", "api_code": "200", "backup_age_h": 5}


def by_key(report):
    return {r["key"]: r for r in report["checks"]}


@override_settings(CACHES=CACHES, ALERT_USER_IDS="", ALERT_TELEGRAM_CHAT_ID="")
class HealthTests(TestCase):
    def setUp(self):
        cache.clear()
        for name, value in (("_live_queues", QUEUES), ("_queue_length", 0)):
            p = mock.patch.object(health, name, return_value=value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.object(health, "_beat", return_value=("ok", "идут"))
        # CHECKS держит саму функцию — подменяем кортеж целиком.
        p2 = mock.patch.object(health, "CHECKS", tuple(
            (k, t, (lambda: ("ok", "идут")) if k == "beat" else
             (lambda: ("ok", "есть место")) if k == "disk" else f) for k, t, f in health.CHECKS))
        p.start(), p2.start()
        self.addCleanup(p.stop)
        self.addCleanup(p2.stop)

    def _log(self, status, error="", n=1):
        for _ in range(n):
            GenerationLog.objects.create(kind="video", source="studio", status=status, error=error)

    def test_everything_fine(self):
        report = health.collect(GOOD_HOST)
        self.assertEqual(report["level"], "ok", [r for r in report["checks"] if r["level"] != "ok"])

    def test_dead_worker_queue_is_critical(self):
        """Ровно то, что случилось 15–16.12: воркеры лежат, сайт открывается."""
        with mock.patch.object(health, "_live_queues", return_value={"celery"}):
            row = by_key(health.collect(GOOD_HOST))["workers"]
        self.assertEqual(row["level"], "crit")
        self.assertIn("видеостудия", row["text"])

    def test_broken_check_does_not_hide_the_others(self):
        with mock.patch.object(health, "_live_queues", side_effect=OSError("redis://user:secret@host")):
            rows = by_key(health.collect(GOOD_HOST))
        self.assertEqual(rows["workers"]["level"], "warn")
        self.assertNotIn("secret", rows["workers"]["text"])
        self.assertEqual(rows["site"]["level"], "ok")

    def test_refused_photos_are_not_an_outage(self):
        self._log("failed", 'video submit http 400: "input image may contain real person"', 6)
        self._log("failed", "описание отклонено: Запрос слишком абстрактный", 3)
        self.assertEqual(by_key(health.collect(GOOD_HOST))["generations"]["level"], "ok")

    def test_provider_failures_without_success_are_critical(self):
        self._log("failed", "http 500: upstream error", 4)
        self.assertEqual(by_key(health.collect(GOOD_HOST))["generations"]["level"], "crit")
        self._log("delivered", n=5)
        self.assertEqual(by_key(health.collect(GOOD_HOST))["generations"]["level"], "ok")

    def test_provider_out_of_money(self):
        self._log("failed", "http 402: Insufficient credits")
        self._log("delivered", n=9)
        self.assertEqual(by_key(health.collect(GOOD_HOST))["generations"]["level"], "crit")
        OpenRouterAccount.objects.create(title="Основной", api_key="k", is_active=True, balance_usd=1.5)
        self.assertEqual(by_key(health.collect(GOOD_HOST))["money"]["level"], "crit")
        OpenRouterAccount.objects.create(title="Запасной", api_key="k2", auto_switch=True, balance_usd=60)
        self.assertEqual(by_key(health.collect(GOOD_HOST))["money"]["level"], "ok")

    def test_lost_login_codes(self):
        MailSendLog.objects.create(kind="code", outcome="quota")
        self.assertEqual(by_key(health.collect(GOOD_HOST))["mail"]["level"], "warn")
        MailSendLog.objects.create(kind="code", outcome="quota")
        MailSendLog.objects.create(kind="code", outcome="error")
        self.assertEqual(by_key(health.collect(GOOD_HOST))["mail"]["level"], "crit")

    def test_mistyped_addresses_are_not_an_outage(self):
        for _ in range(5):
            MailSendLog.objects.create(kind="code", outcome="rejected")
        self.assertEqual(by_key(health.collect(GOOD_HOST))["mail"]["level"], "ok")

    def test_dead_database_is_critical_and_reported_without_it(self):
        """Подписки лежат в базе: когда лежит она сама, пуш идёт по сохранённым."""
        user = User.objects.create_user(email="d@example.com")
        user.push_subs.create(endpoint="https://push.example/1", p256dh="k", auth="a")
        with override_settings(ALERT_USER_IDS=str(user.pk)):
            health.notify(self._report())  # база жива — подписка запомнилась
            with mock.patch.object(connection, "cursor", side_effect=OperationalError("refused")):
                report = health.collect(GOOD_HOST)
                self.assertEqual(by_key(report)["database"]["level"], "crit")
                self.assertEqual(by_key(report)["credits"]["level"], "warn")
                with mock.patch("pywebpush.webpush") as push:
                    self.assertEqual(health.notify(report), "alerted")
        self.assertEqual(push.call_args.args[0]["endpoint"], "https://push.example/1")
        self.assertIn("База данных", push.call_args.args[1].encode().decode("unicode_escape"))

    def test_paid_but_not_credited(self):
        user = User.objects.create_user(email="p@example.com")
        old = timezone.now() - timedelta(hours=2)
        for order in ("tokpkg-1", "tokpkg-2"):
            p = Payment.objects.create(user=user, amount=490, currency="KGS", order_id=order, success=True,
                                       request={"token_purchase": {"tokens": 500}}, response={})
            Payment.objects.filter(pk=p.pk).update(created_at=old)
        credit_tokens(user, 500, "purchase", meta={"order_id": "tokpkg-1"})
        row = by_key(health.collect(GOOD_HOST))["credits"]
        self.assertEqual(row["level"], "crit")
        self.assertIn("tokpkg-2", row["text"])
        self.assertNotIn("tokpkg-1,", row["text"])
        credit_tokens(user, 500, "purchase", meta={"order_id": "tokpkg-2"})
        self.assertEqual(by_key(health.collect(GOOD_HOST))["credits"]["level"], "ok")

    def test_host_facts(self):
        rows = by_key(health.collect({"down": ["celery_media"], "site_code": "000", "backup_age_h": None}))
        self.assertEqual([rows[k]["level"] for k in ("containers", "site", "backup")], ["crit"] * 3)
        self.assertEqual(by_key(health.collect({**GOOD_HOST, "backup_age_h": 30}))["backup"]["level"], "warn")
        # Главная живая, а сервер (вход, оплата) висит.
        self.assertEqual(by_key(health.collect({**GOOD_HOST, "api_code": "504"}))["api"]["level"], "crit")
        # Docker не ответил — неизвестно, а не «всё лежит».
        self.assertEqual(by_key(health.collect({**GOOD_HOST, "down": None}))["containers"]["level"], "warn")

    def test_silent_watcher_is_not_shown_as_healthy(self):
        health.collect(GOOD_HOST)
        with mock.patch.object(health.timezone, "now", return_value=timezone.now() + timedelta(hours=1)):
            rows = by_key(health.collect())
        self.assertEqual(rows["watch"]["level"], "warn")
        self.assertNotIn("containers", rows)

    # --- оповещение ---
    def _report(self, *crit):
        return {"checks": [{"key": k, "title": k, "level": "crit", "text": "x"} for k in crit]}

    def _notify(self, *crit, crashed=(), sent=1):
        """Проверка: crit — сломано, crashed — проверка сама упала, остальное в порядке."""
        rows = [{"key": k, "title": k, "level": "crit", "text": "x"} for k in crit]
        rows += [{"key": k, "title": k, "level": "warn", "text": "?", "crashed": True} for k in crashed]
        rows += [{"key": k, "title": k, "level": "ok", "text": ""} for k in ("disk", "workers", "site")
                 if k not in crit and k not in crashed]
        with mock.patch.object(health, "send_alert", return_value={"push": sent, "telegram": False}) as send:
            return health.notify({"checks": rows}), send

    def test_alerts_once_then_repeats_and_reports_recovery(self):
        self.assertEqual(self._notify()[0], "quiet")
        self.assertEqual(self._notify("disk")[0], "alerted")
        self.assertEqual(self._notify("disk")[0], "quiet")
        result, send = self._notify("disk", "workers")
        self.assertEqual(result, "alerted")
        self.assertIn("workers", send.call_args.args[1])
        self.assertNotIn("disk", send.call_args.args[1])  # о диске уже сказали
        later = timezone.now() + timedelta(hours=7)
        with mock.patch.object(health.timezone, "now", return_value=later):
            self.assertEqual(self._notify("disk", "workers")[0], "alerted")
        self.assertEqual([self._notify()[0] for _ in range(4)], ["quiet", "quiet", "recovered", "quiet"])
        self.assertEqual(self._notify("disk")[0], "alerted")  # сломалось снова — снова новость

    def test_value_on_the_border_does_not_ring_every_time(self):
        rang = [self._notify(*(["disk"] if i % 2 == 0 else []))[0] for i in range(12)]
        self.assertEqual(rang, ["alerted"] + ["quiet"] * 11)

    def test_crashed_check_is_not_a_recovery(self):
        self._notify("workers")
        self.assertEqual({self._notify(crashed=["workers"])[0] for _ in range(6)}, {"quiet"})

    def test_undelivered_alert_is_tried_again(self):
        self.assertEqual(self._notify("disk", sent=0)[0], "undelivered")
        self.assertEqual(self._notify("disk")[0], "alerted")

    def test_push_goes_only_to_listed_people(self):
        a = User.objects.create_user(email="a@example.com")
        User.objects.create_user(email="b@example.com")
        with override_settings(ALERT_USER_IDS=f"{a.pk}, x,"):
            with mock.patch("users.webpush.notify_user", return_value={"sent": 1}) as push:
                self.assertEqual(health.send_alert("t", "b")["push"], 1)
        self.assertEqual([c.args[0].pk for c in push.call_args_list], [a.pk])

    def test_command_saves_host_and_notifies(self):
        with mock.patch.object(health, "notify", return_value="quiet") as notify:
            call_command("health_check", "--notify", "--host",
                         '{"down":[],"site_code":"200","backup_age_h":3}', stdout=mock.Mock())
        self.assertEqual(notify.call_args.args[0]["level"], "ok")
        self.assertEqual(cache.get(health.HOST_KEY)["backup_age_h"], 3)

    def test_endpoint_is_for_staff(self):
        staff = User.objects.create_user(email="s@esai.kg", is_staff=True)
        self.assertEqual(APIClient().get("/api/manage/health/").status_code, 401)
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(staff)}")
        r = api.get("/api/manage/health/")
        self.assertEqual(r.status_code, 200)
        self.assertIn("checks", r.json())


@override_settings(CACHES=CACHES)
class AdminLoginGuardTests(TestCase):
    def setUp(self):
        cache.clear()
        self.boss = User.objects.create_user(email="boss@esai.kg", password="right-pass-1",
                                             is_staff=True, is_superuser=True)
        p = mock.patch("adminapi.views.AdminLoginAPIView.get_throttles", return_value=[])
        p.start()
        self.addCleanup(p.stop)

    def _try(self, password, ip="1.1.1.1", email="boss@esai.kg"):
        return APIClient().post("/api/manage/login/", {"email": email, "password": password},
                                format="json", HTTP_X_FORWARDED_FOR=ip)

    def test_five_misses_lock_the_pair_but_not_the_owner(self):
        self.assertEqual(self._try("right-pass-1", ip="9.9.9.9").status_code, 200)
        for _ in range(5):
            self.assertEqual(self._try("bad").status_code, 403)
        self.assertEqual(self._try("right-pass-1").status_code, 429)
        self.assertEqual(self._try("right-pass-1", ip="9.9.9.9").status_code, 200)

    def test_many_addresses_lock_the_email_except_known_places(self):
        self.assertEqual(self._try("right-pass-1", ip="9.9.9.9").status_code, 200)
        for i in range(login_guard.EMAIL_FAILS):
            self._try("bad", ip=f"2.2.{i // 200}.{i % 200}")
        self.assertEqual(self._try("right-pass-1", ip="3.3.3.3").status_code, 429)
        self.assertEqual(self._try("right-pass-1", ip="9.9.9.9").status_code, 200)

    def test_empty_password_does_not_reset_the_count(self):
        """Django на пустой пароль ошибку в clean() не бросает — счёт это сбрасывать не должно."""
        for i in range(12):
            self.client.post("/admin/login/", {"username": "boss@esai.kg", "password": "" if i % 4 == 3 else "bad"})
        r = self.client.post("/admin/login/", {"username": "boss@esai.kg", "password": "right-pass-1"})
        self.assertContains(r, "Слишком много неверных попыток")

    def test_wide_letters_share_the_count(self):
        for _ in range(5):
            self.client.post("/admin/login/", {"username": "boss@esai.kg", "password": "bad"})
        r = self.client.post("/admin/login/", {"username": "\uff42oss@esai.kg", "password": "right-pass-1"})
        self.assertContains(r, "Слишком много неверных попыток")

    def test_place_known_from_site_logins_is_not_locked_by_strangers(self):
        from audit.models import EventLog

        EventLog.objects.create(type="login", message="Вход", user=self.boss, meta={"ip": "7.7.7.7"})
        for i in range(login_guard.EMAIL_FAILS):
            self._try("bad", ip=f"2.2.{i // 200}.{i % 200}")
        self.assertEqual(self._try("right-pass-1", ip="3.3.3.3").status_code, 429)
        self.assertEqual(self._try("right-pass-1", ip="7.7.7.7").status_code, 200)

    def test_ipv6_neighbours_are_one_place(self):
        for i in range(5):
            self._try("bad", ip=f"2001:db8:1:1::{i + 1}")
        self.assertEqual(self._try("right-pass-1", ip="2001:db8:1:1::ff").status_code, 429)

    def test_success_clears_the_count(self):
        for _ in range(4):
            self._try("bad")
        self.assertEqual(self._try("right-pass-1").status_code, 200)
        for _ in range(4):
            self.assertEqual(self._try("bad").status_code, 403)
        self.assertEqual(self._try("right-pass-1").status_code, 200)

    def test_django_admin_has_the_same_lock(self):
        login = {"username": "boss@esai.kg", "password": "bad"}
        for _ in range(5):
            self.client.post("/admin/login/", login)
        r = self.client.post("/admin/login/", {**login, "password": "right-pass-1"})
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Слишком много неверных попыток")
        cache.clear()
        r = self.client.post("/admin/login/?next=/admin/", {**login, "password": "right-pass-1"})
        self.assertEqual(r.status_code, 302)


@override_settings(CACHES=CACHES)
class TransferMissTests(TestCase):
    def test_guessing_accounts_is_capped(self):
        cache.clear()
        user = User.objects.create_user(email="u@example.com")
        api = APIClient()
        api.force_authenticate(user)
        url = "/api/users/transfer/"
        for i in range(20):
            self.assertEqual(api.post(url, {"recipient": f"no{i}@x.kg", "amount": 1}, format="json").status_code, 400)
        r = api.post(url, {"recipient": "no@x.kg", "amount": 1}, format="json")
        self.assertEqual((r.status_code, r.json()["error_code"]), (429, "too_many_misses"))
