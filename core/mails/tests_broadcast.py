"""Рассылки из новой админки: аудитория, запуск, порции писем с лимитами, отписка, права."""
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
from mails.models import Broadcast, BroadcastRecipient, MailUnsubscribe
from users.models import NotificationDelivery, WebPushSubscription

User = get_user_model()
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "bc-tests"}}


@override_settings(CACHES=CACHES, SITE_BASE_URL="https://esai.kg",
                   MAIL_BROADCAST_PER_MINUTE=2, MAIL_BROADCAST_PER_DAY=100, MAIL_HOURLY_LIMIT=1000)
class BroadcastTests(TestCase):
    def setUp(self):
        cache.clear()
        self.boss = User.objects.create_user(email="boss@esai.kg", password="x-12345678",
                                             is_staff=True, is_superuser=True)
        self.staff = User.objects.create_user(email="staff@esai.kg", password="x-12345678", is_staff=True)
        self.a = User.objects.create_user(email="A@gmail.com")
        self.b = User.objects.create_user(email="b@mail.ru")
        self.tg = User.objects.create_user(email="tg_42@social.esai.local")
        self.off = User.objects.create_user(email="off@gmail.com", is_active=False)
        self.gone = User.objects.create_user(email="gone@gmail.com")
        MailUnsubscribe.objects.create(email="gone@gmail.com")
        self.b.first_paid_at = timezone.now()
        self.b.save(update_fields=["first_paid_at"])
        WebPushSubscription.objects.create(user=self.a, endpoint="https://push/1", p256dh="k", auth="a")
        self.boss_api = APIClient()
        self.boss_api.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.boss)}")
        self.staff_api = APIClient()
        self.staff_api.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.staff)}")

    def _draft(self, **extra):
        data = {"name": "Новости", "subject": "Новая модель в EsAI", "body": "Привет!\n\nСмотрите https://esai.kg/creative",
                "channels": ["email", "site", "push"], "audience": {"kind": "all"},
                "button_text": "Открыть", "button_url": "/creative", **extra}
        r = self.staff_api.post("/api/manage/mailing/", data, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        return Broadcast.objects.get(pk=r.json()["id"])

    # --- аудитория ---
    def test_audience_counts_skip_placeholder_unsubscribed_inactive(self):
        r = self.staff_api.post("/api/manage/mailing/audience/", {"audience": {"kind": "all"}}, format="json")
        self.assertEqual(r.status_code, 200)
        c = r.json()
        # активные: boss, staff, a, b, tg, gone = 6; письма: без заглушки tg и отписавшегося gone
        self.assertEqual(c["site"], 6)
        self.assertEqual(c["email"], 4)
        self.assertEqual(c["push"], 1)
        paid = bc.audience_counts({"kind": "paid"})
        self.assertEqual((paid["site"], paid["email"]), (1, 1))
        listed = bc.audience_counts({"kind": "list", "list": f"a@gmail.com, {self.tg.pk}; nobody@x.y"})
        self.assertEqual((listed["site"], listed["email"]), (2, 1))

    def test_idle_audience_is_recent_people_who_created_nothing(self):
        from plans.models import TokenTransaction

        # a уже создавал (списание за генерацию) — не «ничего не создал».
        TokenTransaction.objects.create(user=self.a, delta=-5, balance_after=0, reason="image")
        # b только перевёл кредиты — это не создание, b остаётся в списке.
        TokenTransaction.objects.create(user=self.b, delta=-3, balance_after=2, reason="transfer_out")
        # staff зарегистрировался 40 дней назад — за пределами N = 30.
        User.objects.filter(pk=self.staff.pk).update(date_joined=timezone.now() - timedelta(days=40))
        c = bc.audience_counts({"kind": "idle", "days": 30})
        # активные за 30 дней без списаний: boss, b, tg, gone; письма — без заглушки tg и отписавшегося gone
        self.assertEqual((c["site"], c["email"]), (4, 2))
        with self.assertRaises(bc.BroadcastError):
            bc.clean_audience({"kind": "idle"})
        r = self.staff_api.post("/api/manage/mailing/audience/", {"audience": {"kind": "idle", "days": 30}}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.json()["site"], 4)

    def test_content_validation(self):
        b = self._draft()
        self.assertEqual(b.button_url, "https://esai.kg/creative")
        r = self.staff_api.patch(f"/api/manage/mailing/{b.pk}/", {"button_url": "javascript:alert(1)"}, format="json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(r.json()["error"], "button_url")

    # --- права ---
    def test_only_superuser_can_start(self):
        b = self._draft()
        r = self.staff_api.post(f"/api/manage/mailing/{b.pk}/start/")
        self.assertEqual(r.status_code, 403)
        b.refresh_from_db()
        self.assertEqual(b.status, Broadcast.Status.DRAFT)

    # --- запуск и порции ---
    @mock.patch("mails.broadcast._queue_tick")
    def test_start_freezes_recipients_and_ticks_respect_rate(self, queue):
        b = self._draft()
        with self.captureOnCommitCallbacks(execute=True):
            r = self.boss_api.post(f"/api/manage/mailing/{b.pk}/start/")
        self.assertEqual(r.status_code, 200, r.content)
        b.refresh_from_db()
        self.assertEqual(b.status, Broadcast.Status.SENDING)
        self.assertEqual(b.recipients.filter(channel="email").count(), 4)
        self.assertEqual(b.recipients.filter(channel="push").count(), 1)
        self.assertEqual(NotificationDelivery.objects.filter(notification=b.notification).count(), 6)
        queue.assert_called_with(b.pk, 0)

        with mock.patch("users.webpush.notify_user", return_value={"sent": 1, "expired": 0, "error": 0}):
            self.assertEqual(bc.tick(b.pk), "continue")
        self.assertEqual(len(mail.outbox), 2)  # лимит 2 в минуту
        msg = mail.outbox[0]
        self.assertIn("List-Unsubscribe", msg.extra_headers)
        self.assertEqual(msg.extra_headers["List-Unsubscribe-Post"], "List-Unsubscribe=One-Click")
        html = msg.alternatives[0][0]
        self.assertIn("/api/mails/unsubscribe/", html)
        self.assertIn("https://esai.kg/creative", html)
        self.assertNotIn("social.esai.local", " ".join(m.to[0] for m in mail.outbox))
        self.assertEqual(b.recipients.get(channel="push").status, "sent")

        self.assertEqual(bc.tick(b.pk), "done")
        b.refresh_from_db()
        self.assertEqual(b.status, Broadcast.Status.DONE)
        self.assertEqual(len(mail.outbox), 4)
        self.assertEqual(sorted(m.to[0] for m in mail.outbox), ["a@gmail.com", "b@mail.ru", "boss@esai.kg", "staff@esai.kg"])

    @mock.patch("mails.broadcast._queue_tick")
    @override_settings(MAIL_BROADCAST_PER_DAY=1)
    def test_daily_cap(self, queue):
        b = self._draft(channels=["email"])
        bc.start(b, self.boss)
        bc.tick(b.pk)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(bc.tick(b.pk), "continue")
        self.assertEqual(len(mail.outbox), 1)  # сутки заняты — ждём
        queue.assert_called_with(b.pk, 15 * 60)

    @mock.patch("mails.broadcast._queue_tick")
    def test_temporary_smtp_refusal_keeps_recipient_pending(self, queue):
        b = self._draft(channels=["email"])
        bc.start(b, self.boss)
        err = smtplib.SMTPDataError(451, b"Greylisted, please try again")
        with mock.patch("django.core.mail.backends.locmem.EmailBackend.send_messages", side_effect=err):
            self.assertEqual(bc.tick(b.pk), "continue")
        self.assertEqual(b.recipients.filter(status="pending").count(), 4)
        queue.assert_called_with(b.pk, 10 * 60)

    @mock.patch("mails.broadcast._queue_tick")
    def test_hosting_quota_554_keeps_everyone_pending_and_pauses_all_mailings(self, queue):
        # satcom отвечает на лимит кодом 554 — раньше это сжигало всю очередь в «failed».
        from django.core.cache import cache

        cache.delete(bc.QUOTA_CACHE_KEY)
        b = self._draft(channels=["email"])
        bc.start(b, self.boss)
        err = smtplib.SMTPDataError(554, b"5.7.0 Your message could not be sent. The limit on the number "
                                         b"of allowed outgoing messages was exceeded. Try again later.")
        with mock.patch("django.core.mail.backends.locmem.EmailBackend.send_messages", side_effect=err) as send:
            self.assertEqual(bc.tick(b.pk), "continue")
            self.assertEqual(send.call_count, 1)  # после первого отказа дальше не долбим
        self.assertEqual(b.recipients.filter(status="failed").count(), 0)
        self.assertEqual(b.recipients.filter(status="pending").count(), 4)
        queue.assert_called_with(b.pk, bc.QUOTA_PAUSE_MINUTES * 60)
        self.assertTrue(bc.quota_paused())
        # Пока пауза — следующая порция даже не пробует слать.
        with mock.patch("django.core.mail.backends.locmem.EmailBackend.send_messages") as send:
            self.assertEqual(bc.tick(b.pk), "continue")
            send.assert_not_called()
        cache.delete(bc.QUOTA_CACHE_KEY)
        bc.tick(b.pk)
        self.assertGreaterEqual(len(mail.outbox), 1)  # пауза кончилась — письма пошли
        self.assertEqual(b.recipients.filter(status="failed").count(), 0)

    def test_quota_error_is_recognised_by_text_not_code(self):
        self.assertTrue(bc.is_quota_error(smtplib.SMTPDataError(
            554, b"The limit on the number of allowed outgoing messages was exceeded")))
        self.assertTrue(bc.is_quota_error(smtplib.SMTPDataError(451, b"Ratelimit exceeded")))
        self.assertFalse(bc.is_quota_error(smtplib.SMTPRecipientsRefused({"x@y.z": (550, b"No such user")})))

    def test_full_mailbox_of_a_recipient_is_not_our_limit(self):
        # Иначе адрес с переполненным ящиком оставался бы в очереди и останавливал рассылки вечно.
        for text in (b"5.2.2 Mailbox is over quota", b"4.2.2 The recipient's mailbox is full, rate limit",
                     b"Recipient over quota", b"552 mailbox quota exceeded"):
            self.assertFalse(bc.is_quota_error(smtplib.SMTPDataError(552, text)), text)
        for text in (b"Outgoing message quota exceeded", b"Hourly sending limit reached",
                     b"too many messages, slow down"):
            self.assertTrue(bc.is_quota_error(smtplib.SMTPDataError(554, text)), text)

    @mock.patch("mails.broadcast._queue_tick")
    def test_cancel_stops_sending(self, queue):
        b = self._draft(channels=["email"])
        bc.start(b, self.boss)
        r = self.staff_api.post(f"/api/manage/mailing/{b.pk}/cancel/")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(bc.tick(b.pk), "stopped")
        self.assertEqual(len(mail.outbox), 0)
        self.assertEqual(b.recipients.filter(status="skipped").count(), 4)

    @mock.patch("mails.broadcast._queue_tick")
    def test_each_button_writes_one_journal_row(self, queue):
        from audit.models import AdminActionLog

        b = self._draft(channels=["email"])
        steps = (
            (self.boss_api, "start", "broadcast.start", self.boss),
            (self.boss_api, "resume", "broadcast.resume", self.boss),
            (self.staff_api, "cancel", "broadcast.cancel", self.staff),
        )
        for api, button, action, actor in steps:
            with self.subTest(button=button):
                before = AdminActionLog.objects.count()
                r = api.post(f"/api/manage/mailing/{b.pk}/{button}/")
                self.assertEqual(r.status_code, 200, r.content)
                rows = list(AdminActionLog.objects.order_by("pk")[before:])
                self.assertEqual([row.action for row in rows], [action])
                self.assertEqual(rows[0].actor_id, actor.pk)
                self.assertEqual(rows[0].target_id, str(b.pk))
        # Повтор отмены — отказ без строки в журнале.
        before = AdminActionLog.objects.count()
        self.assertEqual(self.staff_api.post(f"/api/manage/mailing/{b.pk}/cancel/").status_code, 409)
        self.assertEqual(AdminActionLog.objects.count(), before)

    def test_started_cannot_be_edited_or_deleted(self):
        b = self._draft(channels=["site"])
        bc.start(b, self.boss)
        self.assertEqual(self.staff_api.patch(f"/api/manage/mailing/{b.pk}/", {"subject": "x"}, format="json").status_code, 409)
        self.assertEqual(self.staff_api.delete(f"/api/manage/mailing/{b.pk}/").status_code, 409)
        b.refresh_from_db()
        self.assertEqual(b.status, Broadcast.Status.DONE)  # только сайт — готово сразу

    # --- проба и превью ---
    def test_test_send_and_preview(self):
        b = self._draft(channels=["email", "site"])
        r = self.staff_api.post(f"/api/manage/mailing/{b.pk}/test/", {"email": "me@example.com"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(mail.outbox[0].to, ["me@example.com"])
        self.assertTrue(mail.outbox[0].subject.startswith("[Тест]"))
        self.assertEqual(NotificationDelivery.objects.filter(recipient=self.staff).count(), 1)
        p = self.staff_api.post("/api/manage/mailing/preview/", {"subject": "Привет", "body": "<b>x</b>"}, format="json")
        self.assertEqual(p.status_code, 200)
        self.assertIn("&lt;b&gt;x&lt;/b&gt;", p.json()["html"])  # текст экранируется

    # --- отписка ---
    def test_unsubscribe_link(self):
        token = bc.unsubscribe_token("A@gmail.com")
        url = f"/api/mails/unsubscribe/{token}/"
        g = self.client.get(url)
        self.assertEqual(g.status_code, 200)
        self.assertFalse(MailUnsubscribe.objects.filter(email="a@gmail.com").exists())  # GET ничего не меняет
        p = self.client.post(url)
        self.assertEqual(p.status_code, 200)
        self.assertTrue(MailUnsubscribe.objects.filter(email="a@gmail.com", source="link").exists())
        one = self.client.post(f"/api/mails/unsubscribe/{bc.unsubscribe_token('b@mail.ru')}/",
                               {"List-Unsubscribe": "One-Click"})
        self.assertEqual(one.status_code, 200)
        self.assertTrue(MailUnsubscribe.objects.filter(email="b@mail.ru", source="one-click").exists())
        self.assertEqual(self.client.get("/api/mails/unsubscribe/forged/").status_code, 400)
        self.assertEqual(bc.audience_counts({"kind": "all"})["email"], 2)
