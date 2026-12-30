# -*- coding: utf-8 -*-
"""Кадр с героем библиотеки рисует FLUX Klein за 2 кредита, свой герой — по-прежнему (30.12.2026).

Главное: цена на кнопке, в смете, в резерве и при списании одна и та же для любого героя.
"""
from unittest.mock import patch

from adminapi.runtime import set_runtime
from ai.models import GPTModels
from cartoon import pricing as cp
from cartoon import services
from cartoon.models import CartoonCharacter, CartoonKeyframe
from cartoon.pricing import LIBRARY_FRAME_MODEL as KLEIN
from cartoon.pricing import reserved_credits
from cartoon.tests_dock_api import MINI
from cartoon.tests_pipeline_dock import _Pipeline


class _Answer:
    status_code = 200
    text = ""

    @staticmethod
    def json():
        return {"data": [{"b64_json": "AAAA", "media_type": "image/jpeg"}]}


class LibraryFrameTests(_Pipeline):
    def setUp(self):
        super().setUp()
        set_runtime(cp.KEY_LIBRARY_FRAME_CREDITS, 2)
        GPTModels.objects.update_or_create(openrouter_id=KLEIN, defaults={
            "name": "FLUX Klein", "category": "image", "max_tokens": 100, "is_active": True})
        self.own = CartoonCharacter.objects.create(name="Я", image="cartoon/characters/me.jpg", user=self.user,
                                                   description="a man")
        self.preset = self.presets["s20-5-720"]
        self.nano = self.preset.image_model.openrouter_id

    def try_on(self, hero):
        before = self.user.token_balance
        with patch("cartoon.services.requests.post", return_value=_Answer()) as post, \
                patch("cartoon.services._save_bytes", return_value="cartoon/keyframes/x.jpg"):
            r = self.client.post(f"/api/cartoon/presets/{self.preset.pk}/try-on/", {"character_id": hero.pk},
                                 format="json")
        self.user.refresh_from_db()
        self.assertEqual(r.status_code, 200, r.content)
        self.assertEqual(before - self.user.token_balance, r.json()["charged"])
        return r.json()["charged"], post.call_args.kwargs["json"] if post.called else None

    def test_try_on_charges_what_the_card_shows(self):
        card = next(p for p in self.client.get("/api/cartoon/presets/").json()["presets"] if p["id"] == self.preset.pk)
        charged, body = self.try_on(self.hero)
        self.assertEqual((charged, card["tryon_credits_library"], body["model"]), (2, 2, KLEIN))
        self.assertIn("never photorealistic", body["prompt"])
        self.assertIn("same species", body["prompt"])
        charged, body = self.try_on(self.own)
        self.assertEqual((charged, body["model"]), (card["tryon_credits"], self.nano))
        self.assertGreater(charged, 2)
        self.assertNotIn("never photorealistic", body["prompt"])

    def test_ready_frame_is_still_free(self):
        CartoonKeyframe.objects.create(preset=self.preset, character=self.hero, aspect_ratio="16:9", image="cartoon/k.jpg")
        self.assertEqual(self.try_on(self.hero), (0, None))

    def test_guest_hero_is_not_a_library_hero(self):
        guest = CartoonCharacter.objects.create(name="Г", image="g.jpg", guest_key="k" * 64)
        self.assertFalse(cp.is_library_hero(guest))
        self.assertEqual(cp.frame_model(self.preset, guest).openrouter_id, self.nano)

    def test_shot_button_reserve_and_charge_agree(self):
        for hero, frame in ((self.hero, 2), (self.own, 7)):
            with self.subTest(hero=hero.name):
                project = self.project("16:9")
                project.character = hero
                project.save()
                scene = self.scene(project)
                row = self.client.get(f"/api/cartoon/projects/{project.pk}/").json()["scenes"][0]
                response, _ = self.render(scene)
                self.assertEqual(response.status_code, 200, response.content)
                self.assertEqual(scene.credits_planned - scene.shot_video_credits, frame)
                self.assertEqual((row["render_credits"], reserved_credits(self.user)),
                                 (scene.credits_planned, scene.credits_planned))
                spent = self.user.token_balance
                self.shoot(scene)
                self.assertEqual((spent - self.user.token_balance, scene.credits_spent),
                                 (row["render_credits"], row["render_credits"]))
                self.assertEqual(self.charges("cartoon_keyframe")[-1], frame)

    def test_scene_hero_beats_the_movie_hero(self):
        project = self.project("16:9")
        self.scene(project)
        self.scene(project, character=self.own, order=1)
        lib, own = self.client.get(f"/api/cartoon/projects/{project.pk}/").json()["scenes"]
        self.assertEqual(own["render_credits"] - lib["render_credits"], 5)

    def test_dock_tells_both_prices(self):
        body = self.client.get("/api/cartoon/models/").json()
        self.assertEqual((body["frame_credits"], body["library_frame_credits"]), (7, 2))

    def test_pricing_page_from_price_is_with_a_library_hero(self):
        with_klein = self.client.get("/api/cartoon/pricing/").json()
        project = self.project("16:9", model=MINI, resolution="480p", duration=5)
        self.scene(project)
        row = self.client.get(f"/api/cartoon/projects/{project.pk}/").json()["scenes"][0]
        self.assertEqual(with_klein["scene_min"], row["render_credits"])
        set_runtime(cp.KEY_LIBRARY_FRAME_CREDITS, 0)
        before = self.client.get("/api/cartoon/pricing/").json()
        for key in ("scene_min", "scene_typical", "scene_max", "scene_cheapest"):
            self.assertEqual(before[key] - with_klein[key], 5, key)
        self.assertEqual(before["character"], with_klein["character"])

    def test_switched_off_everything_is_as_before(self):
        for off in ("price", "model"):
            with self.subTest(off=off):
                set_runtime(cp.KEY_LIBRARY_FRAME_CREDITS, 0 if off == "price" else 2)
                GPTModels.objects.filter(openrouter_id=KLEIN).update(is_active=off != "model")
                CartoonKeyframe.objects.all().delete()
                charged, body = self.try_on(self.hero)
                self.assertEqual((charged, body["model"]), (7, self.nano))
                self.assertEqual(self.client.get("/api/cartoon/models/").json()["library_frame_credits"], 7)

    def test_showcase_previews_keep_the_scene_model(self):
        with patch("cartoon.services.requests.post", return_value=_Answer()) as post, \
                patch("cartoon.services._save_bytes", return_value="x.jpg"):
            services.generate_keyframe(self.preset, self.hero, model=self.preset.image_model)
        self.assertEqual(post.call_args.kwargs["json"]["model"], self.nano)


