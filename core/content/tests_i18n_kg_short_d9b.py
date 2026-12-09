# -*- coding: utf-8 -*-
"""Короткий кыргызский текст без ң, ө, ү (D9b, 10.12.2026).

Пробный перевод статьи 1 на проде забраковал верный кыргызский анонс: правило «хотя бы одна
ң/ө/ү на 250 букв» действовало уже с 80 букв, а в анонсе с латинскими названиями
(«ChatGPT, Claude, Gemini…») и фразами вроде «Кантип баштоо керек, кайсы моделдер бар» таких
букв может не быть вовсе. На 3253 кусках живого кыргызского текста с сайта длиной с анонс прежнее
правило сочло русскими 122, новое — ни одного; русские анонсы сайта (165) новое ловит все.

Теперь короткий текст (меньше KG_MARKS_MIN_CYRILLIC кириллических букв) судится по словам:
русские служебные слова против кыргызских и слов с ң, ө, ү, а без кыргызских признаков —
по совпадению со словами русского оригинала. Тем же правилом теперь проверяется и кыргызский
заголовок (раньше — только точное совпадение с русским).
"""
import json
from types import SimpleNamespace
from unittest.mock import patch

from django.test import SimpleTestCase, TestCase

from content import i18n, translate
from content.tests_i18n_d9 import RU, fake_chat, post, to_kg

EXCERPT_RU = ("ChatGPT, Claude, Gemini, DeepSeek, Grok и Perplexity в одном чате — на русском, без VPN. "
              "Как начать, какие модели, как работают кредиты.")
EXCERPT_KG = ("ChatGPT, Claude, Gemini, DeepSeek, Grok жана Perplexity бир чатта — орус тилинде, VPN'сиз. "
              "Кантип баштоо керек, кайсы моделдер бар жана кредиттер кантип иштейт.")
TITLE_RU = "Все нейросети в одном месте: ChatGPT, Claude, Gemini, DeepSeek"
TITLE_KG = "Бардык нейросеттер бир жерде: ChatGPT, Claude, Gemini, DeepSeek"

# Кыргызские фразы с сайта (переводы статей 89–91), которые прежнее правило считало русскими.
SITE_KG = (
    "Бул башка жасалма интеллект компанияларын инвесторлор кандай баалай турганына да таасир берет.",
    "Алар моделдерди окутуу процессин, инфраструктураны, коопсуздук системаларын жана пайда болгон "
    "инциденттерди изилдей алышат.",
    "Амодеинин сунушу ири AI-компаниялардын ортосунда расмий келишимге алып келеби же жокпу, азырынча белгисиз.",
    "Claude уруксат берилген иш процесстеринин алкагында туташтырылган платформаларга кирип, ал жактагы "
    "маалыматтарды колдоно алат.",
)


def letters(text: str) -> int:
    return len(i18n._LETTER.findall(text))


def marks(text: str) -> int:
    return len(i18n._KYRGYZ.findall(text))


