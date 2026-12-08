# -*- coding: utf-8 -*-
"""Видеомодели, снятые у OpenRouter, на сайте и в боте не предлагаются (08.12.2026).

Kling 3.0 / 3.0 Pro и Wan 2.7 OpenRouter снял 24.11, а в списке моделей они
провисели две недели. Теперь видеомодель, которой нет в каталоге
/videos/models, скрыта из списков, а запуск отклоняется без списания.
"""
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import TestCase, override_settings
from rest_framework.test import APIClient

from . import video_listing
from .generation import run_video_generation
from .models import AiChatSession, GenerationJob, GenerationLog, GPTModels

TEST_CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                           "LOCATION": "video-listing-tests"}}
CFG = {"api_key": "k", "base_url": "http://provider/api/v1"}
SEEDANCE = "bytedance/seedance-2.0"
KLING = "kwaivgi/kling-v3.0-std"
# Настоящий каталог длиннее; пяти хватает, чтобы ему поверить (MIN_CATALOG).
CATALOG = [{"id": SEEDANCE, "supported_durations": [5], "supported_resolutions": ["720p"]},
           {"id": "google/veo-3.1"}, {"id": "google/veo-3.1-lite"},
           {"id": "x-ai/grok-imagine-video"}, {"id": "minimax/hailuo-2.3"}]


def _model(orid, name, category="video", **extra):
    return GPTModels.objects.create(name=name, openrouter_id=orid, category=category,
                                    markup_coefficient=10, max_tokens=4096,
                                    is_active=extra.pop("is_active", True), **extra)


@override_settings(CACHES=TEST_CACHES)
class ListedIdsTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_unknown_catalog_hides_nothing(self):
        self.assertIsNone(video_listing.listed_video_ids())
        kling = _model(KLING, "Kling 3.0")
        self.assertFalse(video_listing.gone(kling, None))

    def test_fresh_copy_then_last_good(self):
        cache.set(video_listing.LAST_GOOD_KEY, CATALOG, 60)
        self.assertIn(SEEDANCE, video_listing.listed_video_ids())
        cache.set(video_listing.FRESH_KEY, CATALOG + [{"id": KLING}], 60)
        self.assertIn(KLING, video_listing.listed_video_ids())

    def test_short_or_broken_answer_is_not_trusted(self):
        cache.set(video_listing.FRESH_KEY, CATALOG[:2], 60)
        self.assertIsNone(video_listing.listed_video_ids())
        cache.set(video_listing.FRESH_KEY, {"data": CATALOG}, 60)
        self.assertIsNone(video_listing.listed_video_ids())

    def test_cache_only_does_not_touch_the_network(self):
        with patch("ai.handlers._load_video_catalog", side_effect=AssertionError("сеть")):
            self.assertIsNone(video_listing.listed_video_ids())

    def test_fetch_uses_the_shared_loader(self):
        with patch("ai.handlers._load_video_catalog", return_value=CATALOG) as load:
            ids = video_listing.listed_video_ids(fetch=True)
        load.assert_called_once()
        self.assertEqual(len(ids), len(CATALOG))

    def test_only_video_models_can_be_gone(self):
        ids = video_listing._ids(CATALOG)
        self.assertTrue(video_listing.gone(_model(KLING, "Kling 3.0"), ids))
        self.assertFalse(video_listing.gone(_model(SEEDANCE, "Seedance 2.0"), ids))
        # Этап «Видео» мультстудии — тоже видео, даже без категории.
        self.assertTrue(video_listing.gone(
            _model("alibaba/wan-2.7", "Wan 2.7", category="chat", cartoon_stage="video"), ids))
        # Картинки и текст по видеокаталогу не проверяются.
        self.assertFalse(video_listing.gone(
            _model("black-forest-labs/flux.2-pro", "FLUX Pro", category="image", cartoon_stage="image"), ids))
        self.assertFalse(video_listing.gone(_model("openai/gpt-4o", "GPT-4o", category="chat"), ids))


@override_settings(CACHES=TEST_CACHES)
class PublicListsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.seedance = _model(SEEDANCE, "Seedance 2.0", cartoon_stage="video", sort_order=1)
        self.kling = _model(KLING, "Kling 3.0", cartoon_stage="video", sort_order=2)
        self.gpt = _model("openai/gpt-4o", "GPT-4o", category="chat", cartoon_stage="script", sort_order=3)
        self.api = APIClient()
        # Списки моделей в сеть не ходят никогда — только кэш каталога.
        net = patch("ai.handlers._load_video_catalog", side_effect=AssertionError("список полез в сеть"))
        net.start()
        self.addCleanup(net.stop)

    def ids(self, url):
        res = self.api.get(url)
        self.assertEqual(res.status_code, 200)
        return [row["openrouter_id"] for row in res.json()]

    def test_models_list_hides_gone_video(self):
        cache.set(video_listing.FRESH_KEY, CATALOG, 60)
        self.assertEqual(self.ids("/api/ai/models/"), [SEEDANCE, "openai/gpt-4o"])

    def test_models_list_without_catalog_shows_everything(self):
        self.assertEqual(self.ids("/api/ai/models/"), [SEEDANCE, KLING, "openai/gpt-4o"])

    def test_model_comes_back_with_the_catalog(self):
        cache.set(video_listing.FRESH_KEY, CATALOG + [{"id": KLING}], 60)
        self.assertIn(KLING, self.ids("/api/ai/models/"))

    def test_cartoon_models_list(self):
        cache.set(video_listing.FRESH_KEY, CATALOG, 60)
        res = self.api.get("/api/ai/cartoon/models/")
        self.assertEqual(res.status_code, 200)
        body = res.json()
        self.assertEqual([m["openrouter_id"] for m in body["video"]], [SEEDANCE])
        self.assertEqual([m["openrouter_id"] for m in body["script"]], ["openai/gpt-4o"])


