"""Fara 11.12: «когда отправляют промпт, берёт только половину, остальное исчезает».

Своя сцена теряла текст трижды: поле молча резало описание до 300 знаков, разбор
ужимал его до 1–2 фраз кадра и одной фразы движения, а режиссёр получал только
кадр — события, которые описал человек, до видеомодели не доходили вовсе.
"""
from __future__ import annotations

import json
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from cartoon import director, services
from cartoon.models import CartoonScene
from cartoon.tests_dock_api import MINI, S20, DockBase
from cartoon.tests_render_safety import CACHES, _Base, _run_render, _user
from cartoon.views import _custom_text

FRAME = "The character stands at the edge of a dark forest at night, holding a lantern, fog on the ground."
MOTION = ("A pale ghost slowly floats out from behind a tree. The character drops the lantern and gasps. "
          "The lantern rolls and goes out. The character runs back along the path while the camera follows.")
USER_TEXT = ("Ночью герой стоит у тёмного леса с фонарём, по земле туман. Из-за дерева медленно выплывает "
             "бледный призрак. Герой роняет фонарь и ахает, фонарь катится и гаснет, герой убегает по тропинке.")


def _llm(content: dict, captured: list):
    def post_chat(body, **kwargs):
        captured.append(body)
        r = MagicMock(status_code=200)
        r.json.return_value = {"choices": [{"message": {"content": json.dumps(content, ensure_ascii=False)}}]}
        return r
    return post_chat


class CustomTextLimitTests(SimpleTestCase):
    def test_two_thousand_chars_accepted_longer_explained(self):
        self.assertEqual(services.CUSTOM_TEXT_MAX, 2000)
        text, error = _custom_text("я" * 2000)
        self.assertEqual((len(text), error), (2000, ""))
        text, error = _custom_text("я" * 2001)
        self.assertEqual(text, "")
        self.assertIn("2000", error)

    def test_old_ceiling_is_gone(self):
        text, error = _custom_text(USER_TEXT * 2)
        self.assertGreater(len(text), 300)
        self.assertEqual(error, "")


class FormCustomSceneTests(SimpleTestCase):
    def form(self, text, answer):
        captured = []
        with patch("cartoon.services._openrouter_config", return_value={"base_url": "http://x", "api_key": "k"}), \
                patch("ai.service_llm.post_chat", side_effect=_llm(answer, captured)):
            data = services.form_custom_scene(text)
        return data, captured[0]

    def test_whole_description_reaches_the_model_and_details_are_kept(self):
        long_text = (USER_TEXT + " ") * 8
        self.assertGreater(len(long_text.strip()), 1000)
        self.assertLessEqual(len(long_text.strip()), services.CUSTOM_TEXT_MAX)
        data, body = self.form(long_text, {"ok": True, "title": "Призрак", "scene": FRAME, "motion": MOTION})
        sent = body["messages"][1]["content"]
        self.assertEqual(sent, long_text.strip())
        system = body["messages"][0]["content"]
        self.assertIn("Keep EVERY concrete detail", system)
        self.assertIn("up to 6 sentences", system)
        self.assertIn("scary", system)
        self.assertGreaterEqual(body["max_tokens"], 1500)
        self.assertEqual((data["scene"], data["motion"]), (FRAME, MOTION))

    def test_long_motion_kept_and_clipped_on_a_sentence(self):
        motion = " ".join(f"Event number {i} happens slowly and clearly in the frame." for i in range(60))
        self.assertGreater(len(motion), services.CUSTOM_MOTION_MAX)
        data, _ = self.form(USER_TEXT, {"ok": True, "title": "t", "scene": FRAME, "motion": motion})
        self.assertGreater(len(data["motion"]), 800)
        self.assertLessEqual(len(data["motion"]), services.CUSTOM_MOTION_MAX)
        self.assertTrue(data["motion"].endswith("."), data["motion"][-40:])


