# -*- coding: utf-8 -*-
"""«История действий» (Fara, 10.12.2026): за что списались кредиты и за что — нет.

Главное, что держат тесты:
- каждое движение кредитов есть в ленте ровно один раз;
- генерация, выданная за деньги, второй строкой не появляется (иначе «двойное списание»),
  а неудача, «в работе» и бесплатная — появляются с «0 кр»;
- фото реального человека → понятная причина, а сырой ответ провайдера человек не видит;
- чужое не видно; админка — только сотруднику и с сырой ошибкой;
- страницы по курсору не теряют и не повторяют строки даже при одинаковом времени.
"""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from ai.models import GenerationLog, GPTModels
from cartoon.models import CartoonCharacter, CartoonPreset, CartoonProject, CartoonScene
from plans import history, history_errors
from plans.models import TokenPackage, TokenTransaction

REAL_PERSON_RAW = ('video submit http 400: {"error":{"message":"HTTP 400: The request failed because the input '
                   "image 'content[1]' may contain real person. Request id: 0217SECRETREQ\"}}")
OUR_ACCOUNT_RAW = '{"error":{"message":"Insufficient credits. Add more using https://openrouter.ai/settings/credits"}}'


def _user(email, balance=1000, staff=False):
    user = get_user_model().objects.create_user(email=email, password="x-12345678")
    user.token_balance = balance
    user.is_staff = staff
    user.save(update_fields=["token_balance", "is_staff"])
    return user


def _client(user=None):
    client = APIClient()
    if user is not None:
        client.force_authenticate(user)
    return client


class _Base(TestCase):
    def setUp(self):
        self.user = _user("h@example.com")
        self.t0 = timezone.now() - timedelta(hours=1)

    def at(self, obj, minutes):
        type(obj).objects.filter(pk=obj.pk).update(created_at=self.t0 + timedelta(minutes=minutes))
        obj.refresh_from_db()
        return obj

    def tx(self, minutes, delta, reason, meta=None, user=None, balance=500):
        row = TokenTransaction.objects.create(user=user or self.user, delta=delta, reason=reason,
                                              balance_after=balance, meta=meta)
        return self.at(row, minutes)

    def gen(self, minutes, status, *, kind="video", source="vstudio", charged=0, planned=37, error="",
            model="bytedance/seedance-2.0-mini", prompt="кот бежит", params=None, scene_id=None, user=None):
        row = GenerationLog.objects.create(user=user or self.user, kind=kind, source=source, status=status,
                                           credits_charged=charged, credits_planned=planned, error=error,
                                           model=model, prompt=prompt, params=params or {}, scene_id=scene_id)
        return self.at(row, minutes)

    def page(self, user=None, **params):
        response = _client(user or self.user).get("/api/plans/history/", params)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()


