"""Неудачные попытки мультстудии — в журнал генераций (ai.GenerationLog).

Видео сцены и озвучка попадали в журнал и раньше. А кадр сцены, примерка,
нарисованный по описанию герой и отклонённое описание своей сцены падали ещё
до журнала: человек видел ошибку, а в «Истории действий» (Fara, 10.12.2026)
от попытки не оставалось следа — только отсутствие списания. Теперь каждая
такая неудача — строка «не получилось, кредиты не списаны» с причиной.

Пишем сырой текст ошибки: из него и причина для человека выводится точнее
(plans.history_errors), и сотрудник в админке видит, что ответил провайдер.
Запись — только след: упасть она не может и ничего вокруг не меняет.
"""
from __future__ import annotations

import logging

logger = logging.getLogger(__name__)

WHAT_FRAME = "frame"          # кадр сцены перед съёмкой (своей сцены или из ленты)
WHAT_TRYON = "tryon"          # примерка героя в сцене библиотеки
WHAT_CHARACTER = "character"  # герой, нарисованный по описанию
WHAT_SCENE = "scene"          # сцена не дошла до кадра: описание, цена, герой


def failed_attempt(user, *, what: str, error, kind: str = "keyframe", model: str = "", prompt: str = "",
                   scene=None, planned: int = 0, params: dict | None = None) -> None:
    """Неудачная попытка без списания — строкой в журнал. Гостя не пишем: истории у него нет."""
    if not getattr(user, "pk", None):
        return
    try:
        from django.db import transaction
        from django.utils import timezone

        from ai.genlog import _plain
        from ai.models import GenerationLog

        data = {"what": what}
        if scene is not None:
            data["project"] = scene.project_id
        data.update(params or {})
        text = str(error or "")[:2000]
        # Одной вставкой и сразу «не получилось» (ревью 11.12): строку «отправляется»,
        # не дождавшуюся второй записи, обход довоза счёл бы «запрос ушёл, ответа нет».
        # Savepoint — как в genlog.start: упавшая вставка не портит транзакцию запроса.
        with transaction.atomic():
            GenerationLog.objects.create(
                user=user, kind=kind, source="studio", provider="openrouter",
                model=str(model or "")[:120], prompt=str(prompt or "")[:20000], params=_plain(data),
                credits_planned=max(0, int(planned or 0)), scene_id=getattr(scene, "pk", None),
                status=GenerationLog.STATUS_FAILED, error=text,
                stages=[{"at": timezone.now().isoformat(timespec="seconds"), "stage": "failed",
                         "note": text[:200]}])
    except Exception:  # noqa: BLE001
        logger.exception("мультстудия: неудачная попытка не записалась в журнал")


def model_of(preset, field: str = "image_model") -> str:
    """openrouter_id модели пресета или «» — без лишнего запроса, если модель не подгружена."""
    try:
        model = getattr(preset, field, None) if preset is not None else None
        return str(getattr(model, "openrouter_id", "") or "")
    except Exception:  # noqa: BLE001
        return ""
