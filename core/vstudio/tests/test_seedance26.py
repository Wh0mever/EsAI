# -*- coding: utf-8 -*-
"""Seedance 2.6 в видеостудии и мультстудии. Спека — из каталога OpenRouter 28.12.2026."""
from decimal import Decimal
from unittest import mock

from django.test import TestCase

from ai import video_cost
from ai.models import GPTModels
from cartoon import pricing as cp
from vstudio import caps

S26 = "bytedance/seedance-2.6"
FLASH = "bytedance/seedance-2.6-flash"
SPEC = {
    "id": S26,
    "supported_durations": [-1, *range(4, 31)],
    "supported_resolutions": ["720p", "1080p", "4K"],
    "supported_aspect_ratios": ["16:9", "4:3", "1:1", "3:4", "9:16", "21:9"],
    "supported_sizes": ["1280x720", "1112x834", "960x960", "834x1112", "720x1280", "1470x630",
                        "1920x1080", "1440x1080", "1080x1080", "1080x1440", "1080x1920", "2520x1080",
                        "3840x2160", "2880x2160", "2160x2160", "2160x2880", "2160x3840", "5040x2160"],
    "supported_frame_images": ["first_frame", "last_frame"],
    "generate_audio": True, "seed": True,
    "pricing_skus": {"video_tokens": "0.0000117", "video_tokens_1080p": "0.0000128", "video_tokens_4k": "0.0000052",
                     "video_tokens_without_audio": "0.0000117", "video_tokens_with_video_input": "0.000007"},
    "allowed_passthrough_parameters": ["watermark", "output_format", "omni_reference_task_type"],
}


class Seedance26Tests(TestCase):
    def setUp(self):
        self.model = GPTModels.objects.create(
            name="Seedance 2.6", openrouter_id=S26, category="video", max_tokens=4096,
            markup_coefficient=Decimal("1"), is_active=True, sort_order=1, vstudio_enabled=True)
        p = mock.patch("ai.handlers._openrouter_video_catalog", return_value=SPEC)
        p.start()
        self.addCleanup(p.stop)

    def test_studio_knows_the_model(self):
        c = caps.for_model(self.model)
        self.assertEqual((c.kind, c.durations, c.resolutions), ("video", tuple(range(4, 31)), ("720p", "1080p", "4K")))
        self.assertEqual(c.frames, frozenset({"first_frame", "last_frame"}))
        self.assertTrue(c.audio)
        self.assertEqual(c.max_image_refs, 0)  # референсы — после живой пробы

    def test_provider_cost_grows_with_quality(self):
        got = [round(video_cost.provider_cost_usd(SPEC, r, 5, aspect="16:9"), 3) for r in ("720p", "1080p", "4K")]
        self.assertEqual(got, [1.274, 3.136, 5.097])
        self.assertGreater(video_cost.provider_cost_usd(SPEC, "720p", 5, aspect="21:9"),
                           video_cost.provider_cost_usd(SPEC, "720p", 5, aspect="16:9"))

    def test_cartoon_dock_after_25(self):
        GPTModels.objects.create(name="Seedance 2.5", openrouter_id="bytedance/seedance-2.5", category="video",
                                 max_tokens=4096, markup_coefficient=Decimal("1"), is_active=True, sort_order=9)
        self.assertEqual([m.openrouter_id for m in cp.offered_models()], ["bytedance/seedance-2.5", S26])
        self.assertEqual(cp.short_name(self.model), "Seedance 2.6")

    def test_flash(self):
        flash = GPTModels.objects.create(name="Seedance 2.6 Flash", openrouter_id=FLASH, category="video", max_tokens=4096,
                                         markup_coefficient=Decimal("1"), is_active=True, sort_order=2,
                                         vstudio_enabled=True)
        spec = {**SPEC, "id": FLASH, "supported_resolutions": ["720p", "1080p"], "supported_sizes": SPEC["supported_sizes"][:12],
                "pricing_skus": {"video_tokens": "0.0000047", "video_tokens_1080p": "0.0000042"}}
        with mock.patch("ai.handlers._openrouter_video_catalog", return_value=spec):
            c = caps.for_model(flash)
        self.assertEqual((c.family, c.resolutions, c.max_image_refs), ("seedance25", ("720p", "1080p"), 0))
        got = [round(video_cost.provider_cost_usd(spec, r, 5, aspect="16:9"), 3) for r in ("720p", "1080p")]
        self.assertEqual(got, [0.512, 1.029])
        self.assertEqual([m.openrouter_id for m in cp.offered_models()], [FLASH, S26])
        self.assertEqual(cp.short_name(flash), "Seedance 2.6 Flash")

    def test_cartoon_480p_becomes_720p(self):
        found = cp.model_caps(self.model)
        self.assertEqual(cp.clamp_resolution(found.resolutions, "480p"), "720p")
