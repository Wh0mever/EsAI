# -*- coding: utf-8 -*-
"""ТЗ «300 сцен»: миграция 0024 (рубрики, счётчик запусков, отметка теста) и команда catalog_300.

В тестовой базе миграции выключены — функции миграции вызываем сами с обычным реестром моделей.
"""
import json
from importlib import import_module
from io import StringIO
from pathlib import Path

from django.apps import apps as django_apps
from django.core.management import CommandError, call_command
from django.utils import timezone

from adminapi.tests_studio_scenes import ScenesCase
from cartoon.management.commands.catalog_300 import DATA
from cartoon.models import CartoonCharacter, CartoonPreset, CartoonProject, CartoonScene, CartoonTag

MIGRATION = import_module("cartoon.migrations.0024_library_taxonomy_seed")


def seed_tags():
    MIGRATION.seed_tags(django_apps, None)


class MigrationTests(ScenesCase):
    def test_tags_three_languages_and_tree(self):
        seed_tags()
        self.assertEqual(CartoonTag.objects.count(), len(MIGRATION.TAGS))
        sketch = CartoonTag.objects.get(slug="f-sketches")
        self.assertEqual((sketch.kind, sketch.parent_id, sketch.title_en, sketch.title_kg),
                         ("format", None, "Sketches", "Скетчтер"))
        sub = CartoonTag.objects.get(slug="f-sketches-2-personazha")
        self.assertEqual(sub.parent_id, sketch.pk)
        kinds = set(CartoonTag.objects.values_list("kind", flat=True))
        self.assertEqual(kinds, {"format", "theme", "technique"})
        # У приёмов нет подтем, у подтем — своих подтем.
        self.assertFalse(CartoonTag.objects.filter(kind="technique", parent__isnull=False).exists())
        self.assertFalse(CartoonTag.objects.filter(parent__parent__isnull=False).exists())
        self.assertFalse(CartoonTag.objects.filter(title_en="").exists())
        self.assertFalse(CartoonTag.objects.filter(title_kg="").exists())

    def test_second_run_keeps_what_people_changed(self):
        seed_tags()
        CartoonTag.objects.filter(slug="f-sketches").update(title="Скетчи и сценки", is_active=False)
        seed_tags()
        self.assertEqual(CartoonTag.objects.count(), len(MIGRATION.TAGS))
        tag = CartoonTag.objects.get(slug="f-sketches")
        self.assertEqual((tag.title, tag.is_active), ("Скетчи и сценки", False))

    def test_usage_counts_only_finished_scenes(self):
        hero = CartoonCharacter.objects.create(name="Лис", image="cartoon/characters/fox.jpg", is_public=True)
        project = CartoonProject.objects.create(user=self.user, character=hero)
        for status in ("ready", "ready", "failed", "draft"):
            CartoonScene.objects.create(project=project, preset=self.lib, status=status)
        CartoonScene.objects.create(project=project, preset=self.service, status="ready")
        MIGRATION.backfill_usage(django_apps, None)
        self.assertEqual(CartoonPreset.objects.get(pk=self.lib.pk).usage_count, 2)
        self.assertEqual(CartoonPreset.objects.get(pk=self.service.pk).usage_count, 1)
        # Повторный прогон (после отката до 0023) живой счётчик не сбрасывает.
        CartoonPreset.objects.filter(pk=self.lib.pk).update(usage_count=40)
        MIGRATION.backfill_usage(django_apps, None)
        self.assertEqual(CartoonPreset.objects.get(pk=self.lib.pk).usage_count, 40)

    def test_tested_mark_only_with_prompt_and_preview(self):
        bare = CartoonPreset.objects.create(slug="bare", title="Без превью", scene_prompt="x",
                                            image_model=self.image, video_model=self.video)
        # Скрытая сцена (и копия из «Работ») отметку не получает: её проверят перед публикацией.
        hidden = CartoonPreset.objects.create(slug="hidden", title="Скрытая", scene_prompt="x",
                                              preview_video="cartoon/previews/hidden.mp4", is_active=False,
                                              image_model=self.image, video_model=self.video)
        MIGRATION.mark_tested(django_apps, None)
        self.assertIsNotNone(CartoonPreset.objects.get(pk=self.lib.pk).tested_at)
        self.assertIsNone(CartoonPreset.objects.get(pk=bare.pk).tested_at)
        self.assertIsNone(CartoonPreset.objects.get(pk=self.service.pk).tested_at)
        self.assertIsNone(CartoonPreset.objects.get(pk=hidden.pk).tested_at)


