"""Лимит на чтение статей и настроек сайта (content_read).

Страницы блога рисует сервер Next, и все его запросы приходят в API с одного адреса
(адрес самого сервера). Под общим анонимным лимитом 30 в минуту обход блога поисковиком
упирался в 429, и статья пропадала со страницы (django.log, 7–8 декабря 2026: ~500
отказов на /api/content/articles/ с агентом node).
"""
from unittest.mock import patch

from django.core.cache import cache
from django.test import TestCase
from rest_framework.settings import api_settings
from rest_framework.test import APIClient
from rest_framework.throttling import AnonRateThrottle

from content import views
from content.models import BlogPost

SERVER_IP = "203.0.113.7"  # адрес из документационного диапазона: настоящий адрес сервера в открытый репо не кладём


class ContentReadThrottleTests(TestCase):
    def setUp(self):
        cache.clear()
        self.post = BlogPost.objects.create(
            slug="flux-3-image-klein", title_ru="FLUX 3 Image Klein", content_ru="# FLUX\n\nТекст.",
            is_published=True)
        self.client = APIClient(REMOTE_ADDR=SERVER_IP)

    def tearDown(self):
        cache.clear()

    def test_only_what_the_site_reads_uses_own_counter(self):
        for view in (views.ArticleListAPIView, views.ArticleDetailAPIView, views.SiteSettingsAPIView):
            with self.subTest(view=view.__name__):
                self.assertEqual(view.throttle_classes, [views.ContentReadThrottle])
        # Старые /blog/ (все статьи целиком) и /page-seo/ сайт не вызывает — общий лимит.
        for view in (views.BlogPostListAPIView, views.PageSeoAPIView):
            with self.subTest(view=view.__name__):
                self.assertNotIn(views.ContentReadThrottle, view.throttle_classes)

    def test_rate_comes_from_settings_with_safe_fallback(self):
        self.assertEqual(views.ContentReadThrottle().get_rate(),
                         api_settings.DEFAULT_THROTTLE_RATES["content_read"])
        self.assertEqual(api_settings.DEFAULT_THROTTLE_RATES["content_read"], "600/min")
        with patch.object(views.ContentReadThrottle, "THROTTLE_RATES", {}):
            self.assertEqual(views.ContentReadThrottle().get_rate(), views.READ_RATE)

    def test_server_can_read_more_than_the_anonymous_limit(self):
        anon, _ = AnonRateThrottle().parse_rate(api_settings.DEFAULT_THROTTLE_RATES["anon"])
        urls = ["/api/content/articles/", f"/api/content/articles/{self.post.slug}/",
                "/api/content/site-settings/"]
        codes = [self.client.get(urls[i % len(urls)]).status_code for i in range(anon + 10)]
        self.assertEqual(set(codes), {200}, codes)

    def test_counter_still_stops_a_flood(self):
        with patch.object(views.ContentReadThrottle, "get_rate", lambda self: "3/min"):
            codes = [self.client.get(f"/api/content/articles/{self.post.slug}/").status_code
                     for _ in range(4)]
        self.assertEqual(codes, [200, 200, 200, 429])

    def test_counter_is_separate_from_the_anonymous_one(self):
        """Чтение статей не съедает общий анонимный лимит адреса (вход, промокоды и т. п.)."""
        with patch.object(views.ContentReadThrottle, "get_rate", lambda self: "3/min"):
            for _ in range(3):
                self.client.get("/api/content/articles/")
        anon = AnonRateThrottle()
        own = views.ContentReadThrottle()
        self.assertEqual(cache.get(anon.cache_format % {"scope": anon.scope, "ident": SERVER_IP}, []), [])
        self.assertEqual(len(cache.get(own.cache_format % {"scope": own.scope, "ident": SERVER_IP}, [])), 3)

    def test_missing_article_is_still_404(self):
        self.assertEqual(self.client.get("/api/content/articles/net-takoy/").status_code, 404)
        self.post.is_published = False
        self.post.save(update_fields=["is_published"])
        self.assertEqual(self.client.get(f"/api/content/articles/{self.post.slug}/").status_code, 404)
