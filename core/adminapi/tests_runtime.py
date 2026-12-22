# -*- coding: utf-8 -*-
"""Одно чтение настроек на ответ витрины (22.12.2026) и лимиты запросов без входа."""
from unittest import mock

from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.settings import api_settings
from rest_framework.test import APIClient

from adminapi import runtime
from ai.models import SharedVideo

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache", "LOCATION": "runtime"}}


@override_settings(CACHES=CACHES)
class OneReadingTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_setting_is_read_once_inside_and_every_time_outside(self):
        runtime.set_runtime("price_markup_pct", "40")
        with mock.patch.object(runtime, "_stored", wraps=runtime._stored) as read:
            with runtime.one_reading():
                for _ in range(5):
                    self.assertEqual(runtime.get_runtime("price_markup_pct", 0), 40)
            self.assertEqual(read.call_count, 1)
            runtime.get_runtime("price_markup_pct", 0)
            runtime.get_runtime("price_markup_pct", 0)
        self.assertEqual(read.call_count, 3)

    def test_nothing_is_remembered_after_the_block(self):
        runtime.set_runtime("price_markup_pct", "40")
        with runtime.one_reading():
            runtime.get_runtime("price_markup_pct", 0)
        runtime.set_runtime("price_markup_pct", "55")
        with runtime.one_reading():
            self.assertEqual(runtime.get_runtime("price_markup_pct", 0), 55)

    def test_own_change_is_seen_inside_the_block(self):
        with runtime.one_reading():
            self.assertEqual(runtime.get_runtime("price_markup_pct", 7), 7)
            runtime.set_runtime("price_markup_pct", "55")
            self.assertEqual(runtime.get_runtime("price_markup_pct", 7), 55)
            runtime.delete_runtime("price_markup_pct")
            self.assertEqual(runtime.get_runtime("price_markup_pct", 7), 7)

    def test_nested_block_and_error_leave_no_trace(self):
        with self.assertRaises(ZeroDivisionError):
            with runtime.one_reading():
                with runtime.one_reading():
                    1 / 0
        self.assertIsNone(runtime._reading.get())


@override_settings(CACHES=CACHES)
class AnonLimitTests(TestCase):
    def setUp(self):
        cache.clear()
        self.client = APIClient()

    def _rates(self, **rates):
        from rest_framework.throttling import SimpleRateThrottle

        return mock.patch.dict(SimpleRateThrottle.THROTTLE_RATES, rates)

    def test_reading_and_acting_are_counted_apart(self):
        with self._rates(anon="2/min", anon_read="5/min"):
            reads = [self.client.get("/api/plans/packages/").status_code for _ in range(6)]
            self.assertEqual(reads, [200] * 5 + [429])
            acts = [self.client.post("/api/users/signin/", {"email": "нет"}, format="json").status_code
                    for _ in range(3)]
        self.assertEqual(acts, [400, 400, 429])  # вход держит прежний лимит, чтение его не съело

    def test_defaults(self):
        rates = api_settings.DEFAULT_THROTTLE_RATES
        self.assertEqual((rates["anon"], rates["anon_read"], rates["shared_page"]),
                         ("30/min", "240/min", "600/min"))

    def test_shared_video_does_not_close_after_thirty_views(self):
        """Ролик запрашивает сервер Next — один адрес на всех зрителей."""
        SharedVideo.objects.create(slug="abc", kind="video", video_path="x.mp4", is_active=True)
        with mock.patch("ai.views.default_storage") as storage:
            storage.url.return_value = "/media/x.mp4"
            codes = {self.client.get("/api/ai/video/share/abc/").status_code for _ in range(45)}
        self.assertEqual(codes, {200})
        self.assertEqual(SharedVideo.objects.get(slug="abc").views, 45)