class ShortKyrgyzTests(SimpleTestCase):
    def test_short_kyrgyz_without_marks_is_kyrgyz(self):
        # Ровно тот случай с прода: букв хватает для прежнего правила, а ң, ө, ү нет ни одной.
        self.assertGreaterEqual(letters(EXCERPT_KG), i18n.KG_MIN_LETTERS)
        self.assertEqual(marks(EXCERPT_KG), 0)
        self.assertIsNone(i18n.language_problem(EXCERPT_KG, "kg", EXCERPT_RU))
        self.assertIsNone(translate.check_language(EXCERPT_KG, "kg", EXCERPT_RU))
        for text in SITE_KG:
            with self.subTest(text=text[:40]):
                self.assertGreaterEqual(letters(text), i18n.KG_MIN_LETTERS)
                self.assertEqual(marks(text), 0)
                self.assertIsNone(i18n.language_problem(text, "kg", ""))
                self.assertIsNone(i18n.language_problem(text, "kg", RU))

    def test_russian_short_text_is_still_a_copy(self):
        self.assertEqual(i18n.language_problem(EXCERPT_RU, "kg", EXCERPT_RU), i18n.COPY)
        self.assertEqual(i18n.language_problem(EXCERPT_RU, "kg", ""), i18n.COPY)
        # Прежняя версия русского анонса: с нынешним не совпадает, но это не перевод.
        old = "ChatGPT, Claude, Gemini и DeepSeek в одном окне — без VPN и зарубежной карты."
        self.assertEqual(i18n.language_problem(old, "kg", EXCERPT_RU), i18n.COPY)
        self.assertIn("ң, ө, ү", translate.check_language(old, "kg", EXCERPT_RU))

    def test_russian_noun_list_is_caught_by_the_original_words(self):
        # Ни одного служебного слова — русский виден только по совпадению со словами оригинала.
        source = ("Студенты, преподаватели, предприниматели, маркетологи, программисты, дизайнеры, "
                  "журналисты и юристы")
        text = "Студенты, преподаватели, предприниматели, маркетологи, программисты, дизайнеры, журналисты"
        self.assertEqual(i18n.language_problem(text, "kg", source), i18n.COPY)
        self.assertTrue(i18n.title_problem("Нейросети, цены, тарифы, примеры", "kg",
                                           "Нейросети для видео: цены, тарифы и примеры"))

    def test_suffix_after_a_name_is_not_a_russian_word(self):
        # «Claude'до»: «до» — кыргызское окончание, не русский предлог (статья 64 на проде).
        title = "Claude'до эмоцияга окшош нерсе табылды: Anthropic ачылышын талдайбыз"
        source = "У Claude нашли что-то похожее на эмоции: разбираем открытие Anthropic"
        self.assertFalse(i18n.title_problem(title, "kg", source))
        self.assertEqual(i18n._cyrillic_words("Claude'до VPN-сиз 2026-жылы что-то"), ["что"])

    def test_kyrgyz_title_with_loanwords_is_not_russian(self):
        self.assertFalse(i18n.title_problem(TITLE_KG, "kg", TITLE_RU))
        self.assertFalse(i18n.title_problem("Видео жана фото", "kg", "Видео из фото"))
        self.assertFalse(i18n.title_problem("Видео нейросети: топ сервистер", "kg",
                                            "Нейросети для видео: топ сервисов"))
        self.assertFalse(i18n.title_problem("Сүрөттөн видео кантип жасоо керек", "kg", "Как сделать видео из фото"))

    def test_russian_kyrgyz_title_needs_translation(self):
        # Раньше кыргызский заголовок ловился только при точном совпадении с русским.
        p = SimpleNamespace(title_ru="Как пользоваться ChatGPT в Кыргызстане", excerpt="", content_ru=RU,
                            title_kg="Как пользоваться ChatGPT в Кыргызстане: инструкция", translations={})
        self.assertTrue(i18n.title_needs(p, "kg"))
        p.title_kg = "Кыргызстанда ChatGPT'ни кантип колдонуу керек"
        self.assertFalse(i18n.title_needs(p, "kg"))
        p.title_kg = "Как пользоваться ChatGPT в Кыргызстане: инструкция"
        p.translations = {"kg": {"title_manual": True}}
        self.assertFalse(i18n.title_needs(p, "kg"))   # ручной заголовок машина не трогает

    def test_long_text_is_judged_by_marks_per_cyrillic_letter(self):
        self.assertGreaterEqual(len(i18n._CYRILLIC.findall(RU)), i18n.KG_MARKS_MIN_CYRILLIC)
        self.assertEqual(i18n.language_problem(RU, "kg", RU), i18n.COPY)
        self.assertIsNone(i18n.language_problem(to_kg(RU), "kg", RU))
        # Длинные английские промпты не «разбавляют» кыргызские буквы: считаем на кириллицу.
        kg = " ".join(SITE_KG) + " Сүрөттү жүктөңүз."
        prompts = " A cinematic close-up of a girl at golden hour, soft light, 35mm film." * 40
        cyr = len(i18n._CYRILLIC.findall(kg))
        self.assertGreaterEqual(cyr, i18n.KG_MARKS_MIN_CYRILLIC)
        self.assertGreater(letters(kg + prompts), marks(kg) * i18n.KG_LETTERS_PER_MARK)  # прежнее правило — «русский»
        self.assertIsNone(i18n.language_problem(kg + prompts, "kg", RU + prompts))
        self.assertEqual(i18n.language_problem(RU + prompts, "kg", RU + prompts), i18n.COPY)

    def test_english_is_untouched(self):
        self.assertEqual(i18n.language_problem(EXCERPT_RU, "en", EXCERPT_RU), i18n.COPY)
        self.assertFalse(i18n.title_problem("All neural networks in one place", "en", TITLE_RU))
        title = "Как пользоваться ChatGPT в Кыргызстане"
        self.assertTrue(i18n.title_problem(title, "en", title))
        # Английское правило прежнее: кириллица — больше половины букв. Здесь латиницы больше,
        # такой русский заголовок ловит только точное совпадение (_field_needs).
        self.assertFalse(i18n.title_problem(TITLE_RU, "en", TITLE_RU))


