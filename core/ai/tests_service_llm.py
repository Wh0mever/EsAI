# -*- coding: utf-8 -*-
"""Служебные модели: снятая у OpenRouter модель не роняет функцию (08.12.2026).

01.12 OpenRouter снял google/gemini-2.5-flash — неделю не работали озвучка всего
мультфильма, «своя сцена», описание героя, память и сводка чата. Здесь — что
цепочка моделей переходит на запасную ТОЛЬКО на ответ «модели нет», а прочие
сбои (лимиты, 5xx) возвращает сразу, без лишнего ожидания человека.
"""
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from django.test import SimpleTestCase, override_settings

from ai import service_llm
from ai.service_llm import create_completion, model_chain, model_gone, post_chat

CFG = {"base_url": "https://or.example/api/v1/", "api_key": "k"}
GONE_404 = '{"error":{"message":"google/gemini-2.5-flash is no longer available","code":404}}'
NO_ENDPOINTS = '{"error":{"message":"No endpoints found for google/gemini-2.5-flash.","code":404}}'
INVALID_ID = '{"error":{"message":"x/y is not a valid model ID","code":400}}'


def _resp(status: int, text: str = "{}"):
    return SimpleNamespace(status_code=status, text=text)


class ModelChainTests(SimpleTestCase):
    @override_settings(STUDIO_SCENE_MODEL="", LLM_FALLBACK_MODELS=None)
    def test_empty_setting_uses_default_and_builtin_fallbacks(self):
        self.assertEqual(model_chain("STUDIO_SCENE_MODEL"),
                         [service_llm.DEFAULT_SERVICE_MODEL, *service_llm.DEFAULT_FALLBACKS])

    @override_settings(STUDIO_SCENE_MODEL="a/one", LLM_FALLBACK_MODELS=["b/two", "a/one", " ", "c/three"])
    def test_setting_first_then_fallbacks_without_repeats_or_blanks(self):
        self.assertEqual(model_chain("STUDIO_SCENE_MODEL"), ["a/one", "b/two", "c/three"])

    @override_settings(LLM_FALLBACK_MODELS=["b/two"])
    def test_unknown_setting_name_still_has_a_model(self):
        self.assertEqual(model_chain("NO_SUCH_SETTING"), [service_llm.DEFAULT_SERVICE_MODEL, "b/two"])


class ModelGoneTests(SimpleTestCase):
    def test_retired_and_unknown_models_are_gone(self):
        self.assertTrue(model_gone(404, GONE_404))
        self.assertTrue(model_gone(404, NO_ENDPOINTS))
        self.assertTrue(model_gone(400, INVALID_ID))
        self.assertTrue(model_gone("410", "model does not exist"))

    def test_other_failures_are_not_gone(self):
        self.assertFalse(model_gone(500, GONE_404))           # 5xx — сбой провайдера, не снятие
        self.assertFalse(model_gone(429, "rate limited"))
        self.assertFalse(model_gone(400, '{"error":{"message":"max_tokens too large"}}'))
        self.assertFalse(model_gone(200, GONE_404))
        self.assertFalse(model_gone(None, GONE_404))
        self.assertFalse(model_gone("abc", GONE_404))


