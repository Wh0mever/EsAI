# -*- coding: utf-8 -*-
"""Каталог сцен по ТЗ «300 сцен» (Fara, 08.12.2026).

Форматы и темы — независимые направления с подтемами; сцена в любом числе рубрик;
«Популярное» — по успешным запускам; «Выбор EsAI» — вручную; архив вместо удаления;
публикация только с промптом, превью и проверенной тестовой генерацией; массовые
правки, импорт и экспорт; предупреждение о похожих названиях.
"""
from __future__ import annotations

import csv
import io
import json

from django.core.files.uploadedfile import SimpleUploadedFile
from django.utils import timezone
from rest_framework.test import APIClient

from adminapi.tests_studio_scenes import ScenesCase
from cartoon.models import CartoonPreset, CartoonScene, CartoonTag
from cartoon.tests_dock_api import MINI
from cartoon.tests_pipeline_dock import _Pipeline


class CatalogCase(ScenesCase):
    def setUp(self):
        super().setUp()
        T = CartoonTag
        self.sketch = T.objects.create(kind=T.KIND_FORMAT, slug="f-sketches", title="Скетчи", emoji="🎭",
                                       title_en="Sketches", sort_order=10)
        self.two = T.objects.create(kind=T.KIND_FORMAT, slug="f-sketches-2", title="2 персонажа",
                                    parent=self.sketch, sort_order=20)
        self.memes = T.objects.create(kind=T.KIND_FORMAT, slug="f-memes", title="Мемы", sort_order=20)
        self.love = T.objects.create(kind=T.KIND_THEME, slug="t-love", title="Любовь и отношения", sort_order=10)
        self.date = T.objects.create(kind=T.KIND_THEME, slug="t-love-date", title="Свидание", parent=self.love)
        self.family = T.objects.create(kind=T.KIND_THEME, slug="t-family", title="Семья", sort_order=20)
        self.twist = T.objects.create(kind=T.KIND_TECHNIQUE, slug="s-twist", title="Твист")
        # Готовая к публикации сцена библиотеки: промпт, превью, тест.
        CartoonPreset.objects.filter(pk=self.lib.pk).update(is_active=True, tested_at=timezone.now())
        self.lib.refresh_from_db()

    def patch(self, pk, body):
        return self.api.patch(self.url("studio-scene", pk), body, format="json")

    def make_live(self, slug, title, **extra):
        return CartoonPreset.objects.create(
            slug=slug, title=title, scene_prompt=f"the character {slug}", image_model=self.image,
            video_model=self.video, preview_video=f"cartoon/previews/{slug}.mp4", is_active=True,
            tested_at=timezone.now(), **extra)

    def presets_api(self, lang="ru"):
        return APIClient().get(f"/api/cartoon/presets/?lang={lang}").data


