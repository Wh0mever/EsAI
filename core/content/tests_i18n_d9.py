# -*- coding: utf-8 -*-
"""Переводы статей блога (Fara 09.12.2026: «статьи блога не переводит ни на английский, ни на кыргызский»).

Сайт показывал только русский текст, а у 89 из 165 статей на проде вместо перевода
лежала заглушка, копия русского или обрывок. Проверяем правило «что считать
переводом», перевод служебной моделью (без сети: _chat подменён), его проверки,
автоперевод из админки и команду для старых статей.
"""
import json
from io import StringIO
from types import SimpleNamespace
from unittest.mock import ANY, patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.management import call_command
from django.test import SimpleTestCase, TestCase, override_settings
from rest_framework.test import APIClient

from content import i18n, translate
from content.models import BlogPost

RU = """# Как сделать видео из фото

Загрузите фото в [видеостудию](https://esai.kg/video-studio) и опишите движение.

## Шаг 1. Фото

Возьмите чёткое фото без лишних деталей. Чем проще фон, тем лучше результат.

![Пример](/media/blog/example.png)

## Шаг 2. Промпт

Опишите, что должно двигаться: волосы, облака, вода. Подробнее — в статье
https://esai.kg/blog/kak-napisat-prompt-dlya-ii-video.

## Итог

Готовый ролик скачайте или отправьте в склейку. Цена — от 22 сом за видео.
"""

STUB_EN = "This article is currently available in Russian.\r\n\r\nThe English version will be published soon."

_LAT = dict(zip("абвгдеёжзийклмнопрстуфхцчшщъыьэюя",
                ["a", "b", "v", "g", "d", "e", "e", "zh", "z", "i", "y", "k", "l", "m", "n", "o", "p", "r",
                 "s", "t", "u", "f", "h", "ts", "ch", "sh", "sch", "", "y", "", "e", "yu", "ya"]))


def to_en(text: str) -> str:
    out = []
    for ch in text:
        low = ch.lower()
        if low in _LAT:
            lat = _LAT[low]
            out.append(lat.capitalize() if ch != low else lat)
        else:
            out.append(ch)
    return "".join(out)


def to_kg(text: str) -> str:
    return text.replace("о", "ө").replace("у", "ү").replace("н", "ң")


def fake_chat(system, user, json_mode=False):
    # «Kyrgyzstan» есть в обоих промптах — язык смотрим по «into …».
    lang = "kg" if "into Kyrgyz" in system else "en"
    conv = to_kg if lang == "kg" else to_en
    if json_mode:
        data = json.loads(user)
        return json.dumps({k: conv(v) for k, v in data.items()}, ensure_ascii=False), "test/model"
    return conv(user), "test/model"


def post(**kw) -> BlogPost:
    data = dict(title_ru="Как сделать видео из фото", title_en="How to make a video from a photo",
                title_kg="Сүрөттөн видео кантип жасоо керек", content_ru=RU, content_en=STUB_EN,
                content_kg=STUB_EN, excerpt="Пошаговая инструкция: фото, промпт, готовый ролик.",
                is_published=True)
    data.update(kw)
    return BlogPost.objects.create(**data)


