# -*- coding: utf-8 -*-
"""D15 (жалоба 15.12): «герой выговаривает неправильно, переисправление дорогое, опять то же».

Пересъёмка и «Озвучить» с теми же словами тем же голосом клали прежнюю дорожку — исправить
произношение было нечем, кроме смены слов или голоса. Теперь есть «Новый дубль» (retake) за
цену голоса, а русская фраза с кыргызскими именами не уходит в кыргызскую модель.
"""
from unittest.mock import patch

from django.test import SimpleTestCase, override_settings

from cartoon import audio
from cartoon.tests_line import LineApiTests, LineBase


class RetakeTests(LineBase):
    post = LineApiTests.post

    def test_same_words_without_retake_stay_free(self):
        scene = self.ready()
        self.post(scene)
        response = self.post(scene)
        self.assertEqual(response.status_code, 200, response.content)
        self.assertEqual(self.charges("cartoon_voice"), [5])

    def test_retake_voices_the_same_words_again_for_the_voice_price(self):
        scene = self.ready()
        first = self.post(scene)
        self.assertEqual(first.status_code, 201, first.content)
        old_id = self.line_row(scene).get().pk
        response = self.post(scene, {"retake": True})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.tts.call_count, 1)
        self.assertEqual(self.charges("cartoon_voice"), [5, 5])
        line = self.line_row(scene).get()
        self.assertNotEqual(line.pk, old_id)
        self.assertEqual(line.text, scene.dialogue.strip())
        self.assertTrue(self.voice_log(scene).filter(status="delivered").count() >= 2)

    def test_retake_keeps_the_hero_voice(self):
        scene = self.ready()
        self.post(scene, {"voice_id": "voice-m1"})
        response = self.post(scene, {"retake": True})
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.line_row(scene).get().voice_id, "voice-m1")

    def test_retake_without_credits_is_refused_before_the_provider(self):
        scene = self.ready()
        self.post(scene)
        self.user.token_balance = 4
        self.user.save(update_fields=["token_balance"])
        response = self.post(scene, {"retake": True})
        self.assertEqual(response.status_code, 402, response.content)
        self.assertEqual(self.tts.call_count, 0)
        self.assertEqual(self.charges("cartoon_voice"), [5])

    def test_retake_string_flag_is_accepted_and_junk_is_not(self):
        scene = self.ready()
        self.post(scene)
        self.assertEqual(self.post(scene, {"retake": "no"}).status_code, 200)
        self.assertEqual(self.post(scene, {"retake": "true"}).status_code, 201)


class LanguageTests(SimpleTestCase):
    def test_russian_phrase_with_kyrgyz_names_looks_russian(self):
        self.assertTrue(audio.looks_russian("Эльмар братик!!! Айлин наверное ещё дома сидит ждёт нас!"))
        self.assertTrue(audio.looks_russian("А папу и маму я сильно люблю"))

    def test_kyrgyz_phrases_do_not_look_russian(self):
        for text in ("кандайсыз тая ата тай эне", "Өзүң кандайсың", "Мен сени сагындым, апа", "Үйдүн тамы бийик", ""):
            self.assertFalse(audio.looks_russian(text), text)

    def _body(self, text, lang):
        with patch("cartoon.audio._speak", return_value=b"mp3") as speak:
            audio.tts(text, "v1", lang=lang)
        return speak.call_args.args

    @override_settings(ELEVENLABS_API_KEY="k", ELEVENLABS_KY_MODEL="eleven_v3",
                       ELEVENLABS_TTS_MODEL="eleven_multilingual_v2")
    def test_director_ky_on_russian_text_goes_to_the_usual_model(self):
        args = self._body("Эльмар братик! Айлин наверное ещё дома", "ky")
        self.assertEqual((args[2], args[3]), ("eleven_multilingual_v2", None))

    @override_settings(ELEVENLABS_API_KEY="k", ELEVENLABS_KY_MODEL="eleven_v3",
                       ELEVENLABS_TTS_MODEL="eleven_multilingual_v2")
    def test_director_ky_on_kyrgyz_text_without_letters_stays_kyrgyz(self):
        args = self._body("кандайсыз тая ата тай эне", "ky")
        self.assertEqual((args[2], args[3]), ("eleven_v3", "ky"))