class FeedTests(_Base):
    def test_empty(self):
        body = self.page()
        self.assertEqual((body["items"], body["next"]), ([], None))
        self.assertEqual(body["summary"], {"days": 30, "spent": 0, "received": 0, "failed": 0})

    def test_money_and_free_attempts_without_doubles(self):
        self.tx(1, 500, "purchase", {"tokens": 500, "package_id": None, "bonus_tokens": 0})
        paid = self.gen(2, GenerationLog.STATUS_DELIVERED, charged=37)
        self.tx(3, -37, "vstudio_video", {"take": "t1", "model": "bytedance/seedance-2.0-mini",
                                         "genlog": paid.pk})
        self.gen(4, GenerationLog.STATUS_FAILED, error=REAL_PERSON_RAW)
        self.gen(5, GenerationLog.STATUS_DELIVERED, kind="voice", source="studio", charged=0, planned=0,
                 model="voiceid123")
        self.gen(6, GenerationLog.STATUS_SUBMITTED)
        items = self.page()["items"]
        self.assertEqual([i["id"].split(":")[0] for i in items], ["gen", "gen", "gen", "tx", "tx"])
        running, free, failed, charge, purchase = items
        self.assertEqual((running["status"], running["credits"], running["planned"]), ("running", 0, 37))
        self.assertEqual((free["status"], free["kind"], free["credits"], free["model"]), ("done", "voice", 0, ""))
        self.assertEqual((failed["status"], failed["error"], failed["credits"]), ("failed", "real_person", 0))
        self.assertEqual((charge["kind"], charge["area"], charge["credits"]), ("video", "vstudio", -37))
        self.assertEqual((purchase["kind"], purchase["credits"]), ("purchase", 500))
        # Выданная за деньги генерация — только строкой списания.
        self.assertNotIn(f"gen:{paid.pk}", [i["id"] for i in items])

    def test_raw_provider_text_never_reaches_the_person(self):
        self.gen(1, GenerationLog.STATUS_FAILED, error=REAL_PERSON_RAW)
        self.gen(2, GenerationLog.STATUS_FAILED, error=OUR_ACCOUNT_RAW)
        body = self.page()
        dump = json.dumps(body, ensure_ascii=False)
        for secret in ("0217SECRETREQ", "openrouter.ai", "Insufficient credits", "admin"):
            self.assertNotIn(secret, dump)
        self.assertEqual([i["error"] for i in body["items"]], ["service", "real_person"])

    def test_someone_elses_rows_are_not_shown(self):
        other = _user("o@example.com")
        self.tx(1, -5, "chat", {"model": "x/y"}, user=other)
        self.gen(2, GenerationLog.STATUS_FAILED, user=other)
        self.assertEqual(self.page()["items"], [])
        self.assertEqual(len(self.page(user=other)["items"]), 2)

    def test_needs_login(self):
        self.assertEqual(_client().get("/api/plans/history/").status_code, 401)

    def test_stale_open_generation_is_not_running_forever(self):
        row = self.gen(1, GenerationLog.STATUS_SUBMITTED)
        GenerationLog.objects.filter(pk=row.pk).update(updated_at=timezone.now() - timedelta(hours=7))
        item = self.page()["items"][0]
        self.assertEqual((item["status"], item["error"]), ("failed", history_errors.NOT_DELIVERED))
        self.assertEqual([i["id"] for i in self.page(filter="failed")["items"]], [item["id"]])

    def test_lost_generation_reads_as_not_delivered(self):
        self.gen(1, GenerationLog.STATUS_LOST, error="ролик снят, но не выдан: boom")
        self.assertEqual(self.page()["items"][0]["error"], "not_delivered")

    def test_lost_with_a_model_refusal_reads_as_the_refusal(self):
        self.gen(1, GenerationLog.STATUS_LOST, error="провайдер вернул failed")
        self.assertEqual(self.page()["items"][0]["error"], "provider_failed")


class FilterTests(_Base):
    def setUp(self):
        super().setUp()
        self.tx(1, 500, "purchase")
        self.tx(2, -12, "cartoon_scene", {"scene": 1, "project": 1})
        self.tx(3, 5, "daily_bonus")
        self.gen(4, GenerationLog.STATUS_FAILED, error="отклонено модерацией")
        self.gen(5, GenerationLog.STATUS_DELIVERED, kind="voice", source="studio", charged=0)

    def kinds(self, flt):
        return [(i["kind"], i["credits"], i["status"]) for i in self.page(filter=flt)["items"]]

    def test_filters(self):
        self.assertEqual(self.kinds("spend"), [("video", -12, "done")])
        self.assertEqual(self.kinds("income"), [("daily_bonus", 5, "done"), ("purchase", 500, "done")])
        self.assertEqual(self.kinds("failed"), [("video", 0, "failed")])
        self.assertEqual(len(self.page(filter="all")["items"]), 5)
        self.assertEqual(len(self.page(filter="что-то")["items"]), 5)

    def test_summary(self):
        self.assertEqual(self.page()["summary"], {"days": 30, "spent": 12, "received": 505, "failed": 1})


