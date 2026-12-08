"""Автонапоминание новичкам (mails/auto.py): кому и когда уходит, один раз, ночная пауза,
каналы и отписка, права и журнал, сводка «что сделали потом»."""
from datetime import timedelta
from unittest import mock

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import mail
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.utils import timezone
from rest_framework.test import APIClient
from rest_framework_simplejwt.tokens import AccessToken

from audit.models import AdminActionLog
from mails import auto
from mails import broadcast as bc
from mails.models import AutoMailing, AutoMailingSent, Broadcast, BroadcastRecipient, MailUnsubscribe
from plans.models import TokenTransaction
from users.models import NotificationDelivery, WebPushSubscription

User = get_user_model()
CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "auto-tests"}}
URL = "/api/manage/mailing/auto/"


@override_settings(CACHES=CACHES, SITE_BASE_URL="https://esai.kg",
                   MAIL_BROADCAST_PER_MINUTE=2, MAIL_BROADCAST_PER_DAY=100)
@mock.patch("mails.broadcast._queue_tick")
class AutoIdleNewcomerTests(TestCase):
    def setUp(self):
        cache.clear()
        # «Сейчас» — сегодня 12:05 по Бишкеку: время, когда напоминание можно слать.
        self.now = timezone.localtime().replace(hour=12, minute=5, second=0, microsecond=0)
        self.boss = User.objects.create_user(email="boss@esai.kg", password="x-12345678",
                                             is_staff=True, is_superuser=True)
        self.staff = User.objects.create_user(email="staff@esai.kg", password="x-12345678", is_staff=True)
        User.objects.filter(pk__in=[self.boss.pk, self.staff.pk]).update(date_joined=self.now - timedelta(hours=30))
        self.fresh = self._user("fresh@gmail.com", hours=30)       # сутки прошли, ничего не создал — получит
        self.maker = self._user("maker@gmail.com", hours=30)       # уже создал картинку — нет
        self.early = self._user("early@gmail.com", hours=5)        # прошло 5 ч — ещё рано
        self.old = self._user("old@gmail.com", hours=24 * 10)      # 10 дней назад — давних не догоняем
        self.tg = self._user("tg_7@social.esai.local", hours=40)   # Telegram: письма нет, на сайт — да
        self.off = self._user("off@gmail.com", hours=30, is_active=False)
        TokenTransaction.objects.create(user=self.maker, delta=-5, balance_after=0, reason="image")
        WebPushSubscription.objects.create(user=self.fresh, endpoint="https://push/1", p256dh="k", auth="a")
        self.cfg = auto.config()
        AutoMailing.objects.filter(pk=self.cfg.pk).update(is_enabled=True)
        self.cfg.refresh_from_db()
        self.boss_api = APIClient()
        self.boss_api.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.boss)}")
        self.staff_api = APIClient()
        self.staff_api.credentials(HTTP_AUTHORIZATION=f"Bearer {AccessToken.for_user(self.staff)}")

    def _user(self, email, *, hours, **extra):
        u = User.objects.create_user(email=email, **extra)
        User.objects.filter(pk=u.pk).update(date_joined=self.now - timedelta(hours=hours))
        return u

    def _run(self, now):
        with self.captureOnCommitCallbacks(execute=True):
            return auto.run(now)

    # --- по умолчанию и ночью — тишина ---
    def test_defaults_are_off_but_ready_to_send(self, queue):
        d = auto._defaults()
        self.assertFalse(d["is_enabled"])
        self.assertEqual(d["delay_hours"], 24)
        self.assertEqual(d["button_url"], "https://esai.kg/studio")
        bc.check_ready(auto._as_broadcast(AutoMailing(**d)))  # текст по умолчанию можно отправлять
        AutoMailing.objects.filter(pk=self.cfg.pk).update(is_enabled=False)
        self.assertEqual(self._run(self.now), {"status": "off"})
        self.assertFalse(Broadcast.objects.exists())
        self.assertFalse(AutoMailingSent.objects.exists())

    def test_night_is_quiet(self, queue):
        for hour, minute in ((21, 5), (23, 59), (3, 0), (9, 59)):
            self.assertEqual(self._run(self.now.replace(hour=hour, minute=minute))["status"], "night")
        self.assertFalse(Broadcast.objects.exists())
        queue.assert_not_called()

    # --- кому и сколько раз ---
    def test_sends_once_to_idle_newcomers_only(self, queue):
        res = self._run(self.now)
        self.assertEqual((res["status"], res["users"]), ("sent", 2))
        self.assertEqual(set(AutoMailingSent.objects.values_list("user_id", flat=True)), {self.fresh.pk, self.tg.pk})
        b = Broadcast.objects.get()
        self.assertEqual(b.automation_id, self.cfg.pk)
        self.assertEqual(b.status, Broadcast.Status.SENDING)
        self.assertEqual(b.site_total, 2)
        self.assertEqual(
            set(BroadcastRecipient.objects.filter(broadcast=b, channel="email").values_list("email", flat=True)),
            {"fresh@gmail.com"})  # у Telegram-заглушки письма нет
        self.assertEqual(BroadcastRecipient.objects.filter(broadcast=b, channel="push").count(), 1)
        self.assertEqual(
            set(NotificationDelivery.objects.filter(notification=b.notification).values_list("recipient_id", flat=True)),
            {self.fresh.pk, self.tg.pk})
        queue.assert_called_once_with(b.pk, 0)
        self.cfg.refresh_from_db()
        self.assertEqual(self.cfg.last_run_at, self.now)

        # Через час никого нового: второй раз то же не уходит.
        self.assertEqual(self._run(self.now + timedelta(hours=1))["status"], "nobody")
        # Назавтра в 10:05 «рано» уже прошли сутки — уходит ему одному.
        res = self._run(self.now + timedelta(hours=22))
        self.assertEqual((res["status"], res["users"]), ("sent", 1))
        self.assertEqual(AutoMailingSent.objects.filter(user=self.early).count(), 1)
        self.assertEqual(Broadcast.objects.count(), 2)

    def test_channels_and_unsubscribe(self, queue):
        AutoMailing.objects.filter(pk=self.cfg.pk).update(channels=["email"])
        MailUnsubscribe.objects.create(email="fresh@gmail.com")
        # Только письмо: fresh отписался, у Telegram-заглушки почты нет — не до кого достучаться,
        # и никого не отмечаем (подпишется на пуш или включат сайт — дойдёт).
        self.assertEqual(self._run(self.now), {"status": "unreachable", "users": 2})
        self.assertFalse(AutoMailingSent.objects.exists())
        self.assertFalse(Broadcast.objects.exists())
        AutoMailing.objects.filter(pk=self.cfg.pk).update(channels=["push"])
        res = self._run(self.now)
        self.assertEqual((res["status"], res["users"], res["push"]), ("sent", 1, 1))
        self.assertEqual(list(AutoMailingSent.objects.values_list("user_id", flat=True)), [self.fresh.pk])

    # --- админка ---
    def test_runs_are_in_the_card_not_in_the_list(self, queue):
        self._run(self.now)
        b = Broadcast.objects.get()
        r = self.staff_api.get("/api/manage/mailing/")
        self.assertEqual(r.status_code, 200)
        self.assertNotIn(b.pk, [x["id"] for x in r.json()["items"]])
        r = self.staff_api.get(URL)
        self.assertEqual(r.status_code, 200, r.content)
        data = r.json()
        self.assertEqual([x["id"] for x in data["runs"]], [b.pk])
        self.assertEqual(data["stats"]["sent_total"], 2)
        self.assertTrue(data["is_enabled"])
        self.assertFalse(data["can_edit"])  # сотрудник видит, но не меняет
        self.assertEqual(data["delay_choices"], [3, 6, 12, 24, 48, 72])

    def test_only_superuser_edits_and_each_change_is_logged(self, queue):
        r = self.staff_api.patch(URL, {"delay_hours": 48}, format="json")
        self.assertEqual(r.status_code, 403)
        self.cfg.refresh_from_db()
        self.assertEqual(self.cfg.delay_hours, 24)

        mark = AdminActionLog.objects.count()
        r = self.boss_api.patch(URL, {"delay_hours": 48, "subject": "Герой ждёт вас"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertTrue(r.json()["can_edit"])
        rows = list(AdminActionLog.objects.order_by("pk")[mark:])
        self.assertEqual([(x.action, x.actor_id, x.target_id) for x in rows],
                         [("broadcast.auto_edit", self.boss.pk, str(self.cfg.pk))])
        self.assertEqual(rows[0].before["delay_hours"], 24)
        self.assertEqual(rows[0].after, {"delay_hours": 48, "subject": "Герой ждёт вас"})
        # То же самое ещё раз — ничего не поменялось, строки нет.
        self.boss_api.patch(URL, {"delay_hours": 48}, format="json")
        self.assertEqual(AdminActionLog.objects.count(), mark + 1)

        for bad, code in (({"delay_hours": 5}, "delay"), ({"delay_hours": "сутки"}, "delay"),
                          ({"is_enabled": "yes"}, "is_enabled"), ({"button_url": "javascript:x"}, "button_url"),
                          ({"is_enabled": True, "body": ""}, "body"), ({"channels": []}, "channels")):
            r = self.boss_api.patch(URL, bad, format="json")
            self.assertEqual((r.status_code, r.json().get("error")), (400, code), bad)
        self.cfg.refresh_from_db()
        self.assertTrue(self.cfg.body)  # неудачная правка ничего не сохранила
        self.assertEqual(self.cfg.channels, ["email", "site", "push"])

        r = self.boss_api.patch(URL, {"is_enabled": False}, format="json")
        self.assertEqual(r.status_code, 200)
        self.assertFalse(r.json()["is_enabled"])
        self.assertEqual(AdminActionLog.objects.filter(action="broadcast.auto_edit").count(), 2)

    def test_send_test_goes_only_to_the_admin(self, queue):
        r = self.boss_api.post(URL + "test/", {"email": "boss@esai.kg"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ["boss@esai.kg"])
        self.assertTrue(mail.outbox[0].subject.startswith("[Тест] "))
        self.assertFalse(AutoMailingSent.objects.exists())
        self.assertFalse(Broadcast.objects.exists())

    # --- сводка ---
    def test_stats_count_what_people_did_after(self, queue):
        self._run(self.now)
        # fresh после напоминания создал картинку, tg — оплатил.
        tx = TokenTransaction.objects.create(user=self.fresh, delta=-5, balance_after=0, reason="image")
        TokenTransaction.objects.filter(pk=tx.pk).update(created_at=self.now + timedelta(hours=1))
        User.objects.filter(pk=self.tg.pk).update(first_paid_at=self.now + timedelta(hours=2))
        s = auto.stats(self.cfg, now=self.now + timedelta(hours=3))
        self.assertEqual((s["sent_total"], s["sent_7d"], s["created_after"], s["paid_after"], s["waiting"]),
                         (2, 2, 1, 1, 0))
        self.assertTrue(s["in_send_hours"])

    def test_task_is_scheduled_hourly(self, queue):
        from mails.tasks import auto_idle_newcomers

        entry = settings.CELERY_BEAT_SCHEDULE["mails:auto_idle_newcomers"]
        self.assertEqual(entry["task"], auto_idle_newcomers.name)
        with mock.patch("mails.auto.run", return_value={"status": "off"}) as run:
            self.assertEqual(auto_idle_newcomers(), {"status": "off"})
        run.assert_called_once_with()
