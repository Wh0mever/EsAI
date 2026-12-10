# -*- coding: utf-8 -*-
"""Неудачи мультстудии до видео — в журнале и в «Истории действий» (Fara, 10.12.2026).

Раньше кадр сцены, примерка, герой по описанию и отклонённое описание падали
без следа: человек видел ошибку, а в истории не оставалось ничего. Теперь каждая
такая неудача — строка журнала «не получилось» с сырой ошибкой; кредитов она
не стоит, и в ленте рядом с ней честно стоит всё, что было списано.
"""
from __future__ import annotations

import json
from contextlib import ExitStack
from unittest.mock import MagicMock, patch

from django.contrib.auth.models import AnonymousUser

from ai.models import GenerationLog
from cartoon import journal
from cartoon.models import CartoonProject, CartoonScene
from cartoon.pricing import shot_config
from cartoon.tasks import _frame_share, render_scene
from cartoon.tests_dock_api import MINI, DockBase
from cartoon.tests_line import MIXED, LineBase
from plans import history
from plans.models import TokenTransaction

GEMINI_BLOCK = "Gemini blocked this request through content moderation (block_reason: PROHIBITED_CONTENT)"
SEEDANCE_REAL_PERSON = ('video submit http 400: {"error":{"message":"HTTP 400: The request failed because the '
                        "input image 'content[1]' may contain real person.\"}}")


def _llm(payload):
    resp = MagicMock(status_code=200)
    resp.json.return_value = {"choices": [{"message": {"content": json.dumps(payload)}}]}
    return patch("cartoon.services.requests.post", return_value=resp)


class _Base(DockBase):
    def feed(self):
        return history.build(self.user)["items"]

    def rows(self, **filters):
        return list(GenerationLog.objects.filter(user=self.user, **filters).order_by("pk"))