class PagingTests(_Base):
    def test_pages_cover_every_row_once_even_with_equal_times(self):
        expected = set()
        for n in range(40):
            expected.add(f"tx:{self.tx(n // 2, -1, 'chat').pk}")
            if n % 3 == 0:
                expected.add(f"gen:{self.gen(n // 2, GenerationLog.STATUS_FAILED).pk}")
        seen, cursor, pages = [], None, 0
        while True:
            params = {"limit": 7}
            if cursor:
                params["cursor"] = cursor
            body = self.page(**params)
            # Итог за 30 дней — только на первой странице.
            self.assertEqual("summary" in body, cursor is None)
            seen += [i["id"] for i in body["items"]]
            pages += 1
            cursor = body["next"]
            if not cursor:
                break
        self.assertEqual(len(seen), len(set(seen)))
        self.assertEqual(set(seen), expected)
        self.assertGreater(pages, 5)

    def test_bad_cursor_is_the_first_page(self):
        self.tx(1, 5, "bonus")
        for bad in ("abc", "2026-13-40|1|1", "2026-12-10T10:00:00+00:00|9|1", "x|y|z"):
            self.assertEqual(len(self.page(cursor=bad)["items"]), 1)

    def test_limit_is_clamped(self):
        for n in range(3):
            self.tx(n, 1, "bonus")
        self.assertEqual(len(self.page(limit=0)["items"]), 1)
        self.assertEqual(len(self.page(limit="много")["items"]), 3)


class DailyBonusTests(_Base):
    def test_bonuses_in_a_row_are_one_line_for_the_person_and_every_line_for_staff(self):
        for n in range(4):
            self.tx(n, 5, "daily_bonus")
        self.tx(10, -3, "chat")
        self.tx(11, 5, "daily_bonus")
        items = self.page()["items"]
        self.assertEqual([(i["kind"], i["credits"], i.get("count")) for i in items],
                         [("daily_bonus", 5, None), ("chat", -3, None), ("daily_bonus", 20, 4)])
        staff = _user("staff@example.com", staff=True)
        response = _client(staff).get(f"/api/manage/users/{self.user.pk}/history/")
        self.assertEqual(len(response.json()["items"]), 6)


class EnrichmentTests(_Base):
    def test_studio_scene_vstudio_take_package_and_chat(self):
        model = GPTModels.objects.create(name="Seedance 2.0 Mini", openrouter_id="bytedance/seedance-2.0-mini",
                                         max_tokens=10, markup_coefficient=Decimal("4"))
        preset = CartoonPreset.objects.create(slug="grad", title="Выпускной", title_en="Graduation",
                                              is_active=True, scene_prompt="x", image_model=model,
                                              video_model=model)
        hero = CartoonCharacter.objects.create(name="Кот", name_en="Cat", image="c.png", is_public=True)
        project = CartoonProject.objects.create(user=self.user, character=hero)
        scene = CartoonScene.objects.create(project=project, preset=preset, order=0, dialogue="Ура, получилось!")
        package = TokenPackage.objects.create(name="Старт", name_en="Start", tokens=500, price=Decimal("99"))
        self.tx(1, -37, "cartoon_scene", {"scene": scene.pk, "project": project.pk})
        self.tx(2, -5, "cartoon_character", {"character": hero.pk})
        self.tx(3, 500, "purchase", {"tokens": 500, "package_id": package.pk, "bonus_tokens": 50})
        self.gen(4, GenerationLog.STATUS_FAILED, source="studio", scene_id=scene.pk, error=REAL_PERSON_RAW,
                 prompt="The camera executes a smooth tilt")
        items = {i["id"].split(":")[0] + i["kind"]: i for i in self.page(lang="en")["items"]}
        self.assertEqual(items["txvideo"]["title"], "Graduation")
        self.assertEqual(items["txcharacter"]["title"], "Cat")
        self.assertEqual((items["txpurchase"]["title"], items["txpurchase"]["bonus"]), ("Start", 50))
        failed = items["genvideo"]
        # Человеку — его реплика, а не английский промпт режиссёра.
        self.assertEqual((failed["title"], failed["text"], failed["model"]),
                         ("Graduation", "Ура, получилось!", "Seedance 2.0 Mini"))

    def test_keyframe_without_scene_is_a_try_on(self):
        self.tx(1, -5, "cartoon_keyframe", {"character": 1, "preset": 1, "custom": False})
        self.assertEqual(self.page()["items"][0]["kind"], "tryon")

    def test_unknown_reason_still_shows_the_money(self):
        self.tx(1, -7, "something_new", {"x": 1})
        item = self.page()["items"][0]
        self.assertEqual((item["kind"], item["area"], item["credits"]), ("other", "other", -7))
        self.assertNotIn("reason", item)
        self.assertNotIn("admin", item)

    def test_missing_objects_do_not_break_the_feed(self):
        self.tx(1, -37, "cartoon_scene", {"scene": 999999, "project": 1})
        self.tx(2, -37, "vstudio_video", {"genlog": "not-a-number", "model": None})
        self.tx(3, -1, "chat", None)
        self.assertEqual(len(self.page()["items"]), 3)