class TagTests(CatalogCase):
    def test_create_category_and_subtopic_with_codes(self):
        r = self.api.post(self.url("studio-tags"), {"kind": "format", "title": "Реклама", "emoji": "📣"},
                          format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual((r.data["slug"], r.data["parent_id"], r.data["kind"]), ("f-reklama", None, "format"))
        sub = self.api.post(self.url("studio-tags"), {"kind": "format", "title": "Товар", "parent_id": r.data["id"]},
                            format="json")
        self.assertEqual(sub.status_code, 201, sub.data)
        self.assertEqual(sub.data["slug"], "f-reklama-tovar")
        self.assertTrue(self.logs("cartoontag").exists())

    def test_one_level_and_one_direction(self):
        cases = [
            ({"kind": "theme", "title": "X", "parent_id": self.two.pk}, "один уровень"),
            ({"kind": "theme", "title": "X", "parent_id": self.sketch.pk}, "одного направления"),
            ({"kind": "technique", "title": "X", "parent_id": self.twist.pk}, "нет подтем"),
            ({"kind": "genre", "title": "X"}, "Направление"),
            ({"kind": "format", "title": ""}, "обязательно"),
        ]
        for body, words in cases:
            r = self.api.post(self.url("studio-tags"), body, format="json")
            self.assertEqual(r.status_code, 400, body)
            self.assertIn(words, r.data["detail"], body)

    def test_hide_rename_and_delete_rules(self):
        r = self.api.patch(self.url("studio-tag", self.memes.pk), {"title": "Мемасы", "is_active": False},
                           format="json")
        self.assertEqual((r.status_code, r.data["title"], r.data["is_active"]), (200, "Мемасы", False))
        self.assertEqual(self.api.patch(self.url("studio-tag", self.memes.pk), {"slug": "x"},
                                        format="json").status_code, 400)
        self.lib.tags.add(self.love)
        self.assertEqual(self.api.delete(self.url("studio-tag", self.love.pk)).status_code, 409)
        self.assertEqual(self.api.delete(self.url("studio-tag", self.sketch.pk)).status_code, 409)  # подтемы
        self.assertEqual(self.api.delete(self.url("studio-tag", self.memes.pk)).status_code, 204)
        self.assertFalse(CartoonTag.objects.filter(pk=self.memes.pk).exists())

    def test_moving_subtopic_moves_its_scenes_to_the_new_category(self):
        mono = CartoonTag.objects.create(kind=CartoonTag.KIND_FORMAT, slug="f-sketches-mono", title="Монолог",
                                         parent=self.sketch)
        solo = CartoonPreset.objects.create(slug="solo", title="Одна подтема", image_model=self.image,
                                            video_model=self.video, is_active=False)
        solo.tags.add(self.sketch, self.two)
        self.lib.tags.add(self.sketch, self.two, mono)  # у этой сцены есть и другая подтема «Скетчей»
        r = self.api.patch(self.url("studio-tag", self.two.pk), {"parent_id": self.memes.pk}, format="json")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(set(solo.tags.values_list("slug", flat=True)), {"f-memes", "f-sketches-2"})
        self.assertEqual(set(self.lib.tags.values_list("slug", flat=True)),
                         {"f-sketches", "f-sketches-mono", "f-memes", "f-sketches-2"})

    def test_list_counts_scenes(self):
        self.lib.tags.add(self.love, self.date)
        rows = {r["slug"]: r for r in self.api.get(self.url("studio-tags")).data["results"]}
        self.assertEqual((rows["t-love"]["scenes"], rows["t-love"]["published"]), (1, 1))
        self.assertEqual(rows["t-love-date"]["scenes"], 1)
        self.assertEqual(rows["f-memes"]["scenes"], 0)
        # Подтема идёт сразу за своей категорией.
        slugs = list(rows)
        self.assertEqual(slugs[slugs.index("f-sketches") + 1], "f-sketches-2")

    def test_plain_users_are_refused(self):
        plain = APIClient()
        plain.force_authenticate(self.user)
        for method, url in (("get", self.url("studio-tags")), ("post", self.url("studio-tags")),
                            ("patch", self.url("studio-tag", self.love.pk)),
                            ("delete", self.url("studio-tag", self.love.pk)),
                            ("post", self.url("studio-scenes-bulk")), ("get", self.url("studio-scenes-export")),
                            ("post", self.url("studio-scenes-import")), ("get", self.url("studio-scenes-check"))):
            self.assertEqual(getattr(plain, method)(url, {}, format="json").status_code, 403, url)
            self.assertEqual(getattr(APIClient(), method)(url, {}, format="json").status_code, 401, url)


class SceneTaggingTests(CatalogCase):
    def test_subtopic_brings_its_category(self):
        r = self.patch(self.lib.pk, {"tag_ids": [self.two.pk, self.date.pk], "technique_id": self.twist.pk})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual(r.data["tag_ids"], sorted([self.sketch.pk, self.two.pk, self.love.pk, self.date.pk]))
        self.assertEqual(r.data["technique_id"], self.twist.pk)
        log = self.logs().last()
        self.assertEqual(sorted(log.after["cartoon_preset"]["tags"]),
                         ["f-sketches", "f-sketches-2", "t-love", "t-love-date"])

    def test_bad_tags_are_refused(self):
        for body, words in (({"tag_ids": [self.twist.pk]}, "отдельным полем"),
                            ({"tag_ids": [9999]}, "не найдена"),
                            ({"tag_ids": "1,2"}, "список"),
                            ({"technique_id": self.love.pk}, "не найден")):
            r = self.patch(self.lib.pk, body)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn(words, r.data["detail"], body)

    def test_draft_without_prompt_and_its_stage(self):
        r = self.api.post(self.url("studio-scenes"), {"title": "Сообщение не тому", "description": "Сюжет",
                                                      "cast": "Два человека", "tag_ids": [self.two.pk]},
                          format="json")
        self.assertEqual(r.status_code, 201, r.data)
        self.assertEqual((r.data["stage"], r.data["is_active"], r.data["scene_prompt"]), ("draft", False, ""))
        self.assertEqual(r.data["tag_ids"], [self.sketch.pk, self.two.pk])
        self.assertEqual(len(r.data["publish_blockers"]), 3)
        refused = self.patch(r.data["id"], {"is_active": True})
        self.assertEqual(refused.status_code, 400)
        self.assertIn("Опубликовать нельзя", refused.data["detail"])

    def test_archive_hides_keeps_statistics_and_blocks_publishing(self):
        CartoonPreset.objects.filter(pk=self.lib.pk).update(usage_count=7)
        r = self.patch(self.lib.pk, {"archived": True})
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data["stage"], r.data["is_active"], r.data["usage_count"]), ("archived", False, 7))
        self.assertNotIn("lib-scene", self.public())
        listed = [x["slug"] for x in self.api.get(self.url("studio-scenes")).data["results"]]
        self.assertNotIn("lib-scene", listed)
        archived = [x["slug"] for x in self.api.get(self.url("studio-scenes"), {"stage": "archived"}).data["results"]]
        self.assertEqual(archived, ["lib-scene"])
        self.assertEqual(self.patch(self.lib.pk, {"is_active": True}).status_code, 400)
        back = self.patch(self.lib.pk, {"archived": False})
        self.assertEqual((back.data["stage"], back.data["is_active"]), ("ready", False))
        self.assertEqual(self.patch(self.lib.pk, {"is_active": True}).data["stage"], "published")

    def test_live_scene_cannot_lose_its_prompt_or_test(self):
        r = self.patch(self.lib.pk, {"scene_prompt": ""})
        self.assertEqual(r.status_code, 400)
        self.assertIn("снимите её с публикации", r.data["detail"])
        self.assertEqual(self.patch(self.lib.pk, {"tested": False}).status_code, 400)
        self.assertEqual(self.patch(self.lib.pk, {"is_active": False, "tested": False}).status_code, 200)

    def test_filters_stage_tag_technique_untagged_and_sort(self):
        a = self.make_live("aa", "Б-сцена", usage_count=3)
        b = self.make_live("bb", "А-сцена", usage_count=9)
        a.tags.add(self.sketch, self.two)
        b.tags.add(self.love)
        b.technique = self.twist
        b.save(update_fields=["technique"])

        def slugs(**params):
            return [x["slug"] for x in self.api.get(self.url("studio-scenes"), params).data["results"]]

        self.assertEqual(slugs(tag=self.sketch.pk), ["aa"])  # категория находит и сцены с подтемой
        self.assertEqual(slugs(tag=self.two.pk), ["aa"])
        self.assertEqual(slugs(technique=self.twist.pk), ["bb"])
        self.assertEqual(slugs(untagged=1), ["lib-scene"])
        self.assertEqual(slugs(sort="usage")[:2], ["bb", "aa"])
        self.assertEqual(slugs(sort="title")[:2], ["bb", "aa"])
        self.assertEqual(set(slugs(stage="published")), {"aa", "bb", "lib-scene"})
        self.assertEqual(slugs(stage="draft"), [])
        self.assertEqual(slugs(q="aa"), ["aa"])
        self.assertEqual(self.api.get(self.url("studio-scenes"), {"stage": "x"}).status_code, 400)

    def test_list_carries_taxonomy_for_the_form(self):
        data = self.api.get(self.url("studio-scenes")).data
        self.assertIn("t-love-date", [t["slug"] for t in data["tags"]])
        self.assertEqual([s["key"] for s in data["stages"]], ["draft", "ready", "published", "archived"])
        self.assertIn("add_tags", [a["key"] for a in data["bulk_actions"]])


