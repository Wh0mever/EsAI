# -*- coding: utf-8 -*-
"""502/504 из /api/, пришедшего через Cloudflare, уходят наружу как 503.

Жалоба Fara 05.12.2026: «Озвучить весь мультфильм» показывал английскую
ошибку Cloudflare вместо нашего текста — сервер отвечал 502, а Cloudflare
подменял такой ответ своим. Внутренние вызовы (бот, тесты) получают прежний код.
"""
import json
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.http import HttpResponse, JsonResponse
from django.test import RequestFactory, SimpleTestCase, TestCase, override_settings

from core.api_status import ApiUpstreamStatusMiddleware, via_cloudflare

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "api-status-tests"}}
EDGE = {"HTTP_CF_RAY": "8f00aa11bb22cc33-FRA"}


class MiddlewareUnitTests(SimpleTestCase):
    def _run(self, path: str, status: int, **headers):
        response = JsonResponse({"detail": "наш текст"}, status=status)
        middleware = ApiUpstreamStatusMiddleware(lambda request: response)
        return middleware(RequestFactory().get(path, **headers))

    def test_bad_gateway_via_cloudflare_becomes_503_and_keeps_body(self):
        for code in (502, 504):
            with self.subTest(code=code):
                response = self._run("/api/cartoon/projects/1/voice-plan/", code, **EDGE)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response["X-Origin-Status"], str(code))
                self.assertEqual(json.loads(response.content)["detail"], "наш текст")

    def test_connecting_ip_alone_also_means_cloudflare(self):
        response = self._run("/api/x/", 502, HTTP_CF_CONNECTING_IP="203.0.113.7")
        self.assertEqual(response.status_code, 503)

    def test_internal_callers_keep_the_original_code(self):
        """Бот и задачи ходят в ядро напрямую: Cloudflare там нет, менять нечего."""
        response = self._run("/api/x/", 502)
        self.assertEqual(response.status_code, 502)
        self.assertFalse(response.has_header("X-Origin-Status"))

    def test_other_codes_are_untouched(self):
        for code in (200, 400, 402, 429, 500, 503):
            with self.subTest(code=code):
                response = self._run("/api/x/", code, **EDGE)
                self.assertEqual(response.status_code, code)
                self.assertFalse(response.has_header("X-Origin-Status"))

    def test_non_api_paths_are_untouched(self):
        response = self._run("/admin/whatever/", 502, **EDGE)
        self.assertEqual(response.status_code, 502)
        response = ApiUpstreamStatusMiddleware(lambda r: HttpResponse(status=504))(
            RequestFactory().get("/apix/", **EDGE))
        self.assertEqual(response.status_code, 504)

    def test_via_cloudflare(self):
        self.assertTrue(via_cloudflare(RequestFactory().get("/", **EDGE)))
        self.assertFalse(via_cloudflare(RequestFactory().get("/", HTTP_CF_RAY="")))
        self.assertFalse(via_cloudflare(object()))

    def test_installed_first_so_it_sees_every_response(self):
        from django.conf import settings

        self.assertEqual(settings.MIDDLEWARE[0], "core.api_status.ApiUpstreamStatusMiddleware")


@override_settings(CACHES=CACHES)
class VoicePlanThroughStackTests(TestCase):
    """Тот самый случай: модель не написала реплики → человек получает наш текст."""

    def _call(self, **headers):
        from ai.models import GPTModels
        from cartoon import voiceover
        from cartoon.models import CartoonCharacter, CartoonPreset, CartoonProject, CartoonScene
        from rest_framework_simplejwt.tokens import RefreshToken

        user = get_user_model().objects.create_user(email="plan@example.com", password="x-12345678")
        model = GPTModels.objects.create(name="m", openrouter_id="test/m", max_tokens=10,
                                         markup_coefficient=Decimal("4"))
        preset = CartoonPreset.objects.create(slug="walk", title="Прогулка", is_active=True,
                                              scene_prompt="x", image_model=model, video_model=model,
                                              duration=5)
        hero = CartoonCharacter.objects.create(name="Кот", image="cartoon/characters/c.png", is_public=True)
        project = CartoonProject.objects.create(user=user, character=hero)
        CartoonScene.objects.create(project=project, preset=preset, order=0)
        token = str(RefreshToken.for_user(user).access_token)
        voices = [{"id": "m1", "name": "Георгий", "gender": "male", "age": "", "accent": "",
                   "description": "", "use_case": "", "preview": ""}]
        with override_settings(ELEVENLABS_API_KEY="test-key"), \
             patch("cartoon.audio.list_voices", return_value=voices), \
             patch("cartoon.voiceover.write_lines", side_effect=voiceover.PlanFailed("нет json")):
            return self.client.post(f"/api/cartoon/projects/{project.pk}/voice-plan/",
                                    data={}, content_type="application/json",
                                    HTTP_AUTHORIZATION=f"Bearer {token}", **headers)

    def test_plan_failure_reaches_the_site_as_503_with_our_text(self):
        response = self._call(**EDGE)
        self.assertEqual(response.status_code, 503, response.content[:300])
        self.assertEqual(response["X-Origin-Status"], "502")
        body = response.json()
        self.assertTrue(body.get("detail") or body.get("error"))

    def test_without_cloudflare_the_view_code_is_kept(self):
        response = self._call()
        self.assertEqual(response.status_code, 502)