class RenderJournalTests(_Base):
    def queue(self):
        scene = self.scene(self.project(model=MINI, resolution="480p", duration=5))
        response, _ = self.render(scene)
        self.assertEqual(response.status_code, 200, response.content)
        return scene

    def shoot(self, scene, *, frame_error="", video_error=""):
        def frame(preset, character, refs=None, aspect=""):
            if frame_error:
                raise RuntimeError(frame_error)
            return "cartoon/keyframes/new.png"

        def video(preset, keyframe, **kwargs):
            if video_error:
                raise RuntimeError(video_error)
            return "cartoon/scenes/new.mp4"

        fakes = [patch("cartoon.services.generate_keyframe", side_effect=frame),
                 patch("cartoon.tasks.generate_scene_video", side_effect=video),
                 patch("cartoon.director._ask", return_value={"prompt": "directed", "negative": ""}),
                 patch("cartoon.tasks.last_frame_of", return_value=""),
                 patch("cartoon.tasks._notify_scene"),
                 patch("cartoon.audio.remix_scene"),
                 patch("cartoon.tasks.remember_pair_video")]
        with ExitStack() as stack:
            for fake in fakes:
                stack.enter_context(fake)
            result = render_scene.apply(args=[scene.pk]).get()
        scene.refresh_from_db()
        return result

    def test_refused_frame_is_journaled_and_costs_nothing(self):
        scene = self.queue()
        self.assertEqual(self.shoot(scene, frame_error=GEMINI_BLOCK)["status"], "keyframe_failed")
        (log,) = self.rows()
        self.assertEqual((log.kind, log.source, log.status, log.scene_id), ("keyframe", "studio", "failed", scene.pk))
        self.assertIn("PROHIBITED_CONTENT", log.error)
        self.assertEqual((log.params["what"], log.params["preset"]), ("frame", scene.preset_id))
        # «Стоило бы» у кадра — его доля цены запуска, а не цена всей сцены (ревью 11.12).
        frame_share = _frame_share(shot_config(scene))
        self.assertTrue(0 < frame_share < scene.credits_planned, (frame_share, scene.credits_planned))
        self.assertEqual(log.credits_planned, frame_share)
        self.assertFalse(TokenTransaction.objects.filter(user=self.user).exists())
        (item,) = self.feed()
        self.assertEqual((item["kind"], item["area"], item["status"], item["credits"], item["error"]),
                         ("keyframe", "studio", "failed", 0, "moderation"))
        self.assertEqual(item["planned"], frame_share)

    def test_video_refusal_after_paid_frame_shows_both_lines(self):
        # Кадр оплачен и остаётся в сцене; видео отклонили из-за реального человека.
        scene = self.queue()
        self.assertEqual(self.shoot(scene, video_error=SEEDANCE_REAL_PERSON)["status"], "video_failed")
        frame_tx = TokenTransaction.objects.get(user=self.user)
        self.assertEqual(frame_tx.reason, "cartoon_keyframe")
        items = self.feed()
        self.assertEqual([(i["kind"], i["status"], i["credits"], i.get("error")) for i in items],
                         [("video", "failed", 0, "real_person"), ("keyframe", "done", frame_tx.delta, None)])
        # Журнал видео пишет сама съёмка — второй строки «кадр не получился» нет.
        self.assertEqual([r.kind for r in self.rows()], ["video"])

    def test_successful_shot_writes_no_failure(self):
        scene = self.queue()
        self.assertEqual(self.shoot(scene)["status"], "ready")
        self.assertEqual([(r.kind, r.status) for r in self.rows()], [("video", "delivered")])
        self.assertEqual([i["source"] for i in self.feed()], ["credits", "credits"])

    def test_rejected_description_is_journaled(self):
        project = self.project(model=MINI, resolution="480p", duration=5)
        scene = CartoonScene.objects.create(project=project, preset=self.presets["s20-5-720"],
                                            custom_text="снимите известного певца", status=CartoonScene.STATUS_NEW)
        with _llm({"ok": False, "reason": "Запрос содержит имена реальных людей, что не допускается."}), \
                patch("cartoon.services.generate_keyframe") as frame, patch("cartoon.tasks._notify_scene"):
            result = render_scene.apply(args=[scene.pk]).get()
        self.assertEqual(result["status"], "custom_rejected")
        frame.assert_not_called()
        (log,) = self.rows()
        self.assertEqual((log.kind, log.params["what"], log.prompt), ("keyframe", "scene", "снимите известного певца"))
        self.assertTrue(log.error.startswith("описание отклонено: "), log.error)
        (item,) = self.feed()
        self.assertEqual((item["kind"], item["error"], item["credits"], item["text"]),
                         ("video", "real_person", 0, "снимите известного певца"))

    def test_our_outage_on_the_description_is_not_blamed_on_the_person(self):
        # Ревью 11.12: OpenRouter ответил 402 (кончился НАШ счёт) — это не «описание не подошло».
        project = self.project(model=MINI, resolution="480p", duration=5)
        scene = CartoonScene.objects.create(project=project, preset=self.presets["s20-5-720"],
                                            custom_text="кот летит на ракете", status=CartoonScene.STATUS_NEW)
        broke = MagicMock(status_code=402, text='{"error":{"message":"Insufficient credits","code":402}}')
        with patch("cartoon.services.requests.post", return_value=broke), \
                patch("cartoon.services.generate_keyframe") as frame, patch("cartoon.tasks._notify_scene"):
            result = render_scene.apply(args=[scene.pk]).get()
        self.assertEqual(result["status"], "custom_failed")
        frame.assert_not_called()
        (log,) = self.rows()
        self.assertTrue(log.error.startswith("сбой сервиса при разборе описания: "), log.error)
        self.assertIn("402", log.error)
        (item,) = self.feed()
        self.assertEqual((item["status"], item["error"], item["credits"]), ("failed", "service", 0))

    def test_scene_without_hero_is_journaled(self):
        project = CartoonProject.objects.create(user=self.user, character=None)
        scene = CartoonScene.objects.create(project=project, preset=self.presets["s20-5-720"],
                                            status=CartoonScene.STATUS_NEW)
        self.assertEqual(render_scene.apply(args=[scene.pk]).get()["status"], "no_character")
        (item,) = self.feed()
        self.assertEqual((item["kind"], item["status"], item["error"]), ("video", "failed", "no_character"))


