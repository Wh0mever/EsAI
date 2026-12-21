"""Аудит 22.12.2026: одна картинка чата за раз на человека.

Картинка списывается после генерации, резерва не держит — параллельные вкладки
раньше проходили проверку баланса все разом, а списать удавалось за одну.
"""
import json
from types import SimpleNamespace
from unittest import mock

from django.core.cache import cache
from django.test import SimpleTestCase, override_settings

from ai import handlers

CACHES = {"default": {"BACKEND": "django.core.cache.backends.locmem.LocMemCache",
                      "LOCATION": "ai-image-lock-tests"}}


def _events(chunks):
    out = []
    for c in chunks:
        text = c.decode() if isinstance(c, bytes) else str(c)
        for line in text.splitlines():
            if line.startswith("data:"):
                out.append(json.loads(line[5:].strip()))
    return out


@override_settings(CACHES=CACHES)
class ImageLockTests(SimpleTestCase):
    def setUp(self):
        cache.clear()
        self.user = SimpleNamespace(pk=7)

    def _inner(self, started):
        def gen():
            started.append(1)
            yield handlers._sse({"content": "картинка"})
        return gen()

    @mock.patch("ai.handlers._release_daily_request")
    def test_second_image_while_first_runs_is_refused(self, release):
        started = []
        first = handlers._with_image_lock(self._inner(started), self.user)
        next(first)  # первая картинка пошла и держит замок
        second = list(handlers._with_image_lock(self._inner(started), self.user))
        ev = _events(second)
        self.assertEqual(ev[-1]["error_code"], "image_in_progress")
        self.assertEqual(started, [1])  # вторая генерация не запускалась
        release.assert_called_once()  # слот дневного лимита вернули
        list(first)
        # Первая закончилась — замок снят, следующая проходит.
        ok = list(handlers._with_image_lock(self._inner(started), self.user))
        self.assertEqual(_events(ok)[-1]["content"], "картинка")

    @mock.patch("ai.handlers._release_daily_request")
    def test_lock_released_when_tab_closed_mid_generation(self, release):
        started = []
        first = handlers._with_image_lock(self._inner(started), self.user)
        next(first)
        first.close()  # человек закрыл вкладку
        self.assertIsNone(cache.get(handlers._image_lock_key(self.user)))
