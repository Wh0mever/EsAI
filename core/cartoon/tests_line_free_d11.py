# -*- coding: utf-8 -*-
"""Бесплатная озвучка (цены 0 в админке): голос героя всё равно ставится при съёмке.

Fara 10.12.2026: «по умолчанию опять не понятно озвучивает». С 05.12 обе цены
озвучки в админке — 0, а съёмка считала «0 кр за голос» отказом от голоса:
ElevenLabs не звали, и в ролике оставалась речь самой модели. Держим здесь:
бесплатный голос синтезируется, ложится в сцену и в журнал и ничего не списывает;
описание, выключенный режим, сбой провайдера и повтор тех же слов ведут себя как
раньше; цена, показанная на «Снять», остаётся ценой списания.
Платных вызовов нет: TTS и ffmpeg подменены (как в tests_line).
"""
from __future__ import annotations

from unittest.mock import MagicMock

from adminapi.runtime import set_runtime
from ai.models import GenerationLog
from cartoon import audio
from cartoon.models import CartoonScene
from cartoon.tests_line import DESCRIPTION, LINE, MIXED, NOT_SPEECH, LineBase


def _prices(per_1k: int, minimum: int) -> None:
    set_runtime("studio_voice_credits_per_1k", per_1k)
    set_runtime("studio_voice_min_credits", minimum)


class FreeVoiceShotTests(LineBase):
    def setUp(self):
        super().setUp()
        _prices(0, 0)

    def test_free_voice_is_voiced_on_the_shot_and_costs_nothing(self):
        scene = self.fresh()
        self.render(scene)
        self.assertEqual((scene.credits_planned, scene.shot_voice_credits), (35, 0))
        seen = self.voiced(scene)
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertEqual(self.tts.call_count, 1)
        self.assertEqual(self.tts.call_args.args, (LINE, "voice-f1"))
        self.assertEqual(self.charges("cartoon_voice"), [])
        self.assertEqual(self.balance(), 10000 - 35)
        track = self.line_row(scene).get()
        self.assertEqual((track.text, track.voice_id, track.credits_spent), (LINE, "voice-f1", 0))
        self.assertEqual((scene.mixed_video, scene.speech_start, scene.speech_end), (MIXED, 1.0, 3.0))
        log = self.voice_log(scene).get()
        self.assertEqual((log.status, log.credits_charged), (GenerationLog.STATUS_DELIVERED, 0))
        self.assertTrue(log.result_url)
        self.assertEqual(self.row(scene)["line_voice"]["voice_id"], "voice-f1")

    def test_free_voice_needs_no_spare_credits(self):
        scene = self.fresh()
        self.render(scene)
        self.user.token_balance = 35    # ровно кадр и видео
        self.user.save(update_fields=["token_balance"])
        seen = self.voiced(scene)
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertEqual(self.tts.call_count, 1)
        self.assertEqual(self.balance(), 0)
        self.assertTrue(self.line_row(scene).exists())

    def test_description_is_not_voiced_even_when_free(self):
        scene = self.fresh(DESCRIPTION)
        self.render(scene)
        seen = self.voiced(scene, director_answer=NOT_SPEECH)
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertEqual(self.tts.call_count, 0)
        self.assertFalse(self.line_row(scene).exists())
        self.assertFalse(self.voice_log(scene).exists())
        self.assertEqual(scene.mixed_video, "")

    def test_mode_off_still_means_the_model_voice(self):
        set_runtime(audio.LINE_MODE_KEY, "off")
        scene = self.fresh()
        self.render(scene)
        seen = self.voiced(scene)
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertEqual((self.tts.call_count, self.mix.call_count), (0, 0))
        self.assertFalse(self.line_row(scene).exists())

    def test_provider_failure_keeps_the_scene_and_is_journalled(self):
        scene = self.fresh()
        self.render(scene)
        seen = self.voiced(scene, tts=MagicMock(side_effect=audio.AudioProviderError("http 500", status=500)))
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertFalse(self.line_row(scene).exists())
        self.assertEqual((scene.status, scene.mixed_video), (CartoonScene.STATUS_READY, ""))
        self.assertEqual(self.voice_log(scene).get().status, GenerationLog.STATUS_FAILED)
        self.assertEqual(self.balance(), 10000 - 35)

    def test_reshoot_with_the_same_words_reuses_the_free_line(self):
        scene = self.fresh()
        self.render(scene)
        self.voiced(scene)
        first = self.line_row(scene).get()
        response, _ = self.reshoot(scene)
        self.assertEqual(response.status_code, 200, response.content)
        seen = self.voiced(scene, window=(2.0, 4.0))
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertEqual(self.tts.call_count, 0)
        track = self.line_row(scene).get()
        self.assertEqual((track.pk, track.start_sec), (first.pk, 2.0))
        self.assertEqual((scene.mixed_video, scene.speech_start), (MIXED, 2.0))
        self.assertEqual(self.voice_log(scene).count(), 1)

    def test_new_words_get_a_new_free_voice(self):
        scene = self.fresh()
        self.render(scene)
        self.voiced(scene)
        r = self.client.patch(f"/api/cartoon/scenes/{scene.pk}/", {"dialogue": "Новая реплика"}, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        self.reshoot(scene)
        self.voiced(scene)
        self.assertEqual(self.tts.call_args.args[0], "Новая реплика")
        track = self.line_row(scene).get()
        self.assertEqual((track.text, track.credits_spent), ("Новая реплика", 0))
        self.assertEqual(self.charges("cartoon_voice"), [])
        self.assertEqual(scene.mixed_video, MIXED)


class PriceAtLaunchTests(LineBase):
    def test_paid_at_launch_is_charged_even_if_the_voice_became_free(self):
        """Цена с кнопки «Снять» — цена списания, как и раньше."""
        _prices(20, 5)
        scene = self.fresh()
        self.render(scene)
        self.assertEqual(scene.shot_voice_credits, 5)
        _prices(0, 0)
        seen = self.voiced(scene)
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertEqual(self.charges("cartoon_voice"), [5])
        self.assertEqual(self.line_row(scene).get().credits_spent, 5)

    def test_paid_voice_without_a_price_at_launch_is_still_not_made(self):
        """Платная озвучка без суммы на кнопке — по-прежнему голос модели: её никто не оплатил."""
        scene = self.fresh()
        self.render(scene)
        CartoonScene.objects.filter(pk=scene.pk).update(shot_voice_credits=0, credits_planned=35)
        scene.refresh_from_db()
        seen = self.voiced(scene)
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertEqual((self.tts.call_count, self.charges("cartoon_voice")), (0, []))
        self.assertFalse(self.line_row(scene).exists())
