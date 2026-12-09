# -*- coding: utf-8 -*-
"""Переводы блога после аудита D9 (10.12.2026).

Что нашёл аудит и что здесь проверяется:
- старая версия русского текста в en/kg (админка копировала русский в пустые языки,
  русский потом правили) считалась переводом — сайт показывал русский под видом en/ky;
- перевод писал старый снимок статьи поверх правок, сделанных в админке за время перевода;
- команда переводила статью одновременно с задачей Celery (без общего замка);
- задача, упёршаяся в замок, молча терялась; повтор после сетевой ошибки платил заново;
- отметки ручных заголовка/анонса пропадали при правке текста;
- оплаченный перевод текста выбрасывался, если не удался перевод заголовка;
- повторные неудачи оплачивались при каждом сохранении;
- одна и та же длина перевода считалась то годной, то обрывком;
- \\r\\n и пробелы по краям меняли отпечаток русского текста;
- обёртка ``` снималась со статьи, которая сама начинается и кончается блоком кода;
- старая админка Django не помечала ручные правки и не ставила перевод.
"""
import time
from io import StringIO
from types import SimpleNamespace
from unittest.mock import ANY, patch

import requests
from django.contrib.admin.sites import site
from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from content import i18n, translate
from content.admin import BlogAdmin
from content.models import BlogPost
from content.tasks import ACTIVE_KEY, schedule_translation, translate_blog_post
from content.tests_i18n_d9 import RU, STUB_EN, fake_chat, post, to_en, to_kg

# Прежняя версия русского текста: с нынешним не совпадает, длина та же.
OLD_RU = RU.replace("Загрузите фото", "Сначала загрузите фото").replace("## Итог", "## Что получится")
PROMPTS = ("\n\n```\nA cinematic close-up of a girl at golden hour, soft light, 35mm film, "
           "shallow depth of field\n```\n") * 6


def lock_key(post_id):
    return f"blog-translate:{post_id}"


def queued_key(post_id):
    return f"blog-translate-queued:{post_id}"


class LanguageRuleTests(SimpleTestCase):
    def obj(self, **kw):
        base = dict(title_ru="Т", excerpt="", content_ru=RU, content_en="", content_kg="", translations={})
        base.update(kw)
        return SimpleNamespace(**base)

    def test_old_russian_copy_is_not_a_translation(self):
        self.assertNotEqual(OLD_RU, RU)
        self.assertEqual(i18n.state(self.obj(content_en=OLD_RU), "en"), i18n.COPY)
        self.assertEqual(i18n.state(self.obj(content_kg=OLD_RU), "kg"), i18n.COPY)
        self.assertEqual(i18n.showable(self.obj(content_en=OLD_RU, content_kg=OLD_RU)), {"en": False, "kg": False})
        # Русский, поправленный «руками», переводом тоже не становится.
        manual = self.obj(content_kg=OLD_RU, translations={"kg": {"auto": False}})
        self.assertEqual(i18n.state(manual, "kg"), i18n.COPY)

    def test_text_in_another_language(self):
        self.assertEqual(i18n.state(self.obj(content_kg=to_en(RU)), "kg"), i18n.WRONG)
        self.assertEqual(i18n.state(self.obj(content_en=to_kg(RU)), "en"), i18n.WRONG)
        self.assertIn(i18n.WRONG, i18n.NEEDS)

    def test_english_prompts_inside_a_translation_are_fine(self):
        ru = RU + PROMPTS
        self.assertEqual(i18n.state(self.obj(content_ru=ru, content_kg=to_kg(RU) + PROMPTS), "kg"), i18n.OK)
        self.assertEqual(i18n.state(self.obj(content_ru=ru, content_en=to_en(RU) + PROMPTS), "en"), i18n.OK)

    def test_stub_in_any_language_is_a_stub(self):
        self.assertEqual(i18n.state(self.obj(content_en=STUB_EN), "en"), i18n.STUB)
        self.assertEqual(i18n.state(self.obj(content_kg=STUB_EN), "kg"), i18n.STUB)

    def test_source_hash_ignores_line_endings_and_edges(self):
        plain = self.obj(content_ru=RU)
        windows = self.obj(content_ru="  " + RU.replace("\n", "\r\n") + "\r\n\r\n")
        self.assertEqual(i18n.source_hash(plain), i18n.source_hash(windows))
        self.assertNotEqual(i18n.source_hash(plain), i18n.source_hash(self.obj(content_ru=RU + "Ещё.")))

    def test_title_and_excerpt_rules(self):
        old = self.obj(title_ru="Как сделать видео из фото", title_en="Как сделать видео из фото за минуту",
                       excerpt="Пошаговая инструкция.", excerpt_en="")
        self.assertTrue(i18n.title_needs(old, "en"))       # русский заголовок в английском поле
        self.assertTrue(i18n.excerpt_needs(old, "en"))     # анонса нет
        good = self.obj(title_ru="Как сделать видео", title_en="How to make a video",
                        title_kg="Видеону кантип жасоо", excerpt="")
        self.assertFalse(i18n.title_needs(good, "en"))
        self.assertFalse(i18n.title_needs(good, "kg"))
        self.assertFalse(i18n.excerpt_needs(good, "en"))   # русского анонса нет — нечего переводить
        self.assertTrue(i18n.title_needs(self.obj(title_ru="Как сделать видео", title_kg="Как сделать видео"), "kg"))
        manual = self.obj(title_ru="Как сделать видео", title_en="Как сделать видео за минуту",
                          translations={"en": {"title_manual": True}})
        self.assertFalse(i18n.title_needs(manual, "en"))   # ручной заголовок машина не трогает

    def test_model_answer_is_judged_by_the_site_rule(self):
        long_ru = RU * 3
        # 55 % длины: раньше проходило проверку, а сайт считал обрывком (меньше 60 %).
        cut = to_en(long_ru)[: int(len(long_ru) * 0.55)]
        self.assertIn("короче", translate.check_content(long_ru, cut, "en"))
        self.assertIn("ң, ө, ү", translate.check_content(RU, OLD_RU, "kg"))
        self.assertIsNone(translate.check_content(RU, to_kg(RU), "kg"))

    def test_content_edit_keeps_field_flags(self):
        p = SimpleNamespace(title_ru="Т", excerpt="", content_ru=RU,
                            translations={"en": {"src": "x", "auto": True, "title_manual": True,
                                                 "excerpt_manual": True}})
        i18n.note_manual_edits(p, ["content_en"])
        meta = p.translations["en"]
        self.assertIs(meta["auto"], False)
        self.assertTrue(meta["title_manual"])
        self.assertTrue(meta["excerpt_manual"])


