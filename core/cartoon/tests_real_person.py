# -*- coding: utf-8 -*-
"""Отказ «похож на живого человека»: повтор рисует новый кадр, а не шлёт прежний (22.12.2026)."""
from types import SimpleNamespace
from unittest import mock

from django.test import SimpleTestCase

from ai.models import GenerationLog
from cartoon import pricing as cp
from cartoon import real_person, services
from cartoon.models import CartoonCharacter, CartoonKeyframe, CartoonScene
from cartoon.services import build_scene_prompt
from cartoon.tests_dock_api import FAST, MINI, DockBase

REFUSAL = 'video submit http 400: "The request failed because the input image may contain real person"'


class CartoonStyleTests(SimpleTestCase):
    STYLE = "Stylized 3D render, semi-realistic adult proportions, detailed texture, cinematic light"

    def test_realism_is_removed_only_after_a_refusal(self):
        preset = SimpleNamespace(scene_prompt="A character walks", style_prompt=self.STYLE)
        hero = SimpleNamespace(description="a young man in a blue jacket")
        plain = build_scene_prompt(preset, hero)
        cartoon = build_scene_prompt(preset, hero, cartoon=True)
        self.assertIn("semi-realistic adult proportions", plain)
        self.assertNotIn("semi-realistic", cartoon)
        self.assertIn("a young man in a blue jacket walks", cartoon)
        self.assertIn("cinematic light", cartoon)
        self.assertIn("never photorealistic", cartoon)

    def test_style_cleanup_leaves_no_debris(self):
        self.assertEqual(real_person.cartoon_style(self.STYLE),
                         f"{real_person.CARTOON_STYLE}, Stylized 3D render, cinematic light")
        self.assertEqual(real_person.cartoon_style(""), real_person.CARTOON_STYLE)


class RedrawOfferTests(DockBase):
    """Что видит лента и что уходит в съёмку после отказа."""

    def setUp(self):
        super().setUp()
        self.photo = CartoonCharacter.objects.create(user=self.user, name="Я", image="cartoon/characters/me.jpg",
                                                     description="a young man")
        self.movie = self.project(model=MINI, resolution="480p", duration=5)
        self.movie.character = self.photo
        self.movie.save(update_fields=["character"])
        self.failed = self.scene(self.movie, status=CartoonScene.STATUS_FAILED, error="Герой похож на живого человека",
                                 keyframe="cartoon/keyframes/real.jpg")

    def _log(self, error=REFUSAL, status="failed", model=MINI, scene=None):
        return GenerationLog.objects.create(user=self.user, kind=GenerationLog.KIND_VIDEO,
                                            source=GenerationLog.SOURCE_STUDIO, status=status, error=error,
                                            model=model, scene_id=(scene or self.failed).pk,
                                            params={"keyframe": "cartoon/keyframes/real.jpg",
                                                    "character": self.photo.pk})

    def _row(self):
        r = self.client.get(f"/api/cartoon/projects/{self.movie.pk}/")
        self.assertEqual(r.status_code, 200)
        return next(s for s in r.json()["scenes"] if s["id"] == self.failed.pk)

    def test_refused_scene_offers_a_new_frame_at_its_real_price(self):
        self.assertNotIn("redraw_credits", self._row())
        self._log()
        row = self._row()
        cfg = cp.scene_config(self.failed)
        full = cp.config_price(self.failed.preset, cfg).total
        self.assertEqual(row["redraw_credits"], full)
        self.assertLess(row["render_credits"], full)  # прежний кадр — дешевле, но снова отказ

    def test_other_failures_and_other_models_keep_the_usual_retry(self):
        self._log(error="http 500: upstream error")
        self.assertNotIn("redraw_credits", self._row())
        self._log()
        self.assertIn("redraw_credits", self._row())
        self.movie.video_model = self.models[FAST]
        self.movie.resolution = "720p"
        self.movie.save(update_fields=["video_model", "resolution"])
        self.assertNotIn("redraw_credits", self._row())

    def test_no_offer_when_it_would_not_help(self):
        """Кадра уже нет — обычный повтор рисует новый; герой библиотеки перерисовкой не станет другим."""
        self._log()
        CartoonScene.objects.filter(pk=self.failed.pk).update(keyframe="")
        self.assertNotIn("redraw_credits", self._row())
        CartoonScene.objects.filter(pk=self.failed.pk).update(keyframe="cartoon/keyframes/real.jpg",
                                                              character=self.hero)
        self.assertNotIn("redraw_credits", self._row())

    def test_another_hero_with_a_paid_frame_is_not_overcharged(self):
        """Сменил героя после отказа: у нового свой оплаченный кадр, отказ к нему не относится."""
        self._log()
        drawn = CartoonCharacter.objects.create(user=self.user, name="Кот", image="x.jpg")
        CartoonScene.objects.filter(pk=self.failed.pk).update(keyframe="cartoon/keyframes/cat.jpg", character=drawn)
        self.assertNotIn("redraw_credits", self._row())
        self.assertFalse(real_person.hero_was_refused(drawn))
        self.assertTrue(real_person.hero_was_refused(self.photo))

    def test_retry_with_the_shown_price_drops_the_refused_frame(self):
        self._log()
        CartoonKeyframe.objects.create(preset=self.failed.preset, character=self.photo,
                                       image="cartoon/keyframes/real.jpg")
        price = self._row()["redraw_credits"]
        with mock.patch("cartoon.views.render_scene.delay") as delay, self.captureOnCommitCallbacks(execute=True):
            r = self.client.patch(f"/api/cartoon/scenes/{self.failed.pk}/", {
                "retry": True, "new_keyframe": True, "quoted_credits": price, "expect_status": "failed",
            }, format="json")
        self.assertEqual(r.status_code, 200, r.content)
        delay.assert_called_once()
        self.failed.refresh_from_db()
        self.assertEqual((self.failed.keyframe, self.failed.credits_planned), ("", price))
        self.assertFalse(CartoonKeyframe.objects.filter(character=self.photo).exists())

    def test_hero_is_drawn_as_a_cartoon_from_then_on(self):
        self.assertFalse(real_person.hero_was_refused(self.photo))
        self._log()
        self.assertTrue(real_person.hero_was_refused(self.photo))
        self.assertFalse(real_person.hero_was_refused(self.hero))  # герой библиотеки
        other = CartoonCharacter.objects.create(user=self.user, name="Кот", image="x.jpg")
        self.assertFalse(real_person.hero_was_refused(other))
        sent = {}
        with mock.patch("cartoon.services.build_scene_prompt",
                        side_effect=lambda *a, **k: sent.update(k) or (_ for _ in ()).throw(RuntimeError("стоп"))):
            with self.assertRaises(RuntimeError):
                services.generate_keyframe(self.failed.preset, self.photo)
        self.assertTrue(sent["cartoon"])