class CheckTests(CatalogCase):
    def test_slug_and_similar_titles(self):
        r = self.api.get(self.url("studio-scenes-check"), {"title": "крыша!", "slug": "lib-scene"}).data
        self.assertEqual(r["slug"]["ok"], False)
        self.assertEqual(r["similar"][0]["slug"], "lib-scene")
        self.assertTrue(r["similar"][0]["same"])
        r = self.api.get(self.url("studio-scenes-check"), {"title": "Крыша", "exclude": self.lib.pk}).data
        self.assertEqual(r["similar"], [])
        r = self.api.get(self.url("studio-scenes-check"), {"title": "Полёт", "slug": "polet"}).data
        self.assertEqual((r["slug"]["ok"], r["similar"]), (True, []))


class BulkTests(CatalogCase):
    def setUp(self):
        super().setUp()
        self.a = self.make_live("aa", "Первая")
        self.draft = CartoonPreset.objects.create(slug="dr", title="Черновик", image_model=self.image,
                                                  video_model=self.video, is_active=False)

    def bulk(self, **body):
        return self.api.post(self.url("studio-scenes-bulk"), body, format="json")

    def test_add_and_remove_tags(self):
        r = self.bulk(ids=[self.a.pk, self.draft.pk], action="add_tags", tag_ids=[self.two.pk, self.love.pk])
        self.assertEqual((r.status_code, r.data["updated"]), (200, 2), r.data)
        self.assertEqual(set(self.a.tags.values_list("slug", flat=True)), {"f-sketches", "f-sketches-2", "t-love"})
        # Убрали подтему — категория остаётся.
        self.bulk(ids=[self.a.pk], action="remove_tags", tag_ids=[self.two.pk])
        self.assertEqual(set(self.a.tags.values_list("slug", flat=True)), {"f-sketches", "t-love"})
        # Убрали категорию — уходят и подтемы.
        self.a.tags.add(self.two)
        self.bulk(ids=[self.a.pk], action="remove_tags", tag_ids=[self.sketch.pk])
        self.assertEqual(set(self.a.tags.values_list("slug", flat=True)), {"t-love"})

    def test_remove_one_subtopic_keeps_its_siblings(self):
        # У категории две подтемы: сняли одну — вторая и категория остаются (раньше уходили обе).
        mono = CartoonTag.objects.create(kind=CartoonTag.KIND_FORMAT, slug="f-sketches-mono", title="Монолог",
                                         parent=self.sketch, sort_order=30)
        self.a.tags.add(self.sketch, self.two, mono, self.love, self.date)
        r = self.bulk(ids=[self.a.pk], action="remove_tags", tag_ids=[self.two.pk])
        self.assertEqual((r.status_code, r.data["updated"]), (200, 1), r.data)
        self.assertEqual(set(self.a.tags.values_list("slug", flat=True)),
                         {"f-sketches", "f-sketches-mono", "t-love", "t-love-date"})
        # Подтемы из разных категорий за раз — каждая уходит одна, категории на месте.
        self.bulk(ids=[self.a.pk], action="remove_tags", tag_ids=[mono.pk, self.date.pk])
        self.assertEqual(set(self.a.tags.values_list("slug", flat=True)), {"f-sketches", "t-love"})
        # Приём рубрикой не снимается — та же проверка, что при добавлении.
        r = self.bulk(ids=[self.a.pk], action="remove_tags", tag_ids=[self.twist.pk])
        self.assertEqual(r.status_code, 400, r.data)

    def test_publish_skips_scenes_that_are_not_ready(self):
        CartoonPreset.objects.filter(pk=self.a.pk).update(is_active=False)
        r = self.bulk(ids=[self.a.pk, self.draft.pk, 9999], action="publish")
        self.assertEqual(r.data["updated"], 1)
        reasons = {s["id"]: s["reason"] for s in r.data["skipped"]}
        self.assertIn("Опубликовать нельзя", reasons[self.draft.pk])
        self.assertEqual(reasons[9999], "Сцена не найдена")
        self.assertTrue(CartoonPreset.objects.get(pk=self.a.pk).is_active)

    def test_pick_archive_technique_and_unchanged(self):
        self.assertEqual(self.bulk(ids=[self.a.pk], action="pick").data["updated"], 1)
        self.assertEqual(self.bulk(ids=[self.a.pk], action="pick").data["unchanged"], 1)
        self.assertTrue(CartoonPreset.objects.get(pk=self.a.pk).is_pick)
        self.bulk(ids=[self.a.pk], action="set_technique", technique_id=self.twist.pk)
        self.assertEqual(CartoonPreset.objects.get(pk=self.a.pk).technique_id, self.twist.pk)
        self.bulk(ids=[self.a.pk], action="archive")
        a = CartoonPreset.objects.get(pk=self.a.pk)
        self.assertEqual((a.is_active, a.archived_at is not None), (False, True))

    def test_validation(self):
        for body, words in (({"ids": [self.a.pk], "action": "explode"}, "Действие"),
                            ({"ids": [], "action": "pick"}, "непустой"),
                            ({"ids": [self.a.pk], "action": "add_tags", "tag_ids": [self.twist.pk]}, "отдельным"),
                            ({"ids": [self.a.pk], "action": "set_technique", "technique_id": self.love.pk},
                             "не найден")):
            r = self.bulk(**body)
            self.assertEqual(r.status_code, 400, body)
            self.assertIn(words, r.data["detail"], body)