class CatalogCommandTests(ScenesCase):
    def setUp(self):
        super().setUp()
        seed_tags()
        self.data = json.loads(Path(DATA).read_text(encoding="utf-8"))
        CartoonPreset.objects.filter(pk=self.lib.pk).update(is_active=True)
        # Две настоящие сцены прода из файла разметки.
        self.rows = {row["slug"]: row for row in self.data["existing"]}
        self.a = CartoonPreset.objects.create(
            slug="hero-appears", title="Герой появляется", scene_prompt="hero on a roof", is_active=True,
            image_model=self.image, video_model=self.video, is_pick=True, sort_order=10,
            category=self.section, preview_video="cartoon/previews/hero.mp4")
        self.b = CartoonPreset.objects.create(
            slug="hol-birthday", title="День рождения", scene_prompt="candles", is_active=True,
            image_model=self.image, video_model=self.video, description="Своё описание")

    def run_command(self, *args):
        out = StringIO()
        call_command("catalog_300", *args, stdout=out)
        return out.getvalue()

    def test_file_is_consistent(self):
        tags = {row[1]: row for row in MIGRATION.TAGS}
        self.assertEqual(len(self.data["existing"]), 153)
        self.assertEqual([c["n"] for c in self.data["concepts"]], list(range(155, 301)))
        slugs = [c["slug"] for c in self.data["concepts"]] + [e["slug"] for e in self.data["existing"]]
        self.assertEqual(len(slugs), len(set(slugs)))
        for row in self.data["existing"] + self.data["concepts"]:
            for code in row["tags"]:
                self.assertIn(code, tags)
                parent = tags[code][2]
                self.assertTrue(parent is None or parent in row["tags"], (row.get("slug"), code))
                self.assertNotEqual(tags[code][0], "technique")
            if row.get("technique"):
                self.assertEqual(tags[row["technique"]][0], "technique")
            self.assertTrue(any(tags[c][0] == "format" for c in row["tags"]), row.get("slug"))

    def test_classifies_library_and_creates_drafts(self):
        out = self.run_command()
        self.assertIn("заведено 146", out)
        a = CartoonPreset.objects.get(pk=self.a.pk)
        self.assertEqual(sorted(a.tags.values_list("slug", flat=True)), sorted(self.rows["hero-appears"]["tags"]))
        self.assertEqual(a.description, self.rows["hero-appears"]["description"])
        self.assertEqual(a.technique.slug, self.rows["hero-appears"]["technique"])
        # Настройки сцены не тронуты.
        self.assertEqual((a.title, a.scene_prompt, a.is_active, a.is_pick, a.sort_order),
                         ("Герой появляется", "hero on a roof", True, True, 10))
        self.assertEqual(CartoonPreset.objects.get(pk=self.b.pk).description, "Своё описание")

        drafts = CartoonPreset.objects.filter(sort_order__gte=1000)
        self.assertEqual(drafts.count(), 146)
        self.assertFalse(drafts.filter(is_active=True).exists())
        first = drafts.get(slug=self.data["concepts"][0]["slug"])
        self.assertEqual((first.title, first.scene_prompt, first.audience, first.sort_order),
                         ("Сообщение не тому", "", "adults", 2550))
        self.assertIn("Концепция №155", first.admin_note)
        self.assertEqual((first.image_model_id, first.video_model_id), (self.image.pk, self.video.pk))
        self.assertTrue(first.tags.exists())
        # Людям черновики не видны.
        public = {p["slug"] for p in APIClientless.presets()}
        self.assertNotIn(first.slug, public)
        self.assertIn("hero-appears", public)

    def test_second_run_changes_nothing_and_keeps_manual_tags(self):
        self.run_command()
        theme = CartoonTag.objects.get(slug="t-family")
        self.a.tags.set([theme.pk])
        # Второй прогон без флага (скажем, повтор скрипта выкладки) ничего не делает.
        out = self.run_command()
        self.assertIn("уже разложен", out)
        self.assertEqual(list(self.a.tags.values_list("slug", flat=True)), ["t-family"])
        out = self.run_command("--again")
        self.assertIn("заведено 0", out)
        self.assertIn("код уже занят 146", out)
        self.assertEqual(list(self.a.tags.values_list("slug", flat=True)), ["t-family"])
        self.assertEqual(CartoonPreset.objects.filter(sort_order__gte=1000).count(), 146)

    def test_again_keeps_what_people_removed_after_first_run(self):
        self.run_command()
        a_tags = sorted(self.a.tags.values_list("slug", flat=True))
        self.assertTrue(a_tags)
        # В панели сняли все рубрики и описание у сцены и удалили одну концепцию.
        r = self.api.patch(self.url("studio-scene", self.a.pk), {"tag_ids": [], "description": ""}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        concept = CartoonPreset.objects.get(slug=self.data["concepts"][0]["slug"])
        with self.captureOnCommitCallbacks(execute=True):
            self.assertEqual(self.api.delete(self.url("studio-scene", concept.pk)).status_code, 204)
        out = self.run_command("--again")
        a = CartoonPreset.objects.get(pk=self.a.pk)
        self.assertFalse(a.tags.exists())
        self.assertEqual(a.description, "")
        self.assertFalse(CartoonPreset.objects.filter(slug=concept.slug).exists())
        self.assertIn("удалены в панели (не возвращаю) 1", out)
        self.assertIn("Правки людей после первого прогона сохранены у 1", out)

    def test_dry_run_does_not_mark_catalog_as_applied(self):
        self.run_command("--dry-run")
        out = self.run_command()
        self.assertIn("заведено 146", out)

    def test_dry_run_writes_nothing(self):
        out = self.run_command("--dry-run")
        self.assertIn("ПРОБНЫЙ ПРОГОН", out)
        self.assertIn("заведено 146", out)
        self.assertFalse(self.a.tags.exists())
        self.assertFalse(CartoonPreset.objects.filter(sort_order__gte=1000).exists())

    def test_absent_library_scenes_are_reported(self):
        out = self.run_command()
        self.assertIn("нет в базе 151", out)

    def test_refuses_without_tags(self):
        CartoonTag.objects.filter(parent__isnull=False).delete()  # подтемы держат категорию (PROTECT)
        CartoonTag.objects.all().delete()
        with self.assertRaises(CommandError):
            self.run_command()
        self.assertFalse(CartoonPreset.objects.filter(sort_order__gte=1000).exists())


class APIClientless:
    @staticmethod
    def presets():
        from rest_framework.test import APIClient
        return APIClient().get("/api/cartoon/presets/").data["presets"]
