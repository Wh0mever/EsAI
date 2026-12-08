# -*- coding: utf-8 -*-
"""«Создать следующую серию» (ТЗ Fara 06.12.2026).

Новый отдельный мультфильм: тот же герой (та же запись — та же внешность и
одежда), формат, док и голоса героев; сцен нет; прежний мультфильм не меняется.
"""
from __future__ import annotations

from unittest.mock import patch

from django.core.cache import cache
from django.test import SimpleTestCase
from rest_framework.test import APIClient

from cartoon.models import CartoonCharacter, CartoonProject, CartoonScene
from cartoon.sequel import sequel_title, split_episode
from cartoon.tests_dock_api import MINI, DockBase, _client, _user


class SequelTitleTests(SimpleTestCase):
    def test_first_sequel_gets_episode_two(self):
        self.assertEqual(sequel_title("Лис в лесу"), ("Лис в лесу · серия 2", 2))

    def test_next_episode_counts_up(self):
        self.assertEqual(sequel_title("Лис в лесу · серия 2"), ("Лис в лесу · серия 3", 3))
        self.assertEqual(sequel_title("Лис — Серия 9"), ("Лис · серия 10", 10))
        self.assertEqual(sequel_title("Fox · episode 4", "en"), ("Fox · episode 5", 5))
        self.assertEqual(sequel_title("Түлкү · 2-серия", "kg"), ("Түлкү · 3-серия", 3))

    def test_language_of_the_suffix(self):
        self.assertEqual(sequel_title("Fox", "en")[0], "Fox · episode 2")
        self.assertEqual(sequel_title("Түлкү", "kg")[0], "Түлкү · 2-серия")
        # Номер из любого языка понимается и по-русски.
        self.assertEqual(sequel_title("Fox · episode 3", "ru")[0], "Fox · серия 4")

    def test_empty_or_only_suffix_gets_default_base(self):
        self.assertEqual(sequel_title("")[0], "Мой мультфильм · серия 2")
        self.assertEqual(sequel_title(None)[0], "Мой мультфильм · серия 2")
        self.assertEqual(sequel_title("серия 5")[0], "Мой мультфильм · серия 6")

    def test_long_title_keeps_the_episode_visible(self):
        title, _ = sequel_title("Очень " * 40)
        self.assertLessEqual(len(title), 140)
        self.assertTrue(title.endswith(" · серия 2"))

    def test_numbers_inside_the_title_are_not_episodes(self):
        self.assertEqual(split_episode("101 далматинец"), ("101 далматинец", 1))
        self.assertEqual(split_episode("Мой мультфильм 2"), ("Мой мультфильм 2", 1))

    def test_episode_word_must_stand_alone(self):
        # «ep» внутри слова — не серия (ревью 08.12: «Little Sheep 2» → «Little She»).
        for title in ("Little Sheep 2", "First Step 1", "Deep 3", "Мистерия 2"):
            self.assertEqual(split_episode(title), (title, 1), title)
        self.assertEqual(split_episode("Кот·серия 7"), ("Кот", 7))
        self.assertEqual(split_episode("Sheep ep. 2"), ("Sheep", 2))