@patch("content.translate._chat", side_effect=fake_chat)
class TranslateAuditTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_old_russian_copies_get_a_real_translation_with_title(self, chat):
        p = post(content_en=OLD_RU, content_kg=OLD_RU, title_en="Старый заголовок статьи",
                 title_kg="Старый заголовок статьи")
        self.assertEqual(i18n.states(p), {"en": "copy", "kg": "copy"})
        self.assertEqual(translate.translate_post(p), {"en": "done", "kg": "done"})
        p.refresh_from_db()
        self.assertEqual(i18n.states(p), {"en": "ok", "kg": "ok"})
        self.assertEqual(p.title_en, to_en(p.title_ru))
        self.assertEqual(p.title_kg, to_kg(p.title_ru))

    def test_stub_keeps_the_existing_translated_title(self, chat):
        p = post()
        translate.translate_lang(p, "en")
        p.refresh_from_db()
        self.assertEqual(p.title_en, "How to make a video from a photo")

    def test_admin_edit_during_translation_is_not_overwritten(self, chat):
        p = post()
        editor_kg = "Редактордун өз котормосу, бүт текст ушул жерде турат. " * 20

        def chat_and_edit(system, user, json_mode=False):
            if not json_mode and "into Kyrgyz" in system:
                # Пока машина переводит текст, редактор вписывает свой перевод.
                BlogPost.objects.filter(pk=p.pk).update(content_kg=editor_kg)
            return fake_chat(system, user, json_mode)

        chat.side_effect = chat_and_edit
        result = translate.translate_lang(p, "kg")
        self.assertTrue(result.startswith("skipped"), result)
        p.refresh_from_db()
        self.assertEqual(p.content_kg, editor_kg)
        self.assertNotIn("kg", p.translations)               # машинной отметки на чужом тексте нет
        self.assertEqual(p.excerpt_kg, to_kg(p.excerpt))      # анонс никто не трогал — записан

    def test_flags_set_during_translation_survive(self, chat):
        p = post()

        def chat_and_flag(system, user, json_mode=False):
            if json_mode and "into English" in system:
                fresh = BlogPost.objects.get(pk=p.pk)
                fresh.title_en = "Editor title"
                fresh.translations = {"en": {"title_manual": True}}
                fresh.save(update_fields=["title_en", "translations"])
            return fake_chat(system, user, json_mode)

        chat.side_effect = chat_and_flag
        self.assertEqual(translate.translate_lang(p, "en"), "done")
        p.refresh_from_db()
        self.assertEqual(p.title_en, "Editor title")
        self.assertTrue(p.translations["en"]["title_manual"])
        self.assertTrue(p.translations["en"]["auto"])
        self.assertEqual(i18n.state(p, "en"), i18n.OK)

    def test_paid_text_is_kept_when_title_fails(self, chat):
        def broken_fields(system, user, json_mode=False):
            return ("not json", "m") if json_mode else fake_chat(system, user, json_mode)

        chat.side_effect = broken_fields
        p = post()
        self.assertTrue(translate.translate_lang(p, "en").startswith("error"))
        p.refresh_from_db()
        self.assertEqual(i18n.state(p, "en"), i18n.OK)       # текст сохранён
        self.assertIn("заголовок и анонс", p.translations["errors"]["en"]["why"])
        # Следующий запуск доделывает только анонс — одним вызовом.
        chat.side_effect = fake_chat
        chat.reset_mock()
        self.assertEqual(translate.translate_lang(p, "en"), "done")
        self.assertEqual(chat.call_count, 1)
        p.refresh_from_db()
        self.assertNotIn("errors", p.translations)

    def test_network_error_on_title_keeps_text_and_goes_up(self, chat):
        def net(system, user, json_mode=False):
            if json_mode:
                raise requests.ConnectionError("down")
            return fake_chat(system, user, json_mode)

        chat.side_effect = net
        p = post()
        with self.assertRaises(requests.ConnectionError):
            translate.translate_lang(p, "en")
        p.refresh_from_db()
        self.assertEqual(i18n.state(p, "en"), i18n.OK)

    def test_article_that_starts_with_code_keeps_its_fences(self, chat):
        source = "```\nprint('hi')\n```\n\nКороткий текст между блоками кода.\n\n```\nprint('bye')\n```"
        out, _ = translate.translate_markdown(source, "en")
        self.assertTrue(out.startswith("```\nprint"), out)
        self.assertTrue(out.endswith("```"), out)

    def test_repeated_failures_stop_automatic_retries(self, chat):
        chat.side_effect = lambda system, user, json_mode=False: (
            ('{"title": "T", "excerpt": "E"}', "m") if json_mode else (user[:100], "m"))
        p = post()
        for _ in range(2):
            translate.translate_lang(p, "en")
            p.refresh_from_db()
        self.assertEqual(p.translations["errors"]["en"]["count"], 2)
        self.assertTrue(i18n.failing(p, "en"))
        with patch("content.tasks.translate_blog_post.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(schedule_translation(p, automatic=True), ["kg"])
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(schedule_translation(p, langs=["en"]), ["en"])  # кнопка работает
        self.assertEqual(delay.call_count, 2)
        # Русский поправили — счёт неудач начинается заново.
        BlogPost.objects.filter(pk=p.pk).update(content_ru=RU + "\nНовый абзац.")
        p.refresh_from_db()
        self.assertFalse(i18n.failing(p, "en"))


@patch("content.translate._chat", side_effect=fake_chat)
class TaskAuditTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_only_one_translation_at_a_time(self, chat):
        p = post()
        cache.add(ACTIVE_KEY, 999999, 60)
        with patch("content.tasks.translate_blog_post.apply_async") as later:
            translate_blog_post.apply(args=(p.pk,))
        chat.assert_not_called()
        later.assert_called_once()
        self.assertEqual(later.call_args.kwargs["countdown"], 60)
        self.assertFalse(cache.get(lock_key(p.pk)))           # замок статьи отпущен
        self.assertEqual(cache.get(ACTIVE_KEY), 999999)        # чужой не тронут
        self.assertTrue(cache.get(queued_key(p.pk)))           # «Переводится…» держится

    def test_active_slot_is_released(self, chat):
        p = post()
        translate_blog_post.apply(args=(p.pk, False, ["en"]))
        self.assertIsNone(cache.get(ACTIVE_KEY))
        self.assertFalse(cache.get(lock_key(p.pk)))
        self.assertFalse(cache.get(queued_key(p.pk)))

    def test_waiting_gives_up_after_half_an_hour(self, chat):
        p = post()
        cache.add(lock_key(p.pk), 1, 60)
        with patch("content.tasks.translate_blog_post.apply_async") as later:
            translate_blog_post.apply(args=(p.pk,), kwargs={"waited": 30})
        later.assert_not_called()

    def test_force_pressed_during_translation_is_not_paid_twice(self, chat):
        p = post()
        asked = time.time() - 5
        translate.translate_lang(p, "en", force=True)        # перевод закончился уже после нажатия
        chat.reset_mock()
        translate_blog_post.apply(args=(p.pk, True, ["en"]), kwargs={"requested_at": asked})
        chat.assert_not_called()

    def test_network_error_retries_with_marker_kept(self, chat):
        chat.side_effect = requests.ConnectionError("down")
        p = post()
        with patch("content.tasks.translate_blog_post.retry", side_effect=RuntimeError("retry")) as retry:
            translate_blog_post.apply(args=(p.pk, False, ["en"]))
        retry.assert_called_once()
        self.assertEqual(retry.call_args.kwargs["args"], (p.pk, False, ["en"]))
        self.assertTrue(cache.get(queued_key(p.pk)))
        self.assertFalse(cache.get(lock_key(p.pk)))
        self.assertIsNone(cache.get(ACTIVE_KEY))

    def test_network_error_after_the_last_retry_is_recorded(self, chat):
        chat.side_effect = requests.ConnectionError("down")
        p = post()
        translate_blog_post.apply(args=(p.pk, False, ["en"]), retries=2)
        p.refresh_from_db()
        self.assertIn("OpenRouter недоступен", p.translations["errors"]["en"]["why"])
        self.assertFalse(cache.get(queued_key(p.pk)))

    def test_broker_down_clears_the_marker(self, chat):
        p = post()
        with patch("content.tasks.translate_blog_post.delay", side_effect=ConnectionError("broker down")):
            with self.captureOnCommitCallbacks(execute=True):
                self.assertEqual(schedule_translation(p), ["en", "kg"])
        self.assertFalse(cache.get(queued_key(p.pk)))


@patch("content.translate._chat", side_effect=fake_chat)
class CommandAuditTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_command_skips_an_article_the_task_is_translating(self, chat):
        p = post()
        cache.add(lock_key(p.pk), 1, 60)
        out = StringIO()
        call_command("translate_blog_posts", "--ids", str(p.pk), stdout=out)
        self.assertIn("статью сейчас переводит задача — пропуск", out.getvalue())
        self.assertIn("пропущено (переводила задача) 1", out.getvalue())
        chat.assert_not_called()
        self.assertTrue(cache.get(lock_key(p.pk)))           # чужой замок не снят

    def test_command_holds_the_same_lock(self, chat):
        p = post()
        seen = []

        def spy(system, user, json_mode=False):
            seen.append(cache.get(lock_key(p.pk)))
            return fake_chat(system, user, json_mode)

        chat.side_effect = spy
        call_command("translate_blog_posts", "--ids", str(p.pk), stdout=StringIO())
        self.assertTrue(seen)
        self.assertEqual(set(seen), {"command"})
        self.assertFalse(cache.get(lock_key(p.pk)))

    def test_queue_spreads_the_tasks(self, chat):
        first = post()
        second = post(slug="second-article", title_ru="Вторая статья")
        with patch("content.tasks.translate_blog_post.apply_async") as send:
            call_command("translate_blog_posts", "--queue", stdout=StringIO())
        self.assertEqual([c.kwargs["countdown"] for c in send.call_args_list], [0, 150])
        self.assertEqual([c.kwargs["args"][0] for c in send.call_args_list], [first.pk, second.pk])
        self.assertTrue(cache.get(queued_key(second.pk)))


@override_settings(BLOG_AUTO_TRANSLATE=True)
class AdminAuditTests(TestCase):
    def setUp(self):
        cache.clear()
        self.staff = APIClient()
        self.staff.force_authenticate(get_user_model().objects.create_user(
            email="staff@example.com", password="x-pass-123", is_staff=True))

    def test_draft_edit_publish_is_translated(self):
        r = self.staff.post("/api/manage/blog/", {"title_ru": "Новая статья", "content_ru": OLD_RU,
                                                  "is_published": False}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        pk = r.json()["id"]
        created = BlogPost.objects.get(pk=pk)
        self.assertEqual((created.title_en, created.content_en, created.content_kg), ("", "", ""))
        self.staff.patch(f"/api/manage/blog/{pk}/", {"content_ru": RU}, format="json")
        with patch("content.tasks.translate_blog_post.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                r = self.staff.patch(f"/api/manage/blog/{pk}/", {"is_published": True}, format="json")
        self.assertEqual(r.json()["i18n_state"], {"en": "missing", "kg": "missing"})
        delay.assert_called_once_with(pk, False, ["en", "kg"], requested_at=ANY)

    def test_old_django_admin_marks_manual_edits_and_queues(self):
        p = post()
        p.content_en = "Short manual English text."
        with patch("content.tasks.translate_blog_post.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                BlogAdmin(BlogPost, site).save_model(
                    request=None, obj=p, form=SimpleNamespace(changed_data=["content_en"]), change=True)
        p.refresh_from_db()
        self.assertIs(p.translations["en"]["auto"], False)
        # en: текст ручной (не трогаем), но анонса нет — его переведут; kg — заглушка.
        delay.assert_called_once_with(p.pk, False, ["en", "kg"], requested_at=ANY)