class DetailTests(_Base):
    def test_chat_notes_and_image(self):
        self.tx(1, -3, "chat", {"interrupted": True, "model": "x/y"})
        self.tx(2, -4, "chat", {"partial": True, "required": 9})
        self.tx(3, -37, "chat", {"video": True, "recovered": True, "generation_log": 1})
        self.tx(4, -6, "chat", {"image": True, "model": "black-forest-labs/flux.2-pro"})
        self.tx(5, 0, "chat", {"model": "x/free:free"})
        items = self.page()["items"]
        self.assertEqual([(i["kind"], i["credits"], i.get("note")) for i in items],
                         [("chat", 0, None), ("image", -6, None), ("video", -37, "recovered"),
                          ("chat", -4, "partial"), ("chat", -3, "interrupted")])
        self.assertEqual(items[1]["model"], "flux.2-pro")

    def test_wallet_details(self):
        self.tx(1, -10, "transfer_out", {"to_user_id": 9, "to_label": "@friend", "comment": "за обед"})
        self.tx(2, 5, "transfer_in", {"from_user_id": 9, "from_label": "@friend", "comment": ""})
        self.tx(3, 15, "referral", {"order_id": "o1", "from_user_id": 9, "percent": 10, "base_credits": 150})
        self.tx(4, -15, "refund", {"kind": "referral_clawback", "order_id": "o1", "share_tx": 3})
        self.tx(5, -150, "refund", {"kind": "chargeback_clawback", "order_id": "o2", "credited": 150})
        self.tx(6, -40, "admin", {"kind": "merge_out", "merge_into": 9, "moved": 40})
        self.tx(7, 40, "admin", {"kind": "merge_in", "merge_from": 9})
        self.tx(8, 30, "subscription", {"subscription_id": 1, "window_id": 2, "index": 0, "top_up": True})
        self.tx(9, -5, "admin", {"by": "boss@esai.kg", "note": "внутреннее"})
        items = list(reversed(self.page()["items"]))
        self.assertEqual([(i["kind"], i["credits"]) for i in items],
                         [("transfer_out", -10), ("transfer_in", 5), ("referral", 15), ("referral_clawback", -15),
                          ("refund", -150), ("account_merge_out", -40), ("account_merge_in", 40),
                          ("subscription", 30), ("admin", -5)])
        self.assertEqual((items[0]["title"], items[0]["text"]), ("@friend", "за обед"))
        self.assertEqual(items[2]["percent"], 10)
        self.assertEqual(items[7]["note"], "top_up")
        dump = json.dumps(items, ensure_ascii=False)
        for private in ("boss@esai.kg", "внутреннее", "order_id", "from_user_id"):
            self.assertNotIn(private, dump)

    def test_every_code_has_a_label_on_the_site(self):
        from pathlib import Path

        from django.conf import settings

        root = Path(settings.BASE_DIR).parent / "next" / "src" / "locales"
        if not root.exists():
            self.skipTest("нет фронтенда рядом")
        for lang in ("ru", "en", "kg"):
            words = json.loads((root / lang / "history.json").read_text(encoding="utf-8"))
            with self.subTest(lang=lang):
                self.assertEqual(set(words["kind"]) - history.KINDS, set(), "лишние подписи")
                self.assertEqual(history.KINDS - set(words["kind"]), set(), "нет подписи")
                self.assertEqual(history.AREAS - set(words["area"]), set())
                self.assertEqual(set(history_errors.CODES) - set(words["error"]), set())
                self.assertEqual(history.NOTES - set(words["note"]), set())