class ExportImportTests(CatalogCase):
    def setUp(self):
        super().setUp()
        self.lib.tags.add(self.sketch, self.two, self.love)
        self.lib.description = "Герой на крыше"
        self.lib.save(update_fields=["description"])

    def upload(self, content: str, name="scenes.csv", dry_run="0"):
        f = SimpleUploadedFile(name, content.encode("utf-8"), content_type="text/csv")
        return self.api.post(self.url("studio-scenes-import"), {"file": f, "dry_run": dry_run}, format="multipart")

    def test_export_csv_and_json(self):
        r = self.api.get(self.url("studio-scenes-export"), {"format": "csv"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("text/csv", r["Content-Type"])
        body = r.content.decode("utf-8")
        self.assertTrue(body.startswith("﻿"))
        rows = list(csv.DictReader(io.StringIO(body.lstrip("﻿")), delimiter=";"))
        row = next(x for x in rows if x["slug"] == "lib-scene")
        self.assertEqual(row["formats"], "f-sketches; f-sketches-2")
        self.assertEqual(row["formats_names"], "Скетчи; Скетчи / 2 персонажа")
        self.assertEqual((row["themes"], row["description"], row["stage"]), ("t-love", "Герой на крыше", "published"))
        data = json.loads(self.api.get(self.url("studio-scenes-export"), {"format": "json"}).content)
        self.assertEqual(next(x for x in data if x["slug"] == "lib-scene")["themes"], ["t-love"])

    def test_csv_cells_never_start_a_formula_and_survive_import(self):
        CartoonPreset.objects.filter(pk=self.lib.pk).update(description='=HYPERLINK("http://x","y")')
        body = self.api.get(self.url("studio-scenes-export"), {"format": "csv"}).content.decode("utf-8")
        row = next(x for x in csv.DictReader(io.StringIO(body.lstrip("﻿")), delimiter=";")
                   if x["slug"] == "lib-scene")
        self.assertEqual(row["description"], "'" + '=HYPERLINK("http://x","y")')
        # Выгрузку вернули как есть — апостроф снят, текст тот же.
        CartoonPreset.objects.filter(pk=self.lib.pk).update(description="другое")
        # Так эту ячейку пишет выгрузка: в кавычках (внутри есть кавычки), с апострофом впереди.
        r = self.upload('slug;description\nlib-scene;"\'=HYPERLINK(""http://x"",""y"")"\n')
        self.assertEqual(r.data["updated"], 1, r.data)
        self.assertEqual(CartoonPreset.objects.get(pk=self.lib.pk).description, '=HYPERLINK("http://x","y")')

    def test_damaged_utf8_is_refused_not_garbled(self):
        raw = ("slug;description\nlib-scene;" + "Герой на крыше " * 5).encode("utf-8") + b"\xff\n"
        f = SimpleUploadedFile("scenes.csv", raw, content_type="text/csv")
        r = self.api.post(self.url("studio-scenes-import"), {"file": f, "dry_run": "1"}, format="multipart")
        self.assertEqual(r.status_code, 400)
        self.assertIn("битые символы", r.data["detail"])
        # Настоящий cp1251 из старого Excel читается.
        f = SimpleUploadedFile("scenes.csv", "slug;description\nlib-scene;Сюжет\n".encode("cp1251"))
        r = self.api.post(self.url("studio-scenes-import"), {"file": f, "dry_run": "1"}, format="multipart")
        self.assertEqual((r.status_code, r.data["updated"]), (200, 1), r.data)

    def test_used_in_is_not_multiplied_by_tag_filter(self):
        from cartoon.models import CartoonCharacter, CartoonProject

        hero = CartoonCharacter.objects.create(name="Лис", image="cartoon/characters/fox.jpg", is_public=True)
        for _ in range(3):
            project = CartoonProject.objects.create(user=self.user, character=hero)
            CartoonScene.objects.create(project=project, preset=self.lib)
        r = self.api.get(self.url("studio-scenes"), {"tag": self.sketch.pk, "stage": "all"})
        row = next(x for x in r.data["results"] if x["slug"] == "lib-scene")
        self.assertEqual(row["used_in"], 3)
        # Номер рубрики — только ASCII-цифры: «²» — отказ, а не падение.
        self.assertEqual(self.api.get(self.url("studio-scenes"), {"tag": "²"}).status_code, 400)

    def test_dry_run_reports_and_changes_nothing(self):
        before = self.logs().count()
        r = self.upload("slug;themes;title\nlib-scene;Семья;\nnew-one;;Новая сцена\nbad;Нет такой;X\n", dry_run="1")
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data["updated"], r.data["created"], len(r.data["errors"])), (1, 1, 1))
        self.assertIn("не найдена", r.data["errors"][0]["error"])
        self.assertEqual(set(self.lib.tags.values_list("slug", flat=True)), {"f-sketches", "f-sketches-2", "t-love"})
        self.assertFalse(CartoonPreset.objects.filter(slug="new-one").exists())
        self.assertEqual(self.logs().count(), before)

    def test_import_updates_by_slug_creates_drafts_and_keeps_empty_cells(self):
        content = ("slug;title;formats;themes;technique;description;is_pick\n"
                   "lib-scene;;Мемы;Любовь и отношения / Свидание;Твист;;1\n"
                   "new-one;Новая сцена;f-sketches-2;;;Сюжет новой сцены;\n")
        r = self.upload(content)
        self.assertEqual(r.status_code, 200, r.data)
        self.assertEqual((r.data["updated"], r.data["created"], r.data["errors"]), (1, 1, []))
        lib = CartoonPreset.objects.get(pk=self.lib.pk)
        self.assertEqual(set(lib.tags.values_list("slug", flat=True)), {"f-memes", "t-love", "t-love-date"})
        self.assertEqual((lib.title, lib.description, lib.is_pick, lib.technique_id),
                         ("Крыша", "Герой на крыше", True, self.twist.pk))
        new = CartoonPreset.objects.get(slug="new-one")
        self.assertEqual((new.is_active, new.description, new.scene_prompt), (False, "Сюжет новой сцены", ""))
        self.assertEqual(set(new.tags.values_list("slug", flat=True)), {"f-sketches", "f-sketches-2"})

    def test_import_json_and_limits(self):
        payload = json.dumps([{"slug": "lib-scene", "themes": ["t-family"]}])
        r = self.upload(payload, name="x.json")
        self.assertEqual(r.data["updated"], 1, r.data)
        self.assertEqual(set(self.lib.tags.values_list("slug", flat=True)), {"f-sketches", "f-sketches-2", "t-family"})
        self.assertEqual(self.api.post(self.url("studio-scenes-import"), {}, format="multipart").status_code, 400)
        self.assertEqual(self.upload("slug;title\n;Без кода\n").data["errors"][0]["error"], "Нет кода сцены (slug)")


