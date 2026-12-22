# -*- coding: utf-8 -*-
"""Часовой бюджет писем: коды входа важнее рассылок (22.12.2026)."""
import smtplib
from datetime import timedelta
from unittest import mock

from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from mails import broadcast as bc
from mails import budget
from mails.models import AutoMailing, Broadcast, BroadcastRecipient, MailSendLog
from mails.sender import send_template_email
from users.models import UserQuestions

User = get_user_model()
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "mail-budget"}}
LOCMEM = "django.core.mail.backends.locmem.EmailBackend"
QUOTA = smtplib.SMTPDataError(554, b"5.7.0 Your message could not be sent. The limit on the number "
                                   b"of allowed outgoing messages was exceeded. Try again later.")


def sent(n, *, minutes_ago=5, kind="info"):
    for _ in range(n):
        row = MailSendLog.objects.create(kind=kind, outcome="sent")
        MailSendLog.objects.filter(pk=row.pk).update(created_at=timezone.now() - timedelta(minutes=minutes_ago))


@override_settings(CACHES=CACHES, EMAIL_BACKEND="mails.backend.BudgetEmailBackend", MAIL_TRANSPORT_BACKEND=LOCMEM,
                   MAIL_HOURLY_LIMIT=5, MAIL_BROADCAST_PER_MINUTE=20, MAIL_BROADCAST_PER_DAY=3000)