@override_settings(STUDIO_SCENE_MODEL="old/model", LLM_FALLBACK_MODELS=["new/one", "new/two"])
class PostChatTests(SimpleTestCase):
    def test_gone_model_falls_through_to_next(self):
        ok = _resp(200, '{"choices":[]}')
        with patch("ai.service_llm.requests.post", side_effect=[_resp(404, GONE_404), ok]) as post, \
             self.assertLogs("ai.service_llm", level="WARNING") as logs:
            result = post_chat({"messages": []}, setting="STUDIO_SCENE_MODEL", timeout=5, cfg=CFG)
        self.assertIs(result, ok)
        self.assertEqual([c.kwargs["json"]["model"] for c in post.call_args_list], ["old/model", "new/one"])
        self.assertEqual(post.call_args_list[0].args[0], "https://or.example/api/v1/chat/completions")
        self.assertTrue(any("ERROR" in line and "old/model" in line for line in logs.output))
        self.assertTrue(any("WARNING" in line and "new/one" in line for line in logs.output))

    def test_other_failure_is_returned_at_once(self):
        busy = _resp(429, "rate limited")
        with patch("ai.service_llm.requests.post", return_value=busy) as post:
            result = post_chat({"messages": []}, setting="STUDIO_SCENE_MODEL", timeout=5, cfg=CFG)
        self.assertIs(result, busy)
        self.assertEqual(post.call_count, 1)

    def test_all_gone_returns_last_response(self):
        last = _resp(404, NO_ENDPOINTS)
        with patch("ai.service_llm.requests.post",
                   side_effect=[_resp(404, GONE_404), _resp(404, GONE_404), last]) as post, \
             self.assertLogs("ai.service_llm", level="ERROR"):
            result = post_chat({"messages": []}, setting="STUDIO_SCENE_MODEL", timeout=5, cfg=CFG)
        self.assertIs(result, last)
        self.assertEqual(post.call_count, 3)

    def test_body_is_not_mutated_and_headers_pass_through(self):
        body = {"messages": [{"role": "user", "content": "x"}], "model": "ignored"}
        with patch("ai.service_llm.requests.post", return_value=_resp(200)) as post:
            post_chat(body, setting="STUDIO_SCENE_MODEL", timeout=(3, 9), cfg=CFG, headers={"X": "1"})
        self.assertEqual(body["model"], "ignored")
        self.assertEqual(post.call_args.kwargs["json"]["model"], "old/model")
        self.assertEqual(post.call_args.kwargs["headers"], {"X": "1"})
        self.assertEqual(post.call_args.kwargs["timeout"], (3, 9))

    def test_network_errors_propagate(self):
        import requests

        with patch("ai.service_llm.requests.post", side_effect=requests.ConnectionError("down")):
            with self.assertRaises(requests.ConnectionError):
                post_chat({}, setting="STUDIO_SCENE_MODEL", timeout=5, cfg=CFG)


class _ApiError(Exception):
    def __init__(self, status_code, message):
        super().__init__(message)
        self.status_code = status_code
        self.message = message
        self.body = None


@override_settings(MEMORY_EXTRACT_MODEL="old/model", LLM_FALLBACK_MODELS=["new/one"])
class CreateCompletionTests(SimpleTestCase):
    def _client(self, *effects):
        client = MagicMock()
        client.chat.completions.create.side_effect = list(effects)
        return client

    def test_gone_model_falls_through_to_next(self):
        done = object()
        client = self._client(_ApiError(404, "No endpoints found for old/model."), done)
        with self.assertLogs("ai.service_llm", level="WARNING"):
            result = create_completion(client, setting="MEMORY_EXTRACT_MODEL", messages=[], max_tokens=5)
        self.assertIs(result, done)
        models = [c.kwargs["model"] for c in client.chat.completions.create.call_args_list]
        self.assertEqual(models, ["old/model", "new/one"])
        self.assertEqual(client.chat.completions.create.call_args.kwargs["max_tokens"], 5)

    def test_other_errors_raise_without_retry(self):
        client = self._client(_ApiError(429, "slow down"))
        with self.assertRaises(_ApiError):
            create_completion(client, setting="MEMORY_EXTRACT_MODEL", messages=[])
        self.assertEqual(client.chat.completions.create.call_count, 1)

    def test_errors_without_status_raise_at_once(self):
        client = self._client(ValueError("broken json"))
        with self.assertRaises(ValueError):
            create_completion(client, setting="MEMORY_EXTRACT_MODEL", messages=[])
        self.assertEqual(client.chat.completions.create.call_count, 1)

    def test_all_gone_raises_last_error(self):
        client = self._client(_ApiError(404, "old/model is no longer available"),
                              _ApiError(404, "new/one is no longer available"))
        with self.assertLogs("ai.service_llm", level="ERROR"), self.assertRaises(_ApiError) as ctx:
            create_completion(client, setting="MEMORY_EXTRACT_MODEL", messages=[])
        self.assertIn("new/one", str(ctx.exception))
