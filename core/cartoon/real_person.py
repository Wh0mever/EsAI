# -*- coding: utf-8 -*-
"""Герой с фотографии, которого модель видео приняла за живого человека.

За месяц до 22.12.2026 — 50 из 230 съёмок мультстудии: человек ставит героем своё фото,
кадр выходит почти фотографией, и Seedance отвечает «may contain real person». Кнопка
«Повторить» отправляла ТОТ ЖЕ кадр, поэтому отказ повторялся — до семи раз на одну сцену.

Теперь после такого отказа сцене предлагается другой повтор: нарисовать кадр заново, явно
мультяшным. И все следующие кадры этого героя рисуются так же — вторая сцена с ним уже не
упирается в тот же отказ. Цена — обычная: новый кадр и съёмка, она на кнопке.
"""
from __future__ import annotations

import re

_REFUSED = r"real person|real people|PrivacyInformation"
_REALISTIC_RE = re.compile(
    r"\s*(?:semi-realistic adult proportions|detailed texture|photo-?realistic|(?:semi-)?realistic)\s*,?", re.IGNORECASE)

# Вместо «оставь лицо как на картинке» — «оставь узнаваемым, но нарисуй».
CARTOON_RULE = (
    "The reference image only shows who the character is: keep the hairstyle, hair colour, skin tone, "
    "clothes and colours recognisable, but redraw them as a clearly stylized 3D cartoon character with big "
    "expressive eyes, simplified rounded features and smooth clay-like skin. It must be obvious at first glance "
    "that this is an animated character: never photorealistic, never a photograph of a real person. "
    "Never replace the character with anyone else.")
STYLIZED_RULE = (
    "Stylized 3D animated film character with clearly cartoon proportions and smooth simplified skin: "
    "never photorealistic, never a photograph of a real person.")
CARTOON_STYLE = "3D cartoon animation style, Pixar-like rendering, vibrant colors, soft lighting"


def _shots(user_id):
    """Съёмки мультстудии одного человека: по нему в журнале есть индекс, по сцене — нет."""
    from ai.models import GenerationLog

    return GenerationLog.objects.filter(user_id=user_id, source=GenerationLog.SOURCE_STUDIO,
                                        kind=GenerationLog.KIND_VIDEO)


def refused_model(scene) -> str:
    """Какая модель отвергла НЫНЕШНИЙ кадр сцены как живого человека ("" — такого не было).

    Сверяем кадр, а не только сцену: после отказа человек мог сменить героя или сам
    перерисовать кадр, и предлагать ему платить за ещё один было бы неправдой.
    """
    last = (_shots(scene.project.user_id).filter(scene_id=scene.pk).order_by("-id")
            .values_list("status", "error", "model", "params").first())
    if not last or last[0] != "failed" or not re.search(_REFUSED, last[1] or "", re.IGNORECASE):
        return ""
    if not scene.keyframe or (last[3] or {}).get("keyframe") != str(scene.keyframe):
        return ""
    return last[2] or ""


def hero_was_refused(character) -> bool:
    """Этого героя модель видео уже принимала за живого человека."""
    pk, owner = getattr(character, "pk", None), getattr(character, "user_id", None)
    if not pk or not owner:  # герой из библиотеки — нарисованный, его не путают
        return False
    return _shots(owner).filter(status="failed", params__character=pk, error__iregex=_REFUSED).exists()


def cartoon_style(style: str) -> str:
    """Стиль сцены без «полуреализма» и с явной мультяшностью."""
    kept = _REALISTIC_RE.sub("", style or "").strip(" ,")
    return f"{CARTOON_STYLE}, {kept}" if kept else CARTOON_STYLE