class MailBudgetTests(TestCase):
    def setUp(self):
        cache.clear()
        self.boss = User.objects.create_user(email="boss@esai.kg", password="x-12345678",
                                             is_staff=True, is_superuser=True)
        self.staff = User.objects.create_user(email="staff@esai.kg", password="x-12345678", is_staff=True)

    def _api(self, user):
        api = APIClient()
        api.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(user)}")
        return api

    def _running(self, n, **extra):
        b = Broadcast.objects.create(channels=["email"], subject="Новости", body="Текст", status="sending",
                                     started_at=timezone.now(), **extra)
        BroadcastRecipient.objects.bulk_create(
            [BroadcastRecipient(broadcast=b, channel="email", email=f"u{i}@example.com") for i in range(n)])
        return b

    # --- счёт ---
    def test_every_letter_is_counted(self):
        self.assertTrue(send_template_email("Тема", raw_html="<p>x</p>", recipient_list=["a@b.kg"], kind="code"))
        row = MailSendLog.objects.get()
        self.assertEqual((row.kind, row.outcome), ("code", "sent"))
        self.assertEqual(len(mail.outbox), 1)
        # Письмо из любого другого места сайта тоже в счёте — учёт стоит на уровне бэкенда.
        mail.EmailMessage("Тема", "текст", to=["c@d.kg"]).send()
        self.assertEqual(budget.sent_last_hour(), 2)

    def test_refusal_is_recorded_and_raised(self):
        with mock.patch(f"{LOCMEM}.send_messages", side_effect=QUOTA):
            with self.assertRaises(smtplib.SMTPDataError):
                send_template_email("Код", raw_html="x", recipient_list=["a@b.kg"], kind="code")
        self.assertEqual(MailSendLog.objects.get().outcome, "quota")
        self.assertEqual(budget.sent_last_hour(), 0)

    def test_window_slides(self):
        sent(5, minutes_ago=61)
        self.assertEqual(budget.sent_last_hour(), 0)
        sent(1, minutes_ago=59)
        self.assertEqual(budget.sent_last_hour(), 1)

    # --- важность ---
    def test_priorities_at_five_per_hour(self):
        self.assertEqual((budget.bulk_reserve(), budget.bulk_per_hour()), (4, 1))
        self.assertEqual([budget.left(k) for k in ("bulk", "info", "contact", "code")], [1, 1, 2, 5])
        sent(1)
        self.assertFalse(budget.allows("bulk"))
        self.assertFalse(budget.allows("info"))
        self.assertTrue(budget.allows("contact"))
        sent(1)
        # Обращений с открытой формы может быть сколько угодно — три места в часе всё равно за кодами.
        self.assertFalse(budget.allows("contact"))
        self.assertTrue(budget.allows("code"))
        sent(4)
        self.assertTrue(budget.allows("code"))  # код пробуем всегда: последнее слово за хостингом

    def test_mistyped_address_is_not_a_mail_outage(self):
        """Адрес с опечаткой не ушёл не по вине почты; и в журнале его не остаётся."""
        refused = smtplib.SMTPRecipientsRefused({"ivan@gmial.con": (550, b"no such user ivan@gmial.con")})
        for exc, outcome in ((refused, "rejected"), (ValueError("bad"), "rejected"),
                             (smtplib.SMTPServerDisconnected("closed"), "error")):
            with mock.patch("django.core.mail.backends.locmem.EmailBackend.send_messages", side_effect=exc):
                with self.assertRaises(type(exc)):
                    send_template_email("Код", raw_html="x", recipient_list=["a@b.kg"], kind="code")
            row = MailSendLog.objects.order_by("-id").first()
            self.assertEqual(row.outcome, outcome)
            self.assertNotIn("@", row.error)
        self.assertEqual(budget.snapshot()["codes_refused_24h"], 1)

    def test_raised_limit_opens_mailings(self):
        with override_settings(MAIL_HOURLY_LIMIT=150):
            self.assertEqual((budget.bulk_reserve(), budget.bulk_per_hour()), (30, 120))

    def test_low_priority_letter_is_skipped_not_sent(self):
        sent(2)
        self.assertFalse(send_template_email("Баланс", raw_html="x", recipient_list=["a@b.kg"], kind="info"))
        self.assertEqual(len(mail.outbox), 0)

    def test_wait_is_until_a_slot_frees(self):
        sent(1, minutes_ago=20)
        self.assertAlmostEqual(budget.wait_seconds("bulk"), 40 * 60 + 5, delta=10)
        self.assertEqual(budget.wait_seconds("code"), 60)

    # --- рассылка ---
    @mock.patch("mails.broadcast._queue_tick")
    def test_mailing_sends_one_and_waits_for_the_next_hour(self, queue):
        b = self._running(3)
        self.assertEqual(bc.tick(b.pk), "continue")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(MailSendLog.objects.get().kind, "bulk")
        self.assertEqual(bc.tick(b.pk), "continue")
        self.assertEqual(len(mail.outbox), 1)
        b.refresh_from_db()
        self.assertIn("для кодов входа", b.last_error)
        self.assertGreater(queue.call_args.args[1], 50 * 60)
        self.assertEqual(b.recipients.filter(status="pending").count(), 2)

    @mock.patch("mails.broadcast._queue_tick")
    def test_code_sent_mid_batch_stops_the_batch(self, queue):
        with override_settings(MAIL_HOURLY_LIMIT=8):  # рассылкам — 4
            b = self._running(4)
            real = bc.build_message

            def build(*args, **kwargs):
                sent(1, kind="code", minutes_ago=0)
                return real(*args, **kwargs)

            with mock.patch("mails.broadcast.build_message", side_effect=build):
                bc.tick(b.pk)
        self.assertEqual(len(mail.outbox), 2)  # 2 письма + 2 кода = 4, дальше место только кодам

    @mock.patch("mails.broadcast._queue_tick")
    def test_two_mailings_waking_together_take_one_place(self, queue):
        """22.12.2026, 15:17: две рассылки проснулись в одну секунду и заняли два места вместо одного."""
        first, second = self._running(2), self._running(2)
        real = bc.build_message

        def build(b, *args, **kwargs):
            if b.pk == first.pk:  # первая ещё отправляет, а второй воркер уже взялся за вторую
                self.assertEqual(bc.tick(second.pk), "continue")
                self.assertEqual(queue.call_args.args, (second.pk, bc.TICK_SECONDS))
            return real(b, *args, **kwargs)

        with mock.patch("mails.broadcast.build_message", side_effect=build):
            self.assertEqual(bc.tick(first.pk), "continue")
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(second.recipients.filter(status="pending").count(), 2)
        # Через минуту вторая видит занятый час и ждёт следующего, а не шлёт вдогонку.
        self.assertEqual(bc.tick(second.pk), "continue")
        self.assertEqual(len(mail.outbox), 1)
        self.assertGreater(queue.call_args.args[1], 50 * 60)

    @mock.patch("mails.broadcast._queue_tick")
    def test_failed_batch_frees_the_place_for_other_mailings(self, queue):
        first, second = self._running(1), self._running(1)
        with mock.patch("mails.broadcast.build_message", side_effect=smtplib.SMTPServerDisconnected("обрыв")):
            bc.tick(first.pk)
        self.assertIsNone(cache.get(bc.EMAIL_LOCK))
        self.assertEqual(bc.tick(second.pk), "done")
        self.assertEqual(len(mail.outbox), 1)

    @mock.patch("mails.broadcast._queue_tick")
    def test_stale_auto_reminder_is_skipped(self, queue):
        cfg = AutoMailing.objects.create(kind=AutoMailing.KIND_IDLE_NEWCOMER, is_enabled=True)
        b = self._running(3, automation=cfg)
        Broadcast.objects.filter(pk=b.pk).update(started_at=timezone.now() - timedelta(hours=49))
        self.assertEqual(bc.tick(b.pk), "done")
        self.assertEqual(b.recipients.filter(status="skipped").count(), 3)
        self.assertEqual(len(mail.outbox), 0)
        # Обычную рассылку человек запустил сам — она ждёт сколько нужно.
        manual = self._running(2)
        Broadcast.objects.filter(pk=manual.pk).update(started_at=timezone.now() - timedelta(hours=49))
        self.assertEqual(bc.tick(manual.pk), "continue")
        self.assertEqual(manual.recipients.filter(status="skipped").count(), 0)

    def test_eta_is_honest(self):
        self.assertEqual(bc.eta_minutes(0), 0)
        self.assertEqual(bc.eta_minutes(1), 1)
        self.assertEqual(bc.eta_minutes(25), 24 * 60)
        with override_settings(MAIL_HOURLY_LIMIT=3):
            self.assertIsNone(bc.eta_minutes(5))

    # --- админка ---
    def test_limit_is_changed_from_admin_by_superuser_only(self):
        self.assertEqual(self._api(self.staff).patch("/api/manage/mailing/limits/", {"hourly_limit": 150},
                                                     format="json").status_code, 403)
        for bad in (0, -1, "x", True, None):
            r = self._api(self.boss).patch("/api/manage/mailing/limits/", {"hourly_limit": bad}, format="json")
            self.assertEqual(r.status_code, 400, bad)
        r = self._api(self.boss).patch("/api/manage/mailing/limits/", {"hourly_limit": 150}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual((r.json()["hourly_limit"], r.json()["bulk_per_hour"]), (150, 120))
        self.assertEqual(budget.hourly_limit(), 150)

    def test_snapshot_shows_the_real_limit(self):
        sent(5, minutes_ago=10)
        MailSendLog.objects.create(kind="code", outcome="quota")
        snap = budget.snapshot()
        self.assertEqual(snap["accepted_before_refusal"], 5)
        self.assertEqual(snap["codes_refused_24h"], 1)
        self.assertEqual(snap["sent_60m"], 5)

    # --- вход и обращение ---
    def test_login_code_goes_out_even_when_the_hour_is_full(self):
        sent(9)
        r = APIClient().post("/api/users/signin/", {"email": "new@example.com"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(MailSendLog.objects.filter(kind="code", outcome="sent").count(), 1)

    def test_login_refusal_has_a_code_for_translation(self):
        with mock.patch(f"{LOCMEM}.send_messages", side_effect=QUOTA):
            r = APIClient().post("/api/users/signin/", {"email": "new@example.com"}, format="json")
        self.assertEqual(r.json()["error_code"], "mail_limit")
        self.assertTrue(bc.quota_paused())

    def test_contact_form_is_delivered_later_not_lost(self):
        from celery.exceptions import Retry

        from users.tasks import notify_question

        q = UserQuestions.objects.create(email="q@example.com", name="Имя\nBcc: x@y.z", question="<b>Привет</b>")
        sent(4)
        with mock.patch.object(notify_question, "retry", side_effect=Retry()) as retry:
            with self.assertRaises(Retry):
                notify_question(q.pk)
        retry.assert_called_once_with(countdown=900)
        MailSendLog.objects.all().delete()
        self.assertEqual(notify_question(q.pk), "sent")
        self.assertNotIn("\n", mail.outbox[0].subject)
        self.assertIn("&lt;b&gt;", mail.outbox[0].alternatives[0][0])

    @mock.patch("mails.broadcast._queue_tick")
    def test_pushes_do_not_wait_for_the_mail_hour(self, queue):
        sent(5)
        b = Broadcast.objects.create(name="x", subject="s", body="b", channels=["email", "push"], status="sending",
                                     started_at=timezone.now())
        for i in range(5):
            user = User.objects.create_user(email=f"p{i}@example.com")
            for channel in ("email", "push"):
                BroadcastRecipient.objects.create(broadcast=b, user=user, channel=channel, email=user.email)
        with mock.patch("users.webpush.notify_user", return_value={"sent": 1}), \
                mock.patch("mails.broadcast.PUSH_PER_TICK", 3):
            bc._tick(b.pk)
            self.assertLessEqual(queue.call_args.args[1], bc.TICK_SECONDS)
            bc._tick(b.pk)  # пуши кончились — ждём почту
        self.assertFalse(b.recipients.filter(channel="push", status="pending").exists())
        self.assertGreater(queue.call_args.args[1], 30 * 60)