class PublicLibraryTests(CatalogCase):
    def test_tags_and_taxonomy_only_where_scenes_are(self):
        self.lib.tags.add(self.sketch, self.two, self.love)
        self.lib.description = "Герой на крыше"
        self.lib.save(update_fields=["description"])
        data = self.presets_api(lang="en")
        row = next(p for p in data["presets"] if p["slug"] == "lib-scene")
        self.assertEqual(row["tags"], ["f-sketches", "f-sketches-2", "t-love"])
        self.assertEqual(row["description"], "Герой на крыше")
        tax = data["taxonomy"]
        self.assertEqual([c["slug"] for c in tax["formats"]], ["f-sketches"])
        self.assertEqual(tax["formats"][0]["title"], "Sketches")  # перевод, пустой — русское название
        self.assertEqual([s["slug"] for s in tax["formats"][0]["subs"]], ["f-sketches-2"])
        self.assertEqual([c["slug"] for c in tax["themes"]], ["t-love"])
        self.assertEqual(tax["themes"][0]["subs"], [])  # «Свидание» ни у одной показанной сцены
        # Прежние поля для бота на месте.
        self.assertIn("categories", data)
        self.assertIn("category", row)

    def test_hidden_category_hides_its_subtopics_and_technique_is_private(self):
        self.lib.tags.add(self.sketch, self.two)
        self.lib.technique = self.twist
        self.lib.save(update_fields=["technique"])
        CartoonTag.objects.filter(pk=self.sketch.pk).update(is_active=False)
        data = self.presets_api()
        row = next(p for p in data["presets"] if p["slug"] == "lib-scene")
        self.assertEqual(row["tags"], [])
        self.assertEqual(data["taxonomy"], {"formats": [], "themes": []})
        self.assertNotIn("technique", row)

    def test_popular_is_by_successful_launches(self):
        for i in range(6):
            self.make_live(f"p{i}", f"Сцена {i}", usage_count=10 - i)
        self.make_live("never", "Ни разу", usage_count=0)
        hidden = self.make_live("gone", "Архивная", usage_count=99)
        CartoonPreset.objects.filter(pk=hidden.pk).update(is_active=False, archived_at=timezone.now())
        data = self.presets_api()
        self.assertEqual(data["popular"], [f"p{i}" for i in range(6)])
        self.assertNotIn("gone", {p["slug"] for p in data["presets"]})

    def test_popular_waits_for_enough_launches(self):
        for i in range(5):
            self.make_live(f"p{i}", f"Сцена {i}", usage_count=1)
        self.assertEqual(self.presets_api()["popular"], [])


