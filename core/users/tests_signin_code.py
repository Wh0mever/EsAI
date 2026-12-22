# -*- coding: utf-8 -*-
"""Вход кодом с почты: повторное письмо, ответы страницы и само письмо.

- повторное письмо несёт тот же код: подходит код из любого письма;
- замки от перебора пересылка не ослабляет;
- у каждого отказа есть error_code — страница говорит о нём на языке человека;
- код виден в теме письма, в журнал отправок он не попадает;
- один человек не забирает все письма часа: пауза между письмами растёт.
"""
import smtplib
import time
from unittest import mock

from django.core import mail
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from mails.models import MailSendLog
from users import signin_code
from users import views as user_views

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "users-signin-code-tests"}}
LOCMEM = "django.core.mail.backends.locmem.EmailBackend"
QUOTA = smtplib.SMTPDataError(554, b"5.7.0 The limit on the number of allowed outgoing messages was exceeded.")


@override_settings(CACHES=CACHES, TEST_LOGIN_EMAIL="", TEST_LOGIN_CODE="",
                   EMAIL_BACKEND="mails.backend.BudgetEmailBackend", MAIL_TRANSPORT_BACKEND=LOCMEM,
                   SITE_BASE_URL="https://esai.kg")
class SigninCodeTests(TestCase):
    email = "person@example.com"

    def setUp(self):
        cache.clear()
        self.now = time.time()
        clock = mock.patch("time.time", side_effect=lambda: self.now)
        clock.start()
        self.addCleanup(clock.stop)

    def _ask(self, email=None, **extra):
        return APIClient().post("/api/users/signin/", {"email": email or self.email, **extra}, format="json")

    def _enter(self, code, email=None):
        return APIClient().post("/api/users/signin/confirm/",
                                {"email": email or self.email, "code": code}, format="json")

    def _codes(self):
        return [m.subject.split()[0] for m in mail.outbox]

    # --- повторное письмо ---
    def test_second_letter_brings_the_same_code(self):
        r = self._ask()
        self.assertEqual((r.status_code, r.data["retry_after"], r.data["expires_in"]), (200, 60, 600))
        self.now += 61
        self.assertEqual(self._ask().status_code, 200)
        first, second = self._codes()
        self.assertEqual(first, second)
        self.assertEqual(self._enter(first).status_code, 200)

    def test_resend_gives_full_ten_minutes_but_not_forever(self):
        self._ask()
        code = self._codes()[0]
        self.now += 530
        self._ask()
        self.now += 590  # 1120 с от первого письма, 590 с от второго
        self.assertEqual(signin_code.live_code(self.email), code)
        self._ask()  # коду больше девяти минут — в письме уже новый
        self.assertNotEqual(self._codes()[-1], code)
        self.assertEqual(self._enter(code).data["error_code"], "wrong_code")
        self.assertEqual(self._enter(self._codes()[-1]).status_code, 200)

    def test_resend_does_not_add_guesses(self):
        self._ask()
        code = self._codes()[0]
        for left in (4, 3):
            r = self._enter("000000")
            self.assertEqual((r.status_code, r.data["error_code"], r.data["attempts_left"]), (400, "wrong_code", left))
        self.now += 61
        self._ask()
        self.assertEqual(self._codes()[-1], code)
        for left in (2, 1):
            self.assertEqual(self._enter("000000").data["attempts_left"], left)
        r = self._enter("000000")
        self.assertEqual((r.status_code, r.data["error_code"]), (429, "too_many"))
        self.assertEqual(self._enter(code).status_code, 429)

    def test_guess_counter_lives_as_long_as_the_resent_code(self):
        self._ask()
        self._enter("000000")
        self._enter("000000")
        self.now += 530
        self._ask()
        self.now += 100  # старый счётчик уже истёк бы, а код ещё жив
        self.assertEqual(self._enter("000000").data["attempts_left"], 2)

    def test_after_three_misses_the_letter_brings_a_new_code(self):
        self._ask()
        code = self._codes()[0]
        for _ in range(3):
            self._enter("000000")
        self.now += 61
        self._ask()
        fresh = self._codes()[-1]
        self.assertNotEqual(fresh, code)
        self.assertEqual(self._enter("000000").data["attempts_left"], 4)  # счёт с чистого листа
        self.assertEqual(self._enter(fresh).status_code, 200)

    def test_dead_code_is_replaced(self):
        self._ask()
        for _ in range(5):
            self._enter("000000")
        self.now += 61
        self._ask()
        self.assertEqual(self._enter(self._codes()[-1]).status_code, 200)

    def test_used_code_does_not_come_back_from_a_letter_in_flight(self):
        self._ask()
        code = self._codes()[0]
        self.now += 61

        def slow_mail(**kwargs):
            self.assertEqual(self._enter(code).status_code, 200)  # вошли, пока письмо отправлялось
            return True

        with mock.patch.object(user_views, "send_template_email", side_effect=slow_mail):
            self.assertEqual(self._ask().status_code, 200)
        self.assertEqual(signin_code.live_code(self.email), "")
        self.assertEqual(self._enter(code).data["error_code"], "code_expired")

    # --- пауза между письмами ---
    def test_early_repeat_says_how_long_to_wait_and_sends_nothing(self):
        self._ask()
        self.now += 20
        r = self._ask()
        self.assertEqual((r.status_code, r.data["error_code"], r.data["retry_after"]), (429, "cooldown", 40))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(self._enter(self._codes()[0]).status_code, 200)

    def test_double_press_sends_one_letter(self):
        inner = []

        def slow_mail(**kwargs):
            inner.append(self._ask().data["error_code"])  # второе нажатие, пока первое письмо уходит
            return True

        with mock.patch.object(user_views, "send_template_email", side_effect=slow_mail) as send:
            self.assertEqual(self._ask().status_code, 200)
        self.assertEqual(inner, ["cooldown"])
        send.assert_called_once()

    def test_pause_grows_so_one_person_does_not_take_the_whole_hour(self):
        """Хостинг принимает считанные письма в час на весь сайт."""
        pauses = []
        for _ in range(5):
            r = self._ask()
            pauses.append(r.data["retry_after"])
            self.now += r.data["retry_after"] - 1
            early = self._ask()
            self.assertEqual((early.data["error_code"], early.data["retry_after"]), ("cooldown", 1))
            self.now += 1
        self.assertEqual(pauses, [60, 180, 600, 600, 600])
        self.assertEqual(len(mail.outbox), 5)
        self.assertEqual(self._ask("other@example.com").data["retry_after"], 60)  # у каждого адреса свой счёт
        self.now += 3600
        self.assertEqual(self._ask().data["retry_after"], 60)

    def test_sign_in_opens_the_way_for_the_second_device(self):
        self._ask()
        self.now += 61
        self._ask()
        code = self._codes()[-1]
        self.assertEqual(self._enter(code).status_code, 200)
        r = self._ask()  # та же минута, другое устройство: код из письма уже использован
        self.assertEqual((r.status_code, r.data["retry_after"]), (200, 60))
        self.assertNotEqual(self._codes()[-1], code)
        self.assertEqual(self._enter(self._codes()[-1]).status_code, 200)

    def test_burnt_code_does_not_wait_ten_minutes_for_a_new_one(self):
        for wait in (60, 180, 20):
            self._ask()
            self.now += wait
        for _ in range(4):
            self._enter("000000")
        r = self._enter("000000")
        self.assertEqual((r.data["error_code"], r.data["retry_after"]), ("too_many", 40))
        self.now += 10
        self.assertEqual(self._enter("000000").data["retry_after"], 30)
        self.assertEqual(self._ask().data["retry_after"], 30)
        self.now += 30
        self.assertEqual(self._ask().status_code, 200)
        self.assertEqual(self._enter(self._codes()[-1]).status_code, 200)

    def test_early_repeat_says_how_long_the_code_still_works(self):
        self._ask()
        self.now += 60
        self._ask()
        self.now += 100
        r = self._ask()
        self.assertEqual((r.data["error_code"], r.data["retry_after"], r.data["expires_in"]), ("cooldown", 80, 500))

    # --- адрес ---
    def test_address_with_brackets_does_not_slip_past_the_blocklist(self):
        for bad in ("a<x@closed.example>", "x@closed.example,y@example.com", '"x y"@example.com', "a b@example.com",
                    "x@@example.com", "x@example", "x@example.c", "@example.com", "x@", ["x@example.com"]):
            r = APIClient().post("/api/users/signin/", {"email": bad}, format="json")
            self.assertEqual((r.status_code, r.data["error_code"]), (400, "bad_email"), bad)
        self.assertEqual(mail.outbox, [])
        for good in (" Person@Example.com ", "first.last+tag@mail.example.co.uk", "o'neil_1-2@example.kg"):
            self.assertEqual(self._ask(good).status_code, 200, good)

    # --- почта не приняла письмо ---
    def test_refused_resend_keeps_the_old_code_and_says_so(self):
        self._ask()
        code = self._codes()[0]
        self.now += 61
        with mock.patch(f"{LOCMEM}.send_messages", side_effect=QUOTA):
            r = self._ask()
        self.assertEqual((r.data["error_code"], r.data["code_alive"]), ("mail_limit", True))
        self.assertEqual(signin_code.hold_left(self.email), 0)  # просить снова можно сразу
        self.assertEqual(self._enter(code).status_code, 200)

    def test_refused_first_letter_leaves_no_code(self):
        with mock.patch(f"{LOCMEM}.send_messages", side_effect=OSError("down")):
            r = self._ask()
        self.assertEqual((r.status_code, r.data["error_code"], r.data["code_alive"]), (502, "mail_failed", False))
        self.assertEqual(signin_code.live_code(self.email), "")

    def test_unknown_mailbox_is_a_typo_not_a_breakdown(self):
        for code, text in ((550, b"5.1.1 <person@example.com>: User unknown"), (450, b"4.1.2 Domain not found"),
                           (501, "5.1.3 Bad recipient address syntax")):
            refused = smtplib.SMTPRecipientsRefused({self.email: (code, text)})
            with mock.patch(f"{LOCMEM}.send_messages", side_effect=refused):
                r = self._ask()
            self.assertEqual((r.status_code, r.data["error_code"]), (400, "bad_email"), text)

    def test_trouble_at_the_mail_server_is_not_called_a_typo(self):
        for code, text in ((451, b"4.3.0 Temporary lookup failure"), (450, b"4.7.1 Greylisted, try again"),
                           (452, b"4.3.1 Insufficient system storage"), (554, b"5.7.1 Relay access denied"),
                           (550, b"15.1.12 odd")):
            refused = smtplib.SMTPRecipientsRefused({self.email: (code, text)})
            with mock.patch(f"{LOCMEM}.send_messages", side_effect=refused), \
                    self.assertLogs("users.views", "WARNING") as logs:
                r = self._ask()
            self.assertEqual((r.status_code, r.data["error_code"]), (502, "mail_failed"), text)
            self.assertNotIn(self.email, " ".join(logs.output))  # адрес человека в журнал не пишем

    def test_address_that_already_got_a_letter_is_not_a_typo(self):
        self._ask()
        self.now += 61
        refused = smtplib.SMTPRecipientsRefused({self.email: (550, b"5.1.1 User unknown")})
        with mock.patch(f"{LOCMEM}.send_messages", side_effect=refused):
            r = self._ask()
        self.assertEqual((r.data["error_code"], r.data["code_alive"]), ("mail_failed", True))
        self.assertEqual(self._enter(self._codes()[0]).status_code, 200)

    # --- ответы ---
    def test_every_refusal_has_a_code_for_translation(self):
        self.assertEqual(self._ask("нет").data["error_code"], "bad_email")
        self.assertEqual(self._enter("").data["error_code"], "empty_code")
        self._ask()
        wrong = self._enter("000000").data
        # Бот ставит «Код не подошёл:» перед этим текстом — дважды говорить не нужно.
        self.assertEqual((wrong["error_code"], "не подошёл" in wrong["error"]), ("wrong_code", False))
        cache.clear()
        self.assertEqual(self._enter("123456").data["error_code"], "code_expired")
        cache.set(user_views._otp_pause_key(self.email), int(self.now) + 90, 90)
        r = self._enter("123456")
        self.assertEqual((r.data["error_code"], r.data["retry_after"]), ("pause", 90))
        cache.delete(user_views._otp_pause_key(self.email))
        cache.set(user_views._otp_day_key(self.email, "127.0.0.1"), user_views.OTP_MAX_FAILS_PER_DAY, 90)
        self.assertEqual(self._enter("123456").data["error_code"], "day_limit")

    def test_blocked_address_has_its_own_code(self):
        with mock.patch("users.blocklist.find_block", return_value=object()):
            r = self._ask()
        self.assertEqual((r.status_code, r.data["error_code"]), (403, "blocked"))
        self.assertEqual(mail.outbox, [])

    # --- письмо ---
    def test_letter_speaks_the_language_of_the_page(self):
        for lang, subject, line in (("ru", "код входа в EsAI", "Код действует 10 минут"),
                                    ("en", "is your EsAI sign-in code", "valid for 10 minutes"),
                                    ("kg", "EsAI'ге кирүү коду", "Код 10 мүнөт иштейт"),
                                    ("ky-KG", "EsAI'ге кирүү коду", "Код 10 мүнөт иштейт"),
                                    ("de", "код входа в EsAI", "Код действует 10 минут"),
                                    (None, "код входа в EsAI", "Код действует 10 минут")):
            cache.clear()
            mail.outbox.clear()
            self._ask(**({"lang": lang} if lang else {}))
            letter = mail.outbox[0]
            code = signin_code.live_code(self.email)
            self.assertRegex(code, r"^\d{6}$")
            self.assertTrue(letter.subject.startswith(code), letter.subject)
            self.assertIn(subject, letter.subject)
            html = letter.alternatives[0][0]
            for body in (letter.body, html):
                self.assertIn(code, body)
                self.assertIn(line, body)
                self.assertNotIn("Verify your email", body)
                self.assertNotIn("Your verification code", body)
            self.assertIn('src="https://esai.kg/icon-192.png"', html)  # логотип с полным адресом

    def test_code_is_not_written_to_the_mail_journal(self):
        self._ask()
        row = MailSendLog.objects.get()
        code = signin_code.live_code(self.email)
        self.assertEqual((row.kind, row.outcome), ("code", "sent"))
        self.assertNotIn(code, " ".join(str(v) for v in (row.kind, row.outcome, row.error, row)))


class MailLangTests(SimpleTestCase):
    def test_only_known_languages(self):
        for raw, want in (("ru", "ru"), ("EN", "en"), ("en-US", "en"), ("kg", "kg"), ("ky", "kg"),
                          ("", "ru"), (None, "ru"), ({"a": 1}, "ru"), ("<script>", "ru")):
            self.assertEqual(signin_code.mail_lang(raw), want, raw)

    def test_all_languages_have_the_same_lines(self):
        keys = {lang: set(t) for lang, t in signin_code._TEXTS.items()}
        self.assertEqual(set(keys), set(signin_code.LANGS))
        self.assertEqual(len({frozenset(k) for k in keys.values()}), 1)