def kg_fields_chat(title: str, excerpt: str):
    """Модель: текст — как fake_chat, заголовок и анонс на кыргызском — заданные."""
    def answer(system, user, json_mode=False):
        if "into Kyrgyz" not in system:
            return fake_chat(system, user, json_mode)
        if json_mode:
            return json.dumps({"title": title, "excerpt": excerpt}, ensure_ascii=False), "test/model"
        return to_kg(user), "test/model"
    return answer


class FieldsAnswerTests(SimpleTestCase):
    def test_short_kyrgyz_excerpt_passes(self):
        with patch("content.translate._chat", side_effect=kg_fields_chat(TITLE_KG, EXCERPT_KG)):
            out, _ = translate.translate_fields({"title": TITLE_RU, "excerpt": EXCERPT_RU}, "kg")
        self.assertEqual(out, {"title": TITLE_KG, "excerpt": EXCERPT_KG})

    def test_russian_excerpt_from_the_model_is_rejected(self):
        with patch("content.translate._chat", side_effect=kg_fields_chat(TITLE_KG, EXCERPT_RU)):
            with self.assertRaises(translate.TranslateError) as caught:
                translate.translate_fields({"title": TITLE_RU, "excerpt": EXCERPT_RU}, "kg")
        self.assertIn("excerpt", str(caught.exception))

    def test_russian_title_from_the_model_is_rejected(self):
        title = "Все нейросети в одном месте: ChatGPT и Claude"
        with patch("content.translate._chat", side_effect=kg_fields_chat(title, EXCERPT_KG)):
            with self.assertRaises(translate.TranslateError) as caught:
                translate.translate_fields({"title": TITLE_RU, "excerpt": EXCERPT_RU}, "kg")
        self.assertIn("title", str(caught.exception))


class TranslateLangTests(TestCase):
    def test_short_kyrgyz_excerpt_is_saved_and_not_translated_again(self):
        p = post(title_ru=TITLE_RU, title_kg="", excerpt=EXCERPT_RU, content_kg=RU)
        self.assertEqual(i18n.state(p, "kg"), i18n.COPY)
        with patch("content.translate._chat", side_effect=kg_fields_chat(TITLE_KG, EXCERPT_KG)) as chat:
            self.assertEqual(translate.translate_lang(p, "kg"), "done")
        self.assertEqual(chat.call_count, 2)   # текст и заголовок с анонсом — по одному вызову
        p.refresh_from_db()
        self.assertEqual(p.excerpt_kg, EXCERPT_KG)
        self.assertEqual(p.title_kg, TITLE_KG)
        self.assertNotIn("errors", p.translations)
        self.assertEqual(i18n.state(p, "kg"), i18n.OK)
        # Сохранённый анонс без ң, ө, ү не считается «русским» — повторного (платного) перевода нет.
        self.assertFalse(i18n.excerpt_needs(p, "kg"))
        self.assertFalse(i18n.title_needs(p, "kg"))
        self.assertFalse(i18n.wants(p, "kg"))
