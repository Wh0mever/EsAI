# -*- coding: utf-8 -*-
"""Новые модели Fara 09.12.2026: рисующие id Google без слова «image».

google/gemini-nano-banana-3 (и 2.1) — первые модели картинок, у которых в id нет
«image». Чат узнаёт рисующую модель по id (ai.handlers._is_image_gen_model): без
правки Nano Banana 3 ушла бы как текстовая модель — без modalities и без картинки.
"""
from django.test import SimpleTestCase

from . import handlers


class ImageGenDetectionTests(SimpleTestCase):
    def test_nano_banana_ids_without_image_word_draw(self):
        for mid in ("google/gemini-nano-banana-3", "google/gemini-nano-banana-2.1",
                    "google/gemini-nano-banana-2.1:batch", "Google/Gemini-Nano-Banana-3"):
            self.assertTrue(handlers._is_image_gen_model(mid), mid)
            self.assertTrue(handlers._is_any_image_model(mid), mid)

    def test_old_image_ids_still_draw(self):
        for mid in ("google/gemini-2.5-flash-image", "google/gemini-3.1-flash-image",
                    "google/gemini-3-pro-image-preview"):
            self.assertTrue(handlers._is_image_gen_model(mid), mid)

    def test_text_and_video_models_do_not_draw(self):
        for mid in ("google/gemini-3.5-flash", "openai/gpt-5.4-mini", "bytedance/seedance-2.5-flash",
                    "alibaba/happywan-prime", "", None):
            self.assertFalse(handlers._is_image_gen_model(mid), mid)