class RequestJournalTests(_Base):
    def test_try_on_refusal(self):
        preset = self.presets["s20-5-720"]
        with patch("cartoon.services.generate_keyframe", side_effect=RuntimeError(GEMINI_BLOCK)):
            response = self.client.post(f"/api/cartoon/presets/{preset.pk}/try-on/",
                                        {"character_id": self.hero.pk}, format="json")
        self.assertEqual(response.status_code, 422, response.content)
        (log,) = self.rows()
        self.assertEqual((log.kind, log.params), ("keyframe", {"what": "tryon", "preset": preset.pk,
                                                               "character": self.hero.pk}))
        (item,) = self.feed()
        self.assertEqual((item["kind"], item["title"], item["text"], item["error"]),
                         ("tryon", preset.title, "Лис", "moderation"))

    def test_hero_from_description_refusal(self):
        blocked = MagicMock(status_code=400, text=GEMINI_BLOCK)
        with patch("ai.handlers._openrouter_config", return_value={"base_url": "http://x", "api_key": "k"}), \
                patch("requests.post", return_value=blocked):
            response = self.client.post("/api/cartoon/characters/generate/",
                                        {"prompt": "моя одноклассница Аня"}, format="json")
        self.assertEqual(response.status_code, 422, response.content)
        (log,) = self.rows()
        self.assertEqual((log.kind, log.params["what"], log.prompt), ("image", "character", "моя одноклассница Аня"))
        self.assertGreater(log.credits_planned, 0)
        (item,) = self.feed()
        self.assertEqual((item["kind"], item["text"], item["credits"], item["error"]),
                         ("character", "моя одноклассница Аня", 0, "moderation"))

    def test_own_scene_frame_rejected(self):
        project = self.project(model=MINI, resolution="480p", duration=5)
        scene = CartoonScene.objects.create(project=project, preset=self.presets["s20-5-720"],
                                            custom_text="драка на улице")
        with _llm({"ok": False, "reason": "Запрос содержит насилие."}):
            response = self.client.post(f"/api/cartoon/scenes/{scene.pk}/frame/", {}, format="json")
        self.assertEqual(response.status_code, 400, response.content)
        (log,) = self.rows()
        self.assertEqual((log.kind, log.scene_id, log.params["what"]), ("keyframe", scene.pk, "frame"))
        self.assertTrue(log.error.startswith("описание отклонено: "), log.error)
        (item,) = self.feed()
        self.assertEqual((item["kind"], item["error"], item["text"]), ("keyframe", "sensitive", "драка на улице"))


class JournalSafetyTests(_Base):
    def test_guest_is_not_journaled(self):
        journal.failed_attempt(AnonymousUser(), what=journal.WHAT_TRYON, error="x")
        self.assertFalse(GenerationLog.objects.exists())

    def test_broken_journal_never_breaks_the_flow(self):
        with patch.object(GenerationLog.objects, "create", side_effect=RuntimeError("db down")):
            journal.failed_attempt(self.user, what=journal.WHAT_FRAME, error="x")
        self.assertFalse(GenerationLog.objects.exists())

    def test_failure_is_written_once_and_already_closed(self):
        # Одна вставка сразу «не получилось»: строку «отправляется» обход довоза
        # счёл бы «запрос ушёл, ответа нет» и отправил в разбор (ревью 11.12).
        with patch("ai.genlog.Entry.failed") as second_write:
            journal.failed_attempt(self.user, what=journal.WHAT_FRAME, error="boom", planned=7)
        second_write.assert_not_called()
        log = GenerationLog.objects.get()
        self.assertEqual((log.status, log.error, log.credits_planned, log.needs_review),
                         (GenerationLog.STATUS_FAILED, "boom", 7, False))
        self.assertEqual([s["stage"] for s in log.stages], ["failed"])
        self.assertNotIn(log.status, GenerationLog.OPEN_STATES)


class AfterChargeTests(LineBase):
    """Сбой ПОСЛЕ списания и «готова» (ревью 11.12): сцена выдана и оплачена —
    голос не выбрасывается, журнал не пишет её «не выданной»."""

    def test_timeout_right_after_the_charge_keeps_the_scene_delivered(self):
        from celery.exceptions import SoftTimeLimitExceeded

        from ai import genlog

        scene = self.fresh()
        self.render(scene)
        original = genlog.Entry.delivered
        calls = []

        def flaky(entry, **kwargs):
            calls.append(entry.row.kind)
            if len(calls) == 1:
                raise SoftTimeLimitExceeded()
            return original(entry, **kwargs)

        with patch.object(genlog.Entry, "delivered", flaky):
            seen = self.voiced(scene)
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertEqual(calls[0], "video")
        scene.refresh_from_db()
        self.assertEqual((scene.status, scene.mixed_video), (CartoonScene.STATUS_READY, MIXED))
        # Сведённый ролик и голос выданной сцены не удалены.
        self.assertNotIn(MIXED, self.dropped)
        self.assertTrue(self.line_row(scene).exists())
        video = GenerationLog.objects.get(scene_id=scene.pk, kind="video")
        self.assertEqual((video.status, video.credits_charged),
                         (GenerationLog.STATUS_DELIVERED, scene.shot_video_credits))
        self.assertEqual(self.voice_log(scene).get().status, GenerationLog.STATUS_DELIVERED)
        self.assertEqual([i for i in history.build(self.user)["items"] if i["status"] == "failed"], [])
