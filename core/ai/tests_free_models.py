# -*- coding: utf-8 -*-
"""Бесплатные модели OpenRouter («:free») — без списания кредитов (клиент 04.12.2026)."""
from types import SimpleNamespace

from django.contrib.auth import get_user_model
from django.test import TestCase

from ai.handlers import _compute_charge, _precise_balance_gate
from ai.model_billing import is_openrouter_free
from plans.wallet import estimated_min_charge


class FreeModelBillingTests(TestCase):
    def setUp(self):
        self.free = SimpleNamespace(openrouter_id="google/gemma-4-26b-a4b-it:free", markup_coefficient="0.001")
        self.paid = SimpleNamespace(openrouter_id="google/gemini-2.5-flash", markup_coefficient="0.001")
        self.user = get_user_model().objects.create_user(email="free-model@example.com", password="x")

    def test_detects_free_suffix(self):
        self.assertTrue(is_openrouter_free(self.free))
        self.assertTrue(is_openrouter_free("nvidia/nemotron-3.5-super-vl:FREE"))
        self.assertFalse(is_openrouter_free(self.paid))
        self.assertFalse(is_openrouter_free("openai/gpt-free-ish"))
        self.assertFalse(is_openrouter_free(None))

    def test_free_message_costs_nothing_paid_still_at_least_one(self):
        msgs = [{"role": "user", "content": "привет"}]
        charged, total, _, _ = _compute_charge(
            {"openrouter_id": self.free.openrouter_id, "markup_coefficient": "0.001", "total_tokens": 900},
            msgs, "ответ", web_search=False)
        self.assertEqual((charged, total), (0, 900))
        paid, _, _, _ = _compute_charge(
            {"openrouter_id": self.paid.openrouter_id, "markup_coefficient": "0.001", "total_tokens": 900},
            msgs, "ответ", web_search=False)
        self.assertEqual(paid, 1)
        # Без usage (оценка) — тоже ноль.
        est, _, _, missing = _compute_charge({"openrouter_id": self.free.openrouter_id}, msgs, "ответ",
                                             web_search=False)
        self.assertEqual((est, missing), (0, True))

    def test_web_search_on_free_model_still_paid(self):
        charged, _, _, _ = _compute_charge(
            {"openrouter_id": self.free.openrouter_id, "markup_coefficient": "0.001", "total_tokens": 900},
            [], "ответ", web_search=True)
        self.assertGreater(charged, 0)  # поиск — отдельная плата провайдера

    def test_zero_balance_can_write_to_free_model(self):
        self.assertEqual(estimated_min_charge(self.free), 0)
        self.assertGreaterEqual(estimated_min_charge(self.paid), 1)
        self.user.token_balance = 0
        self.user.save(update_fields=["token_balance"])
        msgs = [{"role": "user", "content": "привет"}]
        self.assertIsNone(_precise_balance_gate(self.user, self.free, msgs, limited=True,
                                                web_search=False, model_max_tokens=None))
        gate = _precise_balance_gate(self.user, self.paid, msgs, limited=True,
                                     web_search=False, model_max_tokens=None)
        self.assertEqual(gate["error_code"], "insufficient_balance")
