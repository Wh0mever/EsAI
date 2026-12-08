# -*- coding: utf-8 -*-
"""Цифра приветственного окна: «Создать героя · N кредитов» = цена примерки на карточках."""
from decimal import Decimal
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIRequestFactory

from ai.models import GPTModels
from cartoon.models import CartoonPreset
from cartoon.views import StartView

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "studio-start-tests"}}


def _model(name):
    return GPTModels.objects.create(name=name, openrouter_id=f"test/{name}", max_tokens=1000,
                                    markup_coefficient=Decimal("4"))


@override_settings(CACHES=CACHES)
class StartViewTests(TestCase):
    def setUp(self):
        cache.clear()
        self.image_model = _model("img")

    def _get(self):
        return StartView.as_view()(APIRequestFactory().get("/api/cartoon/start/"))

    def _preset(self, slug, **kw):
        defaults = dict(title=slug, is_active=True, scene_prompt="x", image_model=self.image_model,
                        video_model=self.image_model, preview_video="cartoon/previews/x.mp4")
        defaults.update(kw)
        return CartoonPreset.objects.create(slug=slug, **defaults)

    def test_no_scenes_no_number(self):
        response = self._get()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.data, {"tryon_credits": None})

    def test_most_common_price_of_visible_scenes(self):
        for i in range(3):
            self._preset(f"a{i}")
        self._preset("odd")
        self._preset("hidden", is_active=False)
        self._preset("no-preview", preview_video="")
        prices = {"odd": 9, "hidden": 1, "no-preview": 1}
        with patch("cartoon.views._tryon_price", side_effect=lambda p: prices.get(p.slug, 5)):
            response = self._get()
        self.assertEqual(response.data, {"tryon_credits": 5})

    def test_cached_and_survives_a_broken_scene(self):
        self._preset("ok")
        self._preset("broken")

        def price(p):
            if p.slug == "broken":
                raise RuntimeError("нет себестоимости")
            return 7

        with patch("cartoon.views._tryon_price", side_effect=price):
            self.assertEqual(self._get().data, {"tryon_credits": 7})
        # Второй запрос — из кэша, даже если цены поменялись.
        with patch("cartoon.views._tryon_price", return_value=11):
            self.assertEqual(self._get().data, {"tryon_credits": 7})