class SequelApiTests(DockBase):
    def setUp(self):
        super().setUp()
        # Связь «мультфильм → серия» живёт в кэше, а номера строк между тестами повторяются.
        cache.clear()
        self.source = self.project(aspect="9:16", model=MINI, resolution="480p", duration=5)
        self.source.title = "Лис в лесу"
        self.source.hero_voices = {str(self.hero.pk): {"voice_id": "v1", "voice_name": "Георгий"}}
        self.source.result_video = "cartoon/movies/fox.mp4"
        self.source.status = CartoonProject.STATUS_READY
        self.source.save()
        self.scene(self.source, character=self.hero)

    def post(self, project=None, client=None, query=""):
        project = project or self.source
        return (client or self.client).post(f"/api/cartoon/projects/{project.pk}/sequel/{query}", {},
                                            format="json")

    def test_new_separate_project_with_the_same_hero_and_settings(self):
        response = self.post()
        self.assertEqual(response.status_code, 201, response.data)
        body = response.data
        self.assertNotEqual(body["id"], self.source.pk)
        self.assertEqual(body["episode"], 2)
        self.assertEqual(body["scenes"], [])
        created = CartoonProject.objects.get(pk=body["id"])
        self.assertEqual(created.user, self.user)
        self.assertEqual(created.title, "Лис в лесу · серия 2")
        self.assertEqual(created.character_id, self.hero.pk)
        self.assertEqual(created.aspect_ratio, "9:16")
        self.assertEqual(created.video_model_id, self.models[MINI].pk)
        self.assertEqual((created.resolution, created.duration), ("480p", 5))
        self.assertEqual(created.hero_voices, self.source.hero_voices)
        self.assertEqual(created.result_video, "")
        self.assertEqual(created.status, CartoonProject.STATUS_DRAFT)

    def test_previous_movie_is_unchanged(self):
        before = CartoonProject.objects.filter(pk=self.source.pk).values().get()
        scenes_before = list(CartoonScene.objects.filter(project=self.source).values())
        self.assertEqual(self.post().status_code, 201)
        self.assertEqual(CartoonProject.objects.filter(pk=self.source.pk).values().get(), before)
        self.assertEqual(list(CartoonScene.objects.filter(project=self.source).values()), scenes_before)

    def test_sequel_of_a_sequel_counts_episodes(self):
        second = CartoonProject.objects.get(pk=self.post().data["id"])
        self.scene(second, character=self.hero)
        third = self.post(second)
        self.assertEqual(third.status_code, 201)
        self.assertEqual(third.data["title"], "Лис в лесу · серия 3")
        self.assertEqual(third.data["episode"], 3)

    def test_language_from_the_site(self):
        response = self.post(query="?lang=en")
        self.assertEqual(CartoonProject.objects.get(pk=response.data["id"]).title, "Лис в лесу · episode 2")

    def test_double_click_gives_the_same_empty_episode(self):
        first = self.post()
        again = self.post()
        self.assertEqual(first.status_code, 201)
        self.assertNotIn("reused", first.data)
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.data["id"], first.data["id"])
        self.assertTrue(again.data["reused"])
        self.assertEqual(CartoonProject.objects.filter(user=self.user).count(), 2)

    def test_repeat_from_another_movie_is_a_new_episode(self):
        # Ревью 08.12: у двух мультфильмов одно название и герой — серия второго не должна
        # оказаться серией первого (повтор привязан к мультфильму, а не к названию).
        other = self.project(aspect="16:9")
        other.title = self.source.title
        other.save(update_fields=["title"])
        self.scene(other, character=self.hero)
        first = self.post()
        second = self.post(other)
        self.assertEqual(second.status_code, 201)
        self.assertNotEqual(second.data["id"], first.data["id"])
        self.assertEqual(CartoonProject.objects.get(pk=second.data["id"]).aspect_ratio, "16:9")

    def test_simultaneous_request_is_refused_not_doubled(self):
        cache.add(f"cartoon:sequel:{self.user.pk}:{self.source.pk}:lock", 1, 15)
        response = self.post()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["error_code"], "busy")
        self.assertEqual(CartoonProject.objects.filter(user=self.user).count(), 1)

    def test_started_episode_is_not_reused(self):
        first = CartoonProject.objects.get(pk=self.post().data["id"])
        self.scene(first, character=self.hero)
        again = self.post()
        self.assertEqual(again.status_code, 201)
        self.assertNotEqual(again.data["id"], first.pk)

    def test_only_the_owner(self):
        stranger = _user("stranger@example.com", 100)
        self.assertEqual(self.post(client=_client(stranger)).status_code, 404)
        self.assertIn(APIClient().post(f"/api/cartoon/projects/{self.source.pk}/sequel/", {},
                                       format="json").status_code, (401, 403))
        self.assertEqual(CartoonProject.objects.count(), 1)

    def test_hero_most_seen_in_the_scenes(self):
        # Мультфильм начат с Лисом, а сцены переведены на своего героя: продолжаем с ним.
        mine = CartoonCharacter.objects.create(name="Мой кот", image="cartoon/characters/cat.jpg",
                                               user=self.user)
        self.scene(self.source, character=mine, order=5)
        self.scene(self.source, character=mine, order=6)
        response = self.post()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(CartoonProject.objects.get(pk=response.data["id"]).character_id, mine.pk)

    def test_scene_without_hero_is_the_movie_hero(self):
        mine = CartoonCharacter.objects.create(name="Мой кот", image="cartoon/characters/cat.jpg",
                                               user=self.user)
        self.scene(self.source, character=None, order=5)
        self.scene(self.source, character=mine, order=6)
        response = self.post()
        self.assertEqual(CartoonProject.objects.get(pk=response.data["id"]).character_id, self.hero.pk)

    def test_scene_hero_when_the_movie_hero_is_gone(self):
        mine = CartoonCharacter.objects.create(name="Мой кот", image="cartoon/characters/cat.jpg",
                                               user=self.user)
        self.source.character = None
        self.source.save(update_fields=["character"])
        self.scene(self.source, character=mine, order=5)
        response = self.post()
        self.assertEqual(response.status_code, 201)
        self.assertEqual(CartoonProject.objects.get(pk=response.data["id"]).character_id, mine.pk)

    def test_hidden_or_foreign_heroes_are_not_carried_over(self):
        stranger = _user("owner@example.com", 0)
        foreign = CartoonCharacter.objects.create(name="Чужой", image="cartoon/characters/x.jpg",
                                                  user=stranger)
        self.hero.is_public = False
        self.hero.save(update_fields=["is_public"])
        CartoonScene.objects.filter(project=self.source).update(character=foreign)
        response = self.post()
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.data["error_code"], "no_hero")
        self.assertEqual(CartoonProject.objects.count(), 1)

    def test_switched_off_model_falls_back_to_defaults(self):
        with patch("cartoon.pricing.is_offered", return_value=False), \
                patch("cartoon.pricing.new_project_settings", return_value=(None, None, None)):
            response = self.post()
        self.assertEqual(response.status_code, 201, response.data)
        created = CartoonProject.objects.get(pk=response.data["id"])
        self.assertIsNone(created.video_model_id)
        self.assertEqual(created.character_id, self.hero.pk)
        # Молча не меняем: заметка о снятой модели — в adjusted.
        note = response.data["adjusted"][0]
        self.assertEqual(note["field"], "video_model")
        self.assertTrue(note["from"])

    def test_funnel_step_is_accepted(self):
        from payments.models import FunnelEvent

        for name in ("studio_next_scene", "studio_sequel"):
            self.assertIn(name, FunnelEvent.NAMES)
            response = APIClient().post("/api/payments/funnel/event/", {"name": name, "meta": {"slot": 2}},
                                        format="json", HTTP_X_DEVICE_KEY="dev-1")
            self.assertEqual(response.status_code, 201)