class LegacyScaleTests(_Base):
    def test_rows_before_the_credit_rescale_are_staff_only(self):
        old = self.tx(1, -15000, "chat", balance=135000)
        TokenTransaction.objects.filter(pk=old.pk).update(created_at=history.LEGACY_BEFORE - timedelta(hours=3))
        self.tx(2, -15, "chat", balance=120)
        self.assertEqual([i["credits"] for i in self.page()["items"]], [-15])
        staff = _user("staff@example.com", staff=True)
        items = _client(staff).get(f"/api/manage/users/{self.user.pk}/history/").json()["items"]
        self.assertEqual([(i["credits"], i["balance_after"], i["admin"]["legacy"]) for i in items],
                         [(-15, 120, False), (-15, 135, True)])
        self.assertEqual(items[1]["admin"]["raw_delta"], -15000)


class StudioAttemptTests(_Base):
    def test_studio_attempts_from_the_journal(self):
        model = GPTModels.objects.create(name="Nano Banana", openrouter_id="google/gemini-2.5-flash-image",
                                         max_tokens=10, markup_coefficient=Decimal("4"))
        preset = CartoonPreset.objects.create(slug="park", title="Парк", title_kg="Сейил бак", is_active=True,
                                              scene_prompt="x", image_model=model, video_model=model)
        hero = CartoonCharacter.objects.create(name="Кот", name_kg="Мышык", image="c.png", is_public=True)
        self.gen(1, GenerationLog.STATUS_FAILED, kind="keyframe", source="studio", model=model.openrouter_id,
                 params={"what": "tryon", "preset": preset.pk, "character": hero.pk}, error="content moderation")
        self.gen(2, GenerationLog.STATUS_FAILED, kind="image", source="studio", model=model.openrouter_id,
                 params={"what": "character"}, prompt="девочка с косичками", error="SAFETY")
        self.tx(3, -7, "cartoon_keyframe", {"preset": preset.pk, "character": hero.pk})
        items = self.page(lang="kg")["items"]
        tryon_tx, character, tryon = items
        self.assertEqual((tryon_tx["kind"], tryon_tx["title"], tryon_tx["text"]), ("tryon", "Сейил бак", "Мышык"))
        self.assertEqual((character["kind"], character["text"], character["model"]),
                         ("character", "девочка с косичками", "Nano Banana"))
        self.assertEqual((tryon["kind"], tryon["title"], tryon["error"]), ("tryon", "Сейил бак", "moderation"))

    def test_chat_video_failure_shows_the_chat(self):
        from ai.models import AiChatSession

        session = AiChatSession.objects.create(user=self.user, title="Мой кот")
        row = self.gen(1, GenerationLog.STATUS_FAILED, source="chat", error=REAL_PERSON_RAW)
        GenerationLog.objects.filter(pk=row.pk).update(session=session)
        item = self.page()["items"][0]
        self.assertEqual((item["area"], item["title"], item["error"]), ("chat", "Мой кот", "real_person"))

    def test_user_cancel(self):
        self.gen(1, GenerationLog.STATUS_FAILED, source="chat",
                 error="отменено пользователем (провайдер мог успеть взять деньги)")
        self.assertEqual(self.page()["items"][0]["error"], "cancelled")


class AdminTests(_Base):
    def test_staff_sees_raw_details(self):
        self.gen(1, GenerationLog.STATUS_FAILED, error=REAL_PERSON_RAW)
        self.tx(2, -5, "admin", {"by": "boss", "note": "компенсация"})
        staff = _user("staff@example.com", staff=True)
        body = _client(staff).get(f"/api/manage/users/{self.user.pk}/history/").json()
        self.assertEqual(body["user"]["id"], self.user.pk)
        tx_item, gen_item = body["items"]
        self.assertEqual(tx_item["admin"]["meta"], {"by": "boss", "note": "компенсация"})
        self.assertIn("0217SECRETREQ", gen_item["admin"]["error"])
        self.assertEqual(gen_item["error"], "real_person")

    def test_only_staff(self):
        self.assertEqual(_client(self.user).get(f"/api/manage/users/{self.user.pk}/history/").status_code, 403)
        self.assertEqual(_client().get(f"/api/manage/users/{self.user.pk}/history/").status_code, 401)
        staff = _user("staff@example.com", staff=True)
        self.assertEqual(_client(staff).get("/api/manage/users/999999/history/").status_code, 404)

    def test_no_store(self):
        response = _client(self.user).get("/api/plans/history/")
        self.assertIn("no-store", response["Cache-Control"])