class UsageCountTests(_Pipeline):
    def test_successful_shot_counts_for_popular(self):
        project = self.project(model=MINI, resolution="480p", duration=5)
        scene = self.scene(project)
        response, _ = self.render(scene)
        self.assertEqual(response.status_code, 200, response.content)
        before = CartoonPreset.objects.get(pk=scene.preset_id).usage_count
        seen = self.shoot(scene)
        self.assertEqual(seen["result"]["status"], "ready", seen["result"])
        self.assertEqual(CartoonPreset.objects.get(pk=scene.preset_id).usage_count, before + 1)
        self.assertEqual(scene.status, CartoonScene.STATUS_READY)


class RenderGoneSceneTests(_Pipeline):
    """Сцену библиотеки сняли на доработку и очистили промпт (черновик без промпта, B3):
    у людей она уже в ленте. «Снять» — 409, ничего не снято и не списано."""

    def test_scene_without_prompt_is_not_rendered_or_charged(self):
        project = self.project(model=MINI, resolution="480p", duration=5)
        scene = self.scene(project)
        CartoonPreset.objects.filter(pk=scene.preset_id).update(scene_prompt="  ", is_active=False)
        balance = self.user.token_balance
        response, delay = self.render(scene)
        self.assertEqual(response.status_code, 409, response.content)
        self.assertEqual(response.data["error_code"], "scene_unavailable")
        delay.assert_not_called()
        self.user.refresh_from_db()
        self.assertEqual(self.user.token_balance, balance)
        self.assertNotEqual(scene.status, CartoonScene.STATUS_NEW)
        # Пересъёмка — тот же отказ.
        response, delay = self.reshoot(scene)
        self.assertEqual(response.status_code, 409, response.content)
        delay.assert_not_called()

    def test_unpublished_scene_with_prompt_still_renders(self):
        # Снятая с публикации сцена с рабочим промптом у людей в ленте снимается, как раньше.
        project = self.project(model=MINI, resolution="480p", duration=5)
        scene = self.scene(project)
        CartoonPreset.objects.filter(pk=scene.preset_id).update(is_active=False)
        response, delay = self.render(scene)
        self.assertEqual(response.status_code, 200, response.content)
        delay.assert_called_once()


