# -*- coding: utf-8 -*-
"""«Создать следующую серию» (ТЗ Fara 06.12.2026).

Новый отдельный мультфильм с тем же героем: та же запись героя — значит, та же
внешность и одежда, что в прошлой серии. Формат, настройки дока и голоса героев
переезжают тоже — серии должны выглядеть и звучать одинаково. Прежний мультфильм
не меняется; сцены продолжения человек выбирает сам.
"""
from __future__ import annotations

import re

DEFAULT_TITLE = "Мой мультфильм"
MAX_TITLE = 140

# «… · серия 2», «… — episode 3», «… ep. 4» и киргизское «… 2-серия» в конце названия.
_TAIL_WORD = re.compile(r"[\s·,\-–—:]*(?:серия|episode|ep\.?)\s*(\d{1,4})\s*$", re.IGNORECASE)
_TAIL_KG = re.compile(r"[\s·,\-–—:]*(\d{1,4})\s*-\s*серия\s*$", re.IGNORECASE)


def _clean(title) -> str:
    return " ".join(str(title or "").split())


def split_episode(title) -> tuple[str, int]:
    """Название без хвоста «серия N» и номер серии (без хвоста — первая)."""
    text = _clean(title)
    for rx in (_TAIL_WORD, _TAIL_KG):
        match = rx.search(text)
        if match:
            return text[:match.start()].strip(" ·,-–—:"), int(match.group(1))
    return text, 1


def episode_suffix(number: int, lang: str) -> str:
    if lang == "en":
        return f"episode {number}"
    if lang == "kg":
        return f"{number}-серия"
    return f"серия {number}"


def sequel_title(title, lang: str = "ru") -> tuple[str, int]:
    """Название следующей серии и её номер: «Кот · серия 2» → «Кот · серия 3».

    Длинное название укорачивается с конца основы — номер серии виден всегда.
    """
    base, number = split_episode(title)
    number = min(number + 1, 9999)
    tail = f" · {episode_suffix(number, lang)}"
    base = (base or DEFAULT_TITLE)[: MAX_TITLE - len(tail)].rstrip(" ·,-–—:")
    return f"{base}{tail}", number


def sequel_hero(source, pick):
    """Герой прошлой серии: герой мультфильма, иначе — герои сцен с конца ленты.

    pick(character_id) — проверка доступа (свой или библиотечный, не скрытый):
    своего героя могли удалить, библиотечного — снять с витрины.
    """
    ids: list[int] = []
    if source.character_id:
        ids.append(source.character_id)
    for cid in (source.scenes.exclude(character__isnull=True)
                .order_by("-order", "-pk").values_list("character_id", flat=True)[:20]):
        if cid not in ids:
            ids.append(cid)
    for cid in ids:
        hero = pick(cid)
        if hero is not None:
            return hero
    return None
