# -*- coding: utf-8 -*-
"""Журнал генераций пишет СПИСАННОЕ, а не цену (ревью «Истории действий», 11.12.2026).

Если баланс ушёл на другое, пока видео или картинка в чате делались, списывается
остаток (или ничего). Раньше журнал всё равно записывал полную цену: «История
действий» считала генерацию оплаченной и прятала её, а списания за неё в ленте
не было — у человека результат пропадал из истории совсем. Сами деньги эта правка
не трогает: списывается то же, что и раньше.
"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings

from ai.generation import run_video_generation
from ai.models import AiChatSession, GenerationLog, GPTModels
from ai.tests_chat_done_flags import FLEX, ChatFlagsBase, _model
from ai.tests_genlog import CFG, PARAMS, TEST_CACHES, _resp
from ai.tests_pricing_chat import PICTURE
from plans import history


def _drain(user, left: int) -> None:
    """Баланс ушёл на другое (другая вкладка), пока генерация шла."""
    get_user_model().objects.filter(pk=user.pk).update(token_balance=left)


@override_settings(CACHES=TEST_CACHES)
class ChatVideoChargedTests(TestCase):
    PRICE = 210

    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(email="drain@example.com", password="x")
        self.user.token_balance = 500
        self.user.save(update_fields=["token_balance"])
        self.model = GPTModels.objects.create(
            name="Seedance", openrouter_id="bytedance/seedance-2.5", max_tokens=1000,
            markup_coefficient=42, category="video", is_active=True)
        self.session = AiChatSession.objects.create(user=self.user, title="Видео")

    def shoot(self, left: int):
        def get(url, **kwargs):
            if url.endswith("/videos/gen-vid-1"):
                _drain(self.user, left)
                return _resp(200, {"status": "completed", "unsigned_urls": ["http://cdn/v.mp4"],
                                   "usage": {"cost": 1.1652}})
            return _resp(200, content=b"mp4-bytes")

        with patch("ai.handlers._video_model_params", return_value=PARAMS), \
                patch("ai.handlers._openrouter_config", return_value=CFG), \
                patch("ai.handlers._openrouter_video_catalog", return_value={}), \
                patch("requests.post", side_effect=lambda *a, **kw: _resp(200, {"id": "gen-vid-1"})), \
                patch("requests.get", side_effect=get), \
                patch("time.sleep", return_value=None):
            frames = list(run_video_generation(
                user=self.user, model_obj=self.model, selected_model_name=self.model.openrouter_id,
                message="кот идёт по пляжу", attachments=[], origin_base="https://esai.kg",
                session=self.session, client_ip="10.0.0.7"))
        self.assertTrue(frames[-1].get("done"), frames[-1])
        self.assertFalse(frames[-1].get("error"), frames[-1])
        self.user.refresh_from_db(fields=["token_balance"])
        return GenerationLog.objects.get()

    def test_full_price_is_journaled_when_it_was_charged(self):
        row = self.shoot(left=500)
        self.assertEqual((row.status, row.credits_charged), (GenerationLog.STATUS_DELIVERED, self.PRICE))
        self.assertEqual(self.user.token_balance, 500 - self.PRICE)

    def test_partial_charge_is_journaled_as_partial(self):
        row = self.shoot(left=50)
        self.assertEqual((row.status, row.credits_charged), (GenerationLog.STATUS_DELIVERED, 50))
        self.assertEqual(self.user.token_balance, 0)
        (item,) = history.build(self.user)["items"]
        self.assertEqual((item["source"], item["credits"]), ("credits", -50))

    def test_nothing_charged_is_journaled_as_nothing_and_stays_in_the_history(self):
        row = self.shoot(left=0)
        self.assertEqual((row.status, row.credits_charged), (GenerationLog.STATUS_DELIVERED, 0))
        self.assertEqual(self.user.token_balance, 0)
        (item,) = history.build(self.user)["items"]
        self.assertEqual((item["source"], item["kind"], item["status"], item["credits"]),
                         ("generation", "video", "done", 0))


class ChatFluxChargedTests(ChatFlagsBase):
    def setUp(self):
        super().setUp()
        _model(FLEX, "12", "image")

    def draw(self, stream: bool, left: int) -> dict:
        def drained(*args, **kwargs):
            _drain(self.user, left)
            return list(PICTURE), 0.06

        with patch("ai.handlers._flux_generate_image", side_effect=drained):
            return self.post(None, message="нарисуй кота", model=FLEX, stream=stream)

    def test_journal_records_what_was_actually_charged(self):
        for stream in (True, False):
            for left, want in ((100, 12), (5, 5), (0, 0)):
                with self.subTest(stream=stream, left=left):
                    self.set_balance(12)
                    done = self.draw(stream, left)
                    self.assertIsNone(done.get("error"), done)
                    row = GenerationLog.objects.filter(user=self.user, kind="image").latest("pk")
                    self.assertEqual((row.status, row.credits_charged), (GenerationLog.STATUS_DELIVERED, want))
                    self.assertEqual(self.balance(), max(0, left - 12))
