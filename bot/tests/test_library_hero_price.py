# -*- coding: utf-8 -*-
"""С героем библиотеки кадр дешевле: бот показывает ту цену сцены, которую спишет сервер."""
import bot.routers.studio as studio
from tests.test_r2_studio import FakeApi, FakeMessage, FakeStore, preset

DATA = {"categories": [], "popular": [], "presets": [
    dict(preset(1), credits=37, tryon_credits=5, tryon_credits_library=2),
    dict(preset(2), credits=None, tryon_credits=5, tryon_credits_library=2), dict(preset(3), credits=37)]}


async def _credits(monkeypatch, hero):
    monkeypatch.setattr(studio, "store", FakeStore({"st_project": 7}))
    monkeypatch.setattr(studio, "api", FakeApi(presets=DATA))
    await studio._note_project(1, {"aspect_ratio": "16:9", "character": hero})
    first = await studio._presets("tok", "ru", 1)
    again = await studio._presets("tok", "ru", 1)  # из кэша — та же цена, скидка не дважды
    assert first == again
    return [p["credits"] for p in first["presets"]]


async def test_library_hero_is_cheaper(monkeypatch):
    assert await _credits(monkeypatch, {"id": 3, "is_mine": False}) == [34, None, 37]


async def test_own_or_unknown_hero_costs_as_before(monkeypatch):
    for hero in ({"id": 9, "is_mine": True}, None, {"id": 9}):
        assert await _credits(monkeypatch, hero) == [37, None, 37]


def test_scene_from():
    models = {"defaults": {"source": "settings", "video_model": "m", "resolution": "480p", "duration": 5},
              "models": [{"id": "m", "price": {"table": {"480p": {"5": 37}}}}]}
    assert studio._default_scene_price(models) == 37  # сервер старый
    assert studio._default_scene_price({**models, "frame_credits": 5, "library_frame_credits": 2}) == 34
    assert studio._default_scene_price({**models, "frame_credits": None, "library_frame_credits": 2}) == 37