class StateTests(SimpleTestCase):
    def obj(self, **kw):
        base = dict(title_ru="Т", excerpt="", content_ru=RU, content_en="", content_kg="", translations={})
        base.update(kw)
        return SimpleNamespace(**base)

    def test_states(self):
        self.assertEqual(i18n.state(self.obj(), "en"), i18n.MISSING)
        self.assertEqual(i18n.state(self.obj(content_en=RU + "\n"), "en"), i18n.COPY)
        self.assertEqual(i18n.state(self.obj(content_en=STUB_EN), "en"), i18n.STUB)
        self.assertEqual(i18n.state(self.obj(content_en=to_en(RU)[: len(RU) // 2]), "en"), i18n.PARTIAL)
        self.assertEqual(i18n.state(self.obj(content_en=to_en(RU)), "en"), i18n.OK)

    def test_short_article_compares_only_equality(self):
        short = self.obj(content_ru="Коротко.", content_en="Short.")
        self.assertEqual(i18n.state(short, "en"), i18n.OK)

    def test_stale_only_for_automatic_translation(self):
        obj = self.obj(content_en=to_en(RU))
        old = i18n.source_hash(obj)
        obj.translations = {"en": {"src": old, "auto": True}}
        self.assertEqual(i18n.state(obj, "en"), i18n.OK)
        obj.content_ru = RU + "\nНовый абзац."
        self.assertEqual(i18n.state(obj, "en"), i18n.STALE)
        self.assertTrue(i18n.needs_translation(obj, "en"))
        # Ручной перевод (без отметки) после правки русского не перезаписываем сами.
        obj.translations = {}
        self.assertEqual(i18n.state(obj, "en"), i18n.OK)
        self.assertFalse(i18n.needs_translation(obj, "en"))
        self.assertTrue(i18n.needs_translation(obj, "en", force=True))

    def test_showable(self):
        obj = self.obj(content_en=to_en(RU), content_kg=STUB_EN)
        self.assertEqual(i18n.showable(obj), {"en": True, "kg": False})


class ChecksTests(SimpleTestCase):
    def test_good_translation_passes(self):
        self.assertIsNone(translate.check_content(RU, to_en(RU), "en"))
        self.assertIsNone(translate.check_content(RU, to_kg(RU), "kg"))

    def test_rejections(self):
        en = to_en(RU)
        self.assertIn("ссылки", translate.check_content(RU, en.replace("https://esai.kg/video-studio", "/x"), "en"))
        self.assertIn("короче", translate.check_content(RU, en[: len(en) // 3], "en"))
        self.assertIn("заголовков", translate.check_content(RU, en.replace("## ", ""), "en"))
        self.assertIn("кириллица", translate.check_content(RU, RU.replace("Фото", "Foto"), "en"))
        self.assertIn("кыргыз", translate.check_content(RU, en, "kg"))
        self.assertEqual(translate.check_content(RU, RU, "kg"), "вернулся русский текст")
        self.assertEqual(translate.check_content(RU, "  ", "en"), "пустой ответ")

    def test_strip_fence_and_title(self):
        self.assertEqual(translate.strip_fence("```markdown\n# T\n\nText\n```"), "# T\n\nText")
        self.assertEqual(translate.strip_fence("# T"), "# T")
        long_title = "Word " * 60
        fitted = translate._fit_title(long_title)
        self.assertLessEqual(len(fitted), translate.TITLE_MAX)
        self.assertTrue(fitted.endswith("…"))
        self.assertEqual(translate._fit_title("Заголовок."), "Заголовок")


class ChatTests(SimpleTestCase):
    def response(self, status=200, payload=None, text=""):
        return SimpleNamespace(status_code=status, text=text or json.dumps(payload or {}),
                               json=lambda: payload)

    def test_cut_answer_and_http_errors_are_refusals(self):
        cut = {"choices": [{"message": {"content": "abc"}, "finish_reason": "length"}]}
        with patch("ai.service_llm.post_chat", return_value=self.response(payload=cut)):
            with self.assertRaisesMessage(translate.TranslateError, "оборван"):
                translate._chat("s", "u")
        with patch("ai.service_llm.post_chat", return_value=self.response(status=402, text="no credits")):
            with self.assertRaisesMessage(translate.TranslateError, "402"):
                translate._chat("s", "u")
        with patch("ai.service_llm.post_chat", return_value=self.response(payload={"error": {"code": 500}})):
            with self.assertRaisesMessage(translate.TranslateError, "нет текста"):
                translate._chat("s", "u")

    def test_parts_and_model(self):
        ok = {"model": "google/gemini-3.5-flash",
              "choices": [{"message": {"content": [{"type": "text", "text": "Hel"}, {"text": "lo"}]},
                           "finish_reason": "stop"}]}
        with patch("ai.service_llm.post_chat", return_value=self.response(payload=ok)) as call:
            self.assertEqual(translate._chat("s", "u", json_mode=True), ("Hello", "google/gemini-3.5-flash"))
        body = call.call_args.args[0]
        self.assertEqual(body["response_format"], {"type": "json_object"})
        self.assertEqual(call.call_args.kwargs["setting"], "BLOG_TRANSLATE_MODEL")


@patch("content.translate._chat", side_effect=fake_chat)
class TranslatePostTests(TestCase):
    def test_stub_article_gets_both_languages(self, chat):
        p = post()
        before = BlogPost.objects.get(pk=p.pk).updated_at
        result = translate.translate_post(p)
        self.assertEqual(result, {"en": "done", "kg": "done"})
        p.refresh_from_db()
        self.assertEqual(i18n.states(p), {"en": i18n.OK, "kg": i18n.OK})
        self.assertIn("https://esai.kg/video-studio", p.content_en)
        self.assertEqual(p.content_kg, to_kg(RU).strip())  # обёртку и пустые строки по краям снимаем
        # Заголовки уже были переведены — их не трогаем, анонс переведён.
        self.assertEqual(p.title_en, "How to make a video from a photo")
        self.assertEqual(p.excerpt_en, to_en(p.excerpt))
        self.assertEqual(p.translations["en"]["src"], i18n.source_hash(p))
        self.assertTrue(p.translations["en"]["auto"])
        self.assertEqual(p.translations["kg"]["model"], "test/model")
        # Русская страница не менялась — дата изменения та же.
        self.assertEqual(p.updated_at, before)
        # Второй прогон ничего не делает.
        self.assertEqual(translate.translate_post(p), {"en": "skipped", "kg": "skipped"})

    def test_copy_of_russian_title_is_translated(self, chat):
        p = post(title_en="Как сделать видео из фото", content_en=RU)
        translate.translate_lang(p, "en")
        p.refresh_from_db()
        self.assertEqual(p.title_en, to_en("Как сделать видео из фото"))

    def test_excerpt_only(self, chat):
        p = post(content_en=to_en(RU), content_kg=to_kg(RU))
        self.assertEqual(translate.translate_lang(p, "en"), "done")
        self.assertEqual(chat.call_count, 1)  # только заголовок/анонс, текст не трогали
        p.refresh_from_db()
        self.assertEqual(p.content_en, to_en(RU))
        self.assertEqual(p.excerpt_en, to_en(p.excerpt))
        self.assertNotIn("en", p.translations)

    def test_failed_check_keeps_article_and_records_error(self, chat):
        chat.side_effect = lambda system, user, json_mode=False: (
            (json.dumps({"title": "T", "excerpt": "E"}), "m") if json_mode else (user[:100], "m"))
        p = post()
        result = translate.translate_lang(p, "en")
        self.assertTrue(result.startswith("error"), result)
        p.refresh_from_db()
        self.assertEqual(p.content_en, STUB_EN)
        self.assertIn("короче", p.translations["errors"]["en"]["why"])
        # Следующий удачный перевод убирает запись об ошибке.
        chat.side_effect = fake_chat
        self.assertEqual(translate.translate_lang(p, "en"), "done")
        p.refresh_from_db()
        self.assertNotIn("errors", p.translations)

    def test_force_retranslates_manual_translation(self, chat):
        p = post(content_en=to_en(RU), excerpt_en="Manual")
        self.assertEqual(translate.translate_lang(p, "en"), "skipped")
        self.assertEqual(translate.translate_lang(p, "en", force=True), "done")
        p.refresh_from_db()
        self.assertEqual(p.title_en, to_en(p.title_ru))


@override_settings(BLOG_AUTO_TRANSLATE=True)
class AdminTranslateTests(TestCase):
    def setUp(self):
        cache.clear()
        users = get_user_model().objects
        self.staff = APIClient()
        self.staff.force_authenticate(users.create_user(email="staff@example.com", password="x-pass-123",
                                                        is_staff=True))
        self.user = APIClient()
        self.user.force_authenticate(users.create_user(email="user@example.com", password="x-pass-123"))
        self.delay = patch("content.tasks.translate_blog_post.delay").start()
        self.addCleanup(patch.stopall)

    def test_publishing_from_admin_queues_translation(self):
        with self.captureOnCommitCallbacks(execute=True):
            r = self.staff.post("/api/manage/blog/", {"title_ru": "Новая статья", "content_ru": RU,
                                                      "is_published": False}, format="json")
        self.assertEqual(r.status_code, 201, r.content)
        self.delay.assert_not_called()  # черновик — не переводим
        self.assertEqual(r.json()["i18n_state"], {"en": "missing", "kg": "missing"})
        pk = r.json()["id"]
        with self.captureOnCommitCallbacks(execute=True):
            r = self.staff.patch(f"/api/manage/blog/{pk}/", {"is_published": True}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.delay.assert_called_once_with(pk, False, ["en", "kg"], requested_at=ANY)

    def test_translated_article_is_not_queued_again(self):
        p = post(content_en=to_en(RU), content_kg=to_kg(RU), excerpt_en="E", excerpt_kg="Э")
        with self.captureOnCommitCallbacks(execute=True):
            r = self.staff.patch(f"/api/manage/blog/{p.pk}/", {"meta_title": "SEO"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.delay.assert_not_called()

    @override_settings(BLOG_AUTO_TRANSLATE=False)
    def test_switch_off_auto_but_button_works(self):
        p = post()
        with self.captureOnCommitCallbacks(execute=True):
            self.staff.patch(f"/api/manage/blog/{p.pk}/", {"meta_title": "SEO"}, format="json")
        self.delay.assert_not_called()
        with self.captureOnCommitCallbacks(execute=True):
            r = self.staff.post(f"/api/manage/blog/{p.pk}/translate/", {}, format="json")
        self.assertEqual(r.status_code, 202, r.content)
        self.assertEqual(r.json()["queued"], ["en", "kg"])
        self.delay.assert_called_once_with(p.pk, False, ["en", "kg"], requested_at=ANY)

    def test_button_force_and_nothing_to_do(self):
        p = post(content_en=to_en(RU), content_kg=to_kg(RU), excerpt_en="E", excerpt_kg="Э")
        r = self.staff.post(f"/api/manage/blog/{p.pk}/translate/", {}, format="json")
        self.assertEqual((r.status_code, r.json()["queued"]), (200, []))
        with self.captureOnCommitCallbacks(execute=True):
            r = self.staff.post(f"/api/manage/blog/{p.pk}/translate/", {"force": True, "langs": ["kg"]},
                                format="json")
        self.assertEqual(r.json()["queued"], ["kg"])
        self.delay.assert_called_once_with(p.pk, True, ["kg"], requested_at=ANY)
        bad = self.staff.post(f"/api/manage/blog/{p.pk}/translate/", {"langs": "en"}, format="json")
        self.assertEqual(bad.status_code, 400)

    def test_only_staff(self):
        p = post()
        self.assertEqual(self.user.post(f"/api/manage/blog/{p.pk}/translate/", {}, format="json").status_code, 403)
        self.assertIn(APIClient().post(f"/api/manage/blog/{p.pk}/translate/", {}, format="json").status_code,
                      (401, 403))

    def test_admin_detail_shows_state(self):
        p = post(content_kg=to_kg(RU))
        body = self.staff.get(f"/api/manage/blog/{p.pk}/").json()
        self.assertEqual(body["i18n_state"], {"en": "stub", "kg": "ok"})
        self.assertFalse(body["translating"])
        listing = self.staff.get("/api/manage/blog/").json()
        self.assertEqual(listing[0]["i18n_state"], {"en": "stub", "kg": "ok"})


class PublicApiTests(TestCase):
    def test_list_and_detail_tell_what_is_translated(self):
        p = post(content_kg=to_kg(RU), excerpt_kg="Анонс ү")
        listing = APIClient().get("/api/content/articles/").json()
        items = listing if isinstance(listing, list) else listing.get("results", [])
        row = next(a for a in items if a["slug"] == p.slug)
        self.assertEqual(row["translated"], {"en": False, "kg": True})
        self.assertEqual(row["excerpt_kg"], "Анонс ү")
        self.assertNotIn("content_ru", row)
        detail = APIClient().get(f"/api/content/articles/{p.slug}/").json()
        self.assertEqual(detail["translated"], {"en": False, "kg": True})
        self.assertNotIn("translations", detail)


@patch("content.translate._chat", side_effect=fake_chat)
class CommandTests(TestCase):
    def test_dry_run_then_translate(self, chat):
        stub = post()
        done = post(title_ru="Готовая", slug="gotovaya", content_en=to_en(RU), content_kg=to_kg(RU),
                    excerpt_en="E", excerpt_kg="Э")
        out = StringIO()
        call_command("translate_blog_posts", "--dry-run", stdout=out)
        text = out.getvalue()
        self.assertIn("Статей к переводу: 1 (текст целиком — 2 яз., только заголовок или анонс — 0 яз.)", text)
        self.assertIn(f"{stub.pk} ", text)
        self.assertNotIn(f"{done.pk} gotovaya", text)
        chat.assert_not_called()
        out = StringIO()
        call_command("translate_blog_posts", stdout=out)
        self.assertIn("переведено 1, с ошибками 0", out.getvalue())
        stub.refresh_from_db()
        self.assertEqual(i18n.states(stub), {"en": "ok", "kg": "ok"})


@patch("content.translate._chat", side_effect=fake_chat)
class ManualEditTests(TestCase):
    """Перевод, поправленный руками в админке, машина сама не затирает."""

    def setUp(self):
        cache.clear()
        self.staff = APIClient()
        self.staff.force_authenticate(get_user_model().objects.create_user(
            email="staff@example.com", password="x-pass-123", is_staff=True))
        self.delay = patch("content.tasks.translate_blog_post.delay").start()
        self.addCleanup(patch.stopall)

    def test_manual_text_is_trusted_and_not_queued(self, chat):
        p = post(content_kg=to_kg(RU), excerpt_en="E", excerpt_kg="Э")
        short = "Short manual English version written by an editor."
        with self.captureOnCommitCallbacks(execute=True):
            r = self.staff.patch(f"/api/manage/blog/{p.pk}/", {"content_en": short}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        body = r.json()
        self.assertIs(body["translations"]["en"]["auto"], False)
        self.assertEqual(body["i18n_state"]["en"], "ok")  # короткий, но ручной — показываем
        self.delay.assert_not_called()
        p.refresh_from_db()
        self.assertEqual(translate.translate_lang(p, "en"), "skipped")
        # Русский потом поправили — ручной перевод остаётся, админка видит, что он отстал.
        with self.captureOnCommitCallbacks(execute=True):
            r = self.staff.patch(f"/api/manage/blog/{p.pk}/", {"content_ru": RU + "\nЕщё абзац."}, format="json")
        self.assertEqual(r.json()["i18n_state"]["en"], "ok")
        self.assertEqual(r.json()["i18n_outdated"], {"en": True, "kg": False})
        self.delay.assert_not_called()
        # «Перевести заново» — машина переводит и снимает отметку ручной правки.
        p.refresh_from_db()
        self.assertEqual(translate.translate_lang(p, "en", force=True), "done")
        p.refresh_from_db()
        self.assertTrue(p.translations["en"]["auto"])

    def test_clearing_text_brings_machine_back(self, chat):
        p = post(content_en=to_en(RU), content_kg=to_kg(RU), excerpt_en="E", excerpt_kg="Э")
        with self.captureOnCommitCallbacks(execute=True):
            self.staff.patch(f"/api/manage/blog/{p.pk}/", {"content_en": ""}, format="json")
        self.delay.assert_called_once_with(p.pk, False, ["en"], requested_at=ANY)

    def test_manual_title_survives_retranslation(self, chat):
        p = post()
        translate.translate_post(p)
        with self.captureOnCommitCallbacks(execute=True):
            self.staff.patch(f"/api/manage/blog/{p.pk}/", {"title_en": "Editor title"}, format="json")
        p.refresh_from_db()
        self.assertTrue(p.translations["en"]["title_manual"])
        self.assertTrue(p.translations["en"]["auto"])  # текст по-прежнему машинный
        # Русский текст поменялся — автоперевод обновит текст, но не заголовок.
        BlogPost.objects.filter(pk=p.pk).update(content_ru=RU + "\nНовый абзац.")
        p.refresh_from_db()
        self.assertEqual(i18n.state(p, "en"), i18n.STALE)
        self.assertEqual(translate.translate_lang(p, "en"), "done")
        p.refresh_from_db()
        self.assertEqual(p.title_en, "Editor title")
        self.assertIn(to_en("Новый абзац."), p.content_en)
        self.assertTrue(p.translations["en"]["title_manual"])
        # «Перевести заново» переводит и заголовок.
        translate.translate_lang(p, "en", force=True)
        p.refresh_from_db()
        self.assertEqual(p.title_en, to_en(p.title_ru))
        self.assertNotIn("title_manual", p.translations["en"])

    def test_unchanged_fields_are_not_marked(self, chat):
        p = post(content_en=to_en(RU))
        with self.captureOnCommitCallbacks(execute=True):
            self.staff.patch(f"/api/manage/blog/{p.pk}/", {"content_en": to_en(RU), "meta_title": "S"},
                             format="json")
        p.refresh_from_db()
        self.assertNotIn("en", p.translations)


@patch("content.translate._chat", side_effect=fake_chat)
class TaskTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_russian_changed_during_translation_is_translated_again(self, chat):
        from content.tasks import translate_blog_post

        p = post()
        calls = {"n": 0}

        def chat_and_edit(system, user, json_mode=False):
            calls["n"] += 1
            if calls["n"] == 1:  # пока идёт перевод, редактор правит русский текст
                BlogPost.objects.filter(pk=p.pk).update(content_ru=RU + "\nДобавили абзац.")
            return fake_chat(system, user, json_mode)

        chat.side_effect = chat_and_edit
        translate_blog_post.apply(args=(p.pk, False, ["en"]))
        p.refresh_from_db()
        self.assertIn(to_en("Добавили абзац."), p.content_en)
        self.assertEqual(i18n.state(p, "en"), i18n.OK)
        self.assertFalse(cache.get(f"blog-translate:{p.pk}"))  # замок снят

    def test_second_task_waits_while_locked(self, chat):
        from content.tasks import translate_blog_post

        p = post()
        cache.add(f"blog-translate:{p.pk}", 1, 60)
        with patch("content.tasks.translate_blog_post.apply_async") as later:
            translate_blog_post.apply(args=(p.pk,))
        chat.assert_not_called()
        p.refresh_from_db()
        self.assertEqual(p.content_en, STUB_EN)
        # Не пропала: повтор через минуту, отметка «в очереди» держится.
        later.assert_called_once()
        self.assertEqual(later.call_args.kwargs["countdown"], 60)
        self.assertEqual(later.call_args.kwargs["kwargs"]["waited"], 1)
        self.assertTrue(cache.get(f"blog-translate-queued:{p.pk}"))


class QueueAndRetryTests(TestCase):
    """Отметка «в очереди», повтор при перегрузке OpenRouter, сбой брокера не ломает сохранение."""

    def setUp(self):
        cache.clear()
        self.staff = APIClient()
        self.staff.force_authenticate(get_user_model().objects.create_user(
            email="staff@example.com", password="x-pass-123", is_staff=True))

    def test_overload_is_retryable_not_an_article_error(self):
        import requests

        busy = SimpleNamespace(status_code=429, text="rate limited", json=lambda: {})
        with patch("ai.service_llm.post_chat", return_value=busy):
            with self.assertRaises(requests.HTTPError):
                translate._chat("s", "u")
        ok = {"choices": [{"message": {"content": "x"}, "finish_reason": "stop"}]}
        with patch("ai.service_llm.post_chat",
                   return_value=SimpleNamespace(status_code=200, text="", json=lambda: ok)) as call:
            translate._chat("s", "u")
        self.assertEqual(call.call_args.args[0]["reasoning"], {"effort": "minimal", "exclude": True})

    def test_queued_marker_shows_translating_until_task_ends(self):
        p = post()
        with patch("content.tasks.translate_blog_post.delay") as delay:
            with self.captureOnCommitCallbacks(execute=True):
                r = self.staff.post(f"/api/manage/blog/{p.pk}/translate/", {}, format="json")
        self.assertEqual(r.status_code, 202)
        delay.assert_called_once()
        self.assertTrue(self.staff.get(f"/api/manage/blog/{p.pk}/").json()["translating"])
        row = next(x for x in self.staff.get("/api/manage/blog/").json() if x["id"] == p.pk)
        self.assertTrue(row["translating"])
        # Задача отработала — отметка снята.
        from content.tasks import translate_blog_post

        with patch("content.translate._chat", side_effect=fake_chat):
            translate_blog_post.apply(args=(p.pk, False, ["en", "kg"]))
        self.assertFalse(self.staff.get(f"/api/manage/blog/{p.pk}/").json()["translating"])
        p.refresh_from_db()
        self.assertEqual(i18n.states(p), {"en": "ok", "kg": "ok"})

    def test_broker_down_does_not_break_saving(self):
        p = post()
        with patch("content.tasks.translate_blog_post.delay", side_effect=ConnectionError("broker down")):
            with self.captureOnCommitCallbacks(execute=True):
                r = self.staff.patch(f"/api/manage/blog/{p.pk}/", {"meta_title": "SEO"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        p.refresh_from_db()
        self.assertEqual(p.meta_title, "SEO")
