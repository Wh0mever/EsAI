# -*- coding: utf-8 -*-
"""Seedance 2.5 Flash в доке мультстудии (Fara 09.12.2026: новые модели OpenRouter)."""
from decimal import Decimal

from django.test import TestCase

from ai.models import GPTModels
from cartoon import pricing as cp

FLASH = "bytedance/seedance-2.5-flash"


def _video(orid: str, name: str, order: int = 10) -> GPTModels:
    return GPTModels.objects.create(name=name, openrouter_id=orid, category="video",
                                    markup_coefficient=Decimal("1.5"), max_tokens=4096, is_active=True,
                                    sort_order=order)


class SeedanceFlashDockTests(TestCase):
    def setUp(self):
        _video("bytedance/seedance-2.5", "Seedance 2.5", 10)
        _video(FLASH, "Seedance 2.5 Flash", 11)
        _video("bytedance/seedance-2.0-mini", "Seedance 2.0 Mini", 12)
        _video("bytedance/seedance-2.0", "Seedance 2.0", 13)
        # HappyWan — видео, но не Seedance: мультстудия шлёт фото героя, его у HappyWan не пробовали.
        _video("alibaba/happywan-prime", "HappyWan Prime", 1)

    def test_flash_is_offered_between_20_and_25(self):
        self.assertEqual([m.openrouter_id for m in cp.offered_models()],
                         ["bytedance/seedance-2.0-mini", "bytedance/seedance-2.0", FLASH, "bytedance/seedance-2.5"])

    def test_short_name(self):
        self.assertEqual(cp.short_name(GPTModels.objects.get(openrouter_id=FLASH)), "Seedance 2.5 Flash")

    def test_switched_off_flash_is_not_offered(self):
        GPTModels.objects.filter(openrouter_id=FLASH).update(is_active=False)
        self.assertNotIn(FLASH, [m.openrouter_id for m in cp.offered_models()])