class ClipTextTests(SimpleTestCase):
    def test_short_text_untouched_but_spaces_collapsed(self):
        self.assertEqual(director.clip_text("a  b\n c", 100), "a b c")

    def test_cuts_on_sentence_end(self):
        text = "One two three. Four five six. Seven eight nine ten eleven."
        self.assertEqual(director.clip_text(text, 40), "One two three. Four five six.")

    def test_cuts_on_word_when_no_sentence_end_near(self):
        text = "word " * 50
        out = director.clip_text(text, 33)
        self.assertLessEqual(len(out), 33)
        self.assertTrue(out.endswith("word"), out)


class PromptCapTests(SimpleTestCase):
    def test_cap_follows_model_table(self):
        self.assertEqual(director.prompt_cap(S20), 3000)
        self.assertEqual(director.prompt_cap(MINI), 3000)
        self.assertEqual(director.prompt_cap("unknown/model"), 1800)
        self.assertEqual(director.prompt_cap(None), 1800)

    def test_smaller_vendor_limits_win(self):
        from vstudio.caps import FAMILIES, MODELS

        for ref, (family, _) in MODELS.items():
            hard = FAMILIES[family].prompt_hard_chars
            self.assertEqual(director.prompt_cap(ref), min(3000, hard), ref)


class DirectorCustomSceneTests(DockBase):
    def custom_scene(self, **extra):
        project = self.project(model=MINI)
        return CartoonScene.objects.create(project=project, preset=self.presets["s20-5-720"],
                                           custom_text=USER_TEXT, custom_prompt=FRAME, custom_motion=MOTION,
                                           **extra)

    def ask(self, scene, answer, model_ref=None):
        captured = {}

        def fake_ask(payload):
            captured["payload"] = payload
            return answer

        with patch("cartoon.director._ask", side_effect=fake_ask):
            data = director.compose(scene, self.hero, services.preset_for_scene(scene), 10, model_ref=model_ref)
        return data, captured["payload"]

    def test_director_sees_events_and_the_users_own_words(self):
        scene = self.custom_scene()
        _, payload = self.ask(scene, {"prompt": "0-4s ...", "negative": ""}, model_ref=MINI)
        self.assertIn(FRAME, payload)
        # Раньше сюда доходил только кадр: призрак, фонарь и бегство терялись.
        self.assertIn(MOTION, payload)
        self.assertIn(USER_TEXT, payload)
        self.assertIn("Prompt length: at most 2400 characters", payload)

    def test_library_scene_keeps_the_old_budget(self):
        scene = self.scene(self.project(model=MINI))
        _, payload = self.ask(scene, {"prompt": "p", "negative": ""}, model_ref=MINI)
        self.assertIn("Prompt length: at most 1200 characters", payload)
        self.assertNotIn("own description", payload)

    def test_prompt_clipped_to_model_cap_on_a_sentence(self):
        scene = self.custom_scene()
        long_prompt = " ".join(f"{i}-{i + 1}s the character does action number {i} in the fog." for i in range(120))
        self.assertGreater(len(long_prompt), 5000)
        data, _ = self.ask(scene, {"prompt": long_prompt, "negative": ""}, model_ref=MINI)
        self.assertLessEqual(len(data["prompt"]), 3000)
        self.assertGreater(len(data["prompt"]), 2500)
        self.assertTrue(data["prompt"].endswith("."))
        data, _ = self.ask(scene, {"prompt": long_prompt, "negative": ""}, model_ref="unknown/model")
        self.assertLessEqual(len(data["prompt"]), 1800)

    def test_fallback_without_director_keeps_the_events(self):
        scene = self.custom_scene()
        data = director.fallback(scene, self.hero, services.preset_for_scene(scene), 10, model_ref=MINI)
        self.assertIn(MOTION, data["prompt"])

    def test_render_passes_the_shot_model(self):
        scene = self.custom_scene()
        with patch("cartoon.director.compose", return_value={"prompt": "p", "negative": "n",
                                                             "line_is_speech": True, "voice": {}}) as compose:
            director.ensure_video_prompt(scene, self.hero, services.preset_for_scene(scene), 10, model_ref=MINI)
        self.assertEqual(compose.call_args.kwargs.get("model_ref"), MINI)


    def test_unsaid_tail_survives_the_clip(self):
        # Реплика — описание: «Nobody speaks» не даёт видеомодели прочесть его вслух. Подрезка
        # слишком длинного ответа режиссёра не должна его съесть.
        scene = self.custom_scene(dialogue="он бежит и кричит от страха")
        long_prompt = " ".join(f"{i}-{i + 1}s the character does action number {i} in the fog." for i in range(120))
        data, _ = self.ask(scene, {"prompt": long_prompt, "negative": "", "line_is_speech": False}, model_ref=MINI)
        self.assertFalse(data["line_is_speech"])
        self.assertLessEqual(len(data["prompt"]), 3000)
        self.assertTrue(data["prompt"].endswith("Nobody speaks, ambient sound only."), data["prompt"][-80:])

    def test_judge_lines_keeps_the_last_beat_and_the_tail(self):
        long_prompt = " ".join(f"{i}-{i + 1}s the character does action number {i} in the fog." for i in range(45))
        self.assertGreater(len(long_prompt), 1800)
        scene = self.custom_scene(dialogue="он бежит и кричит от страха", video_prompt=long_prompt)
        with patch("cartoon.director._ask_lines", return_value={"lines": [{"n": 1, "line_is_speech": False}]}):
            director.judge_lines([scene])
        scene.refresh_from_db()
        self.assertFalse(scene.dialogue_is_speech)
        self.assertTrue(scene.video_prompt.endswith("Nobody speaks, ambient sound only."))
        self.assertIn("action number 44 in the fog.", scene.video_prompt)
        self.assertLessEqual(len(scene.video_prompt), 3000)

    def test_fallback_keeps_the_line_and_style_after_a_long_description(self):
        scene = self.custom_scene(dialogue="Привет, я здесь!")
        scene.custom_motion = " ".join(f"Event number {i} happens slowly and clearly in the frame." for i in range(80))
        preset = services.preset_for_scene(scene)
        preset.style_prompt = "Soft 3D cartoon style, warm light."
        data = director.fallback(scene, self.hero, preset, 10, model_ref=MINI)
        self.assertLessEqual(len(data["prompt"]), 3000)
        self.assertIn('The character says: "Привет, я здесь!"', data["prompt"])
        self.assertTrue(data["prompt"].endswith("Soft 3D cartoon style, warm light."), data["prompt"][-80:])
        self.assertIn("Event number 0 happens", data["prompt"])


class HeroPromptLimitTests(DockBase):
    def test_too_long_hero_description_explained_before_any_call(self):
        with patch("requests.post") as post:
            r = self.client.post("/api/cartoon/characters/generate/", {"prompt": "к" * 1001}, format="json")
        self.assertEqual(r.status_code, 400, r.content)
        self.assertIn("1000", r.json()["detail"])
        post.assert_not_called()


@override_settings(CACHES=CACHES)
class RenderPassesShotModelTests(_Base):
    def test_render_hands_the_video_model_to_the_director(self):
        user = _user(1000)
        scene = self._scene(self._project(user), status=CartoonScene.STATUS_NEW)
        prompt = MagicMock(return_value={"prompt": "p", "negative": ""})
        result = _run_render(scene.pk, extra=[
            patch("cartoon.services.generate_keyframe", return_value="cartoon/keyframes/new.png"),
            patch("cartoon.tasks.ensure_video_prompt", new=prompt)])
        self.assertEqual(result["status"], "ready", result)
        self.assertEqual(prompt.call_args.kwargs.get("model_ref"), "test/video")