class OwnFrameTests(LibraryFrameTests):
    """Свой герой тоже за 2 кредита (31.12.2026). Наследуем помощников, а не проверки."""

    def setUp(self):
        super().setUp()
        set_runtime(cp.KEY_OWN_FRAME_CREDITS, 2)

    def test_own_photo_costs_what_the_card_shows(self):
        card = next(p for p in self.client.get("/api/cartoon/presets/").json()["presets"] if p["id"] == self.preset.pk)
        charged, body = self.try_on(self.own)
        self.assertEqual((charged, card["tryon_credits"], body["model"]), (2, 2, KLEIN))
        self.assertIn("never photorealistic", body["prompt"])
        self.assertIn("same species", body["prompt"])

    def test_dock_table_scene_and_charge_agree(self):
        project = self.project("16:9", model=MINI, resolution="480p", duration=5)
        project.character = self.own
        project.save()
        scene = self.scene(project)
        dock = self.client.get("/api/cartoon/models/").json()
        cell = next(m for m in dock["models"] if m["id"] == MINI)["price"]["table"]["480p"]["5"]
        self.assertEqual((dock["frame_credits"], dock["library_frame_credits"]), (2, 2))
        row = self.client.get(f"/api/cartoon/projects/{project.pk}/").json()["scenes"][0]
        self.render(scene)
        before = self.user.token_balance
        self.shoot(scene)
        self.assertEqual((cell, before - self.user.token_balance), (row["render_credits"], row["render_credits"]))

    def test_own_switch_does_not_touch_the_library(self):
        set_runtime(cp.KEY_OWN_FRAME_CREDITS, 0)
        self.assertEqual(self.try_on(self.own)[0], 7)
        self.assertEqual(self.try_on(self.hero)[0], 2)


for _name in [n for n in vars(LibraryFrameTests) if n.startswith("test_")]:
    if _name not in vars(OwnFrameTests):
        setattr(OwnFrameTests, _name, None)  # проверки «свой по-старому» — только у родителя
