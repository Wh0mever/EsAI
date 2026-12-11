"""Fara 11.12: потолок текста — сколько принимает поставщик, а не 1000–2000.

Форма раньше молча резала вставку по maxLength; теперь лишнее видно, а сервер
отвечает too_long с потолком поля.
"""
from __future__ import annotations

from creative import registry
from creative.registry import get

from .helpers import CreativeTestCase, make_user

LIMITS = {
    "motion-transfer": ("prompt", 10000),
    "object-swap": ("prompt", 10000),
    "character-motion": ("prompt", 10000),
    "item-swap": ("prompt", 10000),
    "restyle": ("prompt", 10000),
    "ad-creative": ("prompt", 8000),
    "photo-restyle": ("prompt", 5000),
    "ad-campaign": ("prompt", 5000),
    "ad-poster": ("prompt", 5000),
    "product-ad": ("prompt", 5000),
    "script-to-video": ("prompt", 5000),
    # Поставщик предела не называет — оставлены как были.
    "text-to-image": ("prompt", 1500),
    "portrait": ("prompt", 1500),
    "virtual-blogger": ("brief", 1000),
}


class PromptLimitTests(CreativeTestCase):
    def setUp(self):
        super().setUp()
        self.user = make_user(balance=1000)

    def codes(self, tool_id, field, n):
        v = registry.validate(get(tool_id), {field: "я" * n}, user=self.user, catalog_lookup=lambda *a, **k: None)
        return {(e["field"], e["code"]): e for e in v.errors}

    def test_every_text_field_matches_the_table(self):
        for tool_id, (field, limit) in LIMITS.items():
            spec = next(f for f in get(tool_id).fields if f.name == field)
            self.assertEqual(spec.max_len, limit, tool_id)

    def test_limit_itself_passes_one_more_is_explained(self):
        for tool_id, (field, limit) in LIMITS.items():
            self.assertNotIn((field, "too_long"), self.codes(tool_id, field, limit), tool_id)
            err = self.codes(tool_id, field, limit + 1).get((field, "too_long"))
            self.assertIsNotNone(err, tool_id)
            self.assertEqual(err.get("max"), limit, tool_id)