@override_settings(CACHES=TEST_CACHES)
class VideoParamsTests(TestCase):
    def setUp(self):
        cache.clear()
        self.kling = _model(KLING, "Kling 3.0")
        self.seedance = _model(SEEDANCE, "Seedance 2.0")

    def get(self, model_ref):
        with patch("ai.handlers._load_video_catalog", side_effect=lambda cfg=None: CATALOG), \
                patch("ai.handlers._openrouter_config", return_value=CFG):
            cache.set(video_listing.FRESH_KEY, CATALOG, 60)
            return APIClient().get("/api/ai/video-params/", {"model": model_ref})

    def test_gone_model_is_not_found(self):
        res = self.get(KLING)
        self.assertEqual(res.status_code, 404)
        self.assertEqual(res.json()["error_code"], "model_unavailable")

    def test_listed_model_answers(self):
        res = self.get(SEEDANCE)
        self.assertEqual(res.status_code, 200, res.content)
        self.assertEqual(res.json()["durations"], [5])


@override_settings(CACHES=TEST_CACHES)
class LaunchRefusalTests(TestCase):
    def setUp(self):
        cache.clear()
        self.user = get_user_model().objects.create_user(email="vid@example.com", password="x")
        self.user.token_balance = 500
        self.user.is_paid = True
        self.user.save(update_fields=["token_balance", "is_paid"])
        self.kling = _model(KLING, "Kling 3.0")
        self.session = AiChatSession.objects.create(user=self.user, title="Видео")
        cache.set(video_listing.FRESH_KEY, CATALOG, 60)

    def _balance(self):
        self.user.refresh_from_db(fields=["token_balance"])
        return self.user.token_balance

    def test_chat_launch_is_refused_without_charge(self):
        with patch("ai.handlers._openrouter_config", return_value=CFG), \
                patch("ai.handlers._video_model_params", return_value={"duration": 5, "resolution": "720p"}), \
                patch("ai.handlers._load_video_catalog", side_effect=lambda cfg=None: CATALOG), \
                patch("ai.handlers._release_daily_request") as release, \
                patch("requests.post", side_effect=AssertionError("ушло к провайдеру")):
            frames = list(run_video_generation(
                user=self.user, model_obj=self.kling, selected_model_name=KLING,
                message="кот на пляже", attachments=[], origin_base="https://esai.kg",
                session=self.session))
        self.assertEqual(frames, [{"error": video_listing.MODEL_GONE_ERROR,
                                   "error_code": "model_unavailable", "done": True}])
        release.assert_called_once()
        self.assertFalse(GenerationLog.objects.exists())
        self.assertEqual(self._balance(), 500)

    def test_queue_refuses_with_409(self):
        api = APIClient()
        api.force_authenticate(self.user)
        with patch("ai.handlers._openrouter_config", return_value=CFG), \
                patch("ai.tasks.run_generation_job.apply_async") as enqueue:
            res = api.post("/api/ai/jobs/", {"message": "кот", "model": KLING}, format="json")
        self.assertEqual(res.status_code, 409, res.data)
        self.assertEqual(res.data["error_code"], "model_unavailable")
        enqueue.assert_not_called()
        self.assertFalse(GenerationJob.objects.exists())


@override_settings(CACHES=TEST_CACHES)
class RefreshTaskTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_reports_active_gone_models(self):
        from .tasks import refresh_video_catalog

        _model(SEEDANCE, "Seedance 2.0")
        _model(KLING, "Kling 3.0")
        _model("alibaba/wan-2.7", "Wan 2.7", is_active=False)
        with patch("ai.handlers._load_video_catalog", return_value=CATALOG):
            out = refresh_video_catalog()
        self.assertEqual(out, {"status": "ok", "catalog": len(CATALOG), "missing": [KLING]})

    def test_no_catalog(self):
        from .tasks import refresh_video_catalog

        with patch("ai.handlers._load_video_catalog", return_value=[]):
            self.assertEqual(refresh_video_catalog(), {"status": "no_catalog"})