class DjangoAdminPublishGuardTests(CatalogCase):
    """Запасной путь — Django-админка: галочка «Показывать» в списке не обходит правило публикации."""

    def form(self, preset, **data):
        # Та самая форма строки списка, которую собирает Django (get_changelist_formset), —
        # не своя сборка: своя проходила проверку, а настоящая про PresetAdminForm не знала.
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        request = RequestFactory().get("/admin/cartoon/cartoonpreset/")
        request.user = self.staff
        Form = site._registry[CartoonPreset].get_changelist_formset(request).form
        body = {"is_active": "on", "sort_order": preset.sort_order}
        body.update(data)
        return Form(data=body, instance=preset)

    def test_changelist_form_is_the_guarded_one(self):
        from django.contrib.admin.sites import site
        from django.test import RequestFactory

        from cartoon.admin import PresetAdminForm

        request = RequestFactory().get("/admin/cartoon/cartoonpreset/")
        request.user = self.staff
        self.assertTrue(issubclass(site._registry[CartoonPreset].get_changelist_formset(request).form,
                                   PresetAdminForm))

    def test_archived_scene_cannot_be_switched_on(self):
        from django.utils import timezone as tz

        CartoonPreset.objects.filter(pk=self.lib.pk).update(is_active=False, archived_at=tz.now())
        self.lib.refresh_from_db()
        form = self.form(self.lib)
        self.assertFalse(form.is_valid())
        self.assertIn("Опубликовать нельзя", str(form.errors))

    def test_draft_cannot_be_switched_on(self):
        draft = CartoonPreset.objects.create(slug="dr", title="Черновик", image_model=self.image,
                                             video_model=self.video, is_active=False)
        form = self.form(draft)
        self.assertFalse(form.is_valid())
        self.assertIn("Опубликовать нельзя", str(form.errors))

    def test_ready_scene_switches_on_and_live_scene_keeps_sorting(self):
        CartoonPreset.objects.filter(pk=self.lib.pk).update(is_active=False)
        self.lib.refresh_from_db()
        self.assertTrue(self.form(self.lib).is_valid())
        old = CartoonPreset.objects.create(slug="old", title="Старая", scene_prompt="x", is_active=True,
                                           image_model=self.image, video_model=self.video)
        # Опубликованная до правила сцена без превью: менять порядок можно, это не публикация.
        self.assertTrue(self.form(old, sort_order=5).is_valid())
