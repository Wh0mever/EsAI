# -*- coding: utf-8 -*-
"""Каталог сцен по ТЗ «300 сцен» (Fara, 08.12.2026): рубрики на витрине, массовые правки,
импорт и экспорт, похожие названия.

Рубрики (CartoonTag) — форматы и темы с подтемами, два независимых направления, и
сценарный приём. Витрина (views.PresetsView) отдаёт у сцены коды её рубрик и дерево
рубрик, в которых есть что показать; фильтрует сама страница, без запросов к серверу.

Панель (adminapi.studio_scenes) правит сцены поштучно через cartoon.panel; здесь —
то, что работает с многими сценами сразу. Каждая сцена проходит те же проверки и
пишется в журнал действий так же, как при правке в форме.
"""
from __future__ import annotations

import csv
import difflib
import io
import json
import re

from django.db import transaction

from . import panel
from .models import CartoonPreset, CartoonTag

# ---------------------------------------------------------------- витрина


def visible_tags():
    """Рубрики, видимые на сайте: включённые, и у подтемы включена её категория."""
    rows = list(CartoonTag.objects.filter(is_active=True).exclude(kind=CartoonTag.KIND_TECHNIQUE)
                .select_related("parent").order_by("kind", "sort_order", "id"))
    return {t.pk: t for t in rows if t.parent_id is None or t.parent.is_active}


def preset_tag_slugs(p: CartoonPreset, tags: dict) -> list[str]:
    """Коды рубрик сцены для витрины. Подтема всегда тянет и свою категорию."""
    out = set()
    for t in p.tags.all():
        row = tags.get(t.pk)
        if row is None:
            continue
        out.add(row.slug)
        if row.parent_id:
            out.add(row.parent.slug)
    return sorted(out)


def taxonomy_json(tags: dict, used: set, lang: str) -> dict:
    """Дерево рубрик для витрины: только то, где есть хоть одна показанная сцена.

    {"formats": [{slug, title, emoji, subs: [{slug, title}]}], "themes": [...]}.
    Пустую рубрику не показываем: человек ткнёт и увидит ничего.
    """
    from .views import _tr

    out = {"formats": [], "themes": []}
    cats = [t for t in tags.values() if t.parent_id is None and t.slug in used]
    for cat in cats:
        subs = [{"slug": s.slug, "title": _tr(s, "title", lang)}
                for s in tags.values() if s.parent_id == cat.pk and s.slug in used]
        node = {"slug": cat.slug, "title": _tr(cat, "title", lang), "emoji": cat.emoji, "subs": subs}
        out["formats" if cat.kind == CartoonTag.KIND_FORMAT else "themes"].append(node)
    return out


def popular_slugs(visible_slugs: set, limit: int = 30, minimum: int = 6) -> list[str]:
    """«Популярное»: по успешным запускам (usage_count), а не по показам карточки.

    Пока успешных запусков мало, подборки нет: пустая вкладка хуже её отсутствия.
    """
    rows = (CartoonPreset.objects.filter(usage_count__gt=0, slug__in=visible_slugs)
            .order_by("-usage_count", "sort_order", "id").values_list("slug", flat=True)[:limit])
    slugs = list(rows)
    return slugs if len(slugs) >= minimum else []


# ---------------------------------------------------------------- похожие названия

def _norm(text: str) -> str:
    text = str(text or "").lower().replace("ё", "е")
    return " ".join(re.sub(r"[^\w]+", " ", text).split())


def similar_titles(title: str, *, exclude: int | None = None, limit: int = 5) -> list[dict]:
    """Сцены с тем же или похожим названием — предупреждение, сцены не объединяются (ТЗ, п. 7)."""
    target = _norm(title)
    if len(target) < 3:
        return []
    found = []
    for pk, other, slug, archived in panel._presets().values_list("pk", "title", "slug", "archived_at"):
        if pk == exclude:
            continue
        norm = _norm(other)
        if not norm:
            continue
        ratio = 1.0 if norm == target else difflib.SequenceMatcher(None, target, norm).ratio()
        contains = min(len(norm), len(target)) >= 6 and (norm in target or target in norm)
        if ratio >= 0.82 or contains:
            found.append((ratio, {"id": pk, "title": other, "slug": slug, "archived": archived is not None,
                                  "same": norm == target}))
    found.sort(key=lambda r: -r[0])
    return [row for _ratio, row in found[:limit]]


def check_scene(params) -> dict:
    """Проверка формы до сохранения: свободен ли код и нет ли похожих названий."""
    title = str(params.get("title") or "")[:panel.TITLE_MAX]
    slug = str(params.get("slug") or "").strip()
    exclude = params.get("exclude")
    exclude = int(exclude) if str(exclude or "").isascii() and str(exclude or "").isdigit() else None
    out = {"similar": similar_titles(title, exclude=exclude)}
    if slug:
        try:
            panel._check_slug(CartoonPreset, slug, panel.SLUG_MAX)
            out["slug"] = {"ok": True, "error": ""}
        except panel.PanelError as exc:
            out["slug"] = {"ok": False, "error": str(exc.detail)}
    return out


# ---------------------------------------------------------------- массовые правки

BULK_ACTIONS = {
    "add_tags": "Добавить рубрики",
    "remove_tags": "Убрать рубрики",
    "set_technique": "Задать сценарный приём",
    "pick": "Отметить «Выбор EsAI»",
    "unpick": "Снять «Выбор EsAI»",
    "publish": "Опубликовать",
    "unpublish": "Снять с публикации",
    "archive": "В архив",
    "restore": "Вернуть из архива",
    "tested": "Отметить «Тестовая генерация проверена»",
    "untested": "Снять отметку теста",
}
BULK_MAX = 500


def _ids(raw, label: str, limit: int) -> list[int]:
    if not isinstance(raw, list) or not raw or any(isinstance(v, bool) or not isinstance(v, int) for v in raw):
        raise panel.PanelError(f"{label} — непустой список номеров")
    ids = list(dict.fromkeys(raw))
    if len(ids) > limit:
        raise panel.PanelError(f"{label}: не больше {limit} за раз")
    return ids


def _fingerprint(p: CartoonPreset) -> tuple:
    return (p.is_active, p.is_pick, p.technique_id, p.tested_at, p.archived_at, tuple(panel._tag_ids(p)))


def bulk_scenes(data, *, actor, request=None) -> dict:
    """Одно действие над многими сценами. Каждая — через panel.edit_scene: те же проверки
    (опубликовать без промпта, превью и теста нельзя) и та же строка в журнале.
    Отказ по одной сцене не мешает остальным — он возвращается в skipped."""
    action = data.get("action")
    if action not in BULK_ACTIONS:
        raise panel.PanelError("Действие: " + ", ".join(BULK_ACTIONS))
    ids = _ids(data.get("ids"), "Сцены", BULK_MAX)
    tag_ids: list[int] = []
    if action in ("add_tags", "remove_tags"):
        asked = _ids(data.get("tag_ids"), "Рубрики", panel.TAGS_MAX)
        # Проверка (рубрики есть, приёмов среди них нет) — общая; категорию подтемы
        # clean_tag_ids добавляет сам: при добавлении это и нужно.
        tag_ids = panel.clean_tag_ids(asked)
        if action == "remove_tags":
            # Снимаем ровно отмеченное. Отмечена категория — уходят и все её подтемы, иначе
            # категория вернулась бы следом за ними. Отмечена подтема — категория и соседние
            # подтемы остаются («снятая подтема категорию оставит»). Строить набор от
            # clean_tag_ids нельзя: он добавил категорию, а её подтемы — это и соседи.
            tag_ids = sorted(set(asked) | set(CartoonTag.objects.filter(parent_id__in=asked)
                                              .values_list("pk", flat=True)))
    technique = None
    if action == "set_technique":
        technique = data.get("technique_id")
        if technique is not None and (isinstance(technique, bool) or not isinstance(technique, int)
                                      or not CartoonTag.objects.filter(pk=technique,
                                                                      kind=CartoonTag.KIND_TECHNIQUE).exists()):
            raise panel.PanelError("Сценарный приём не найден")
    presets = {p.pk: p for p in panel.scenes_qs().filter(pk__in=ids)}
    updated, unchanged, skipped = [], 0, []
    for pk in ids:
        p = presets.get(pk)
        if p is None:
            skipped.append({"id": pk, "title": "", "reason": "Сцена не найдена"})
            continue
        current = panel._tag_ids(p)
        payload = {
            "add_tags": lambda: {"tag_ids": sorted(set(current) | set(tag_ids))},
            "remove_tags": lambda: {"tag_ids": sorted(set(current) - set(tag_ids))},
            "set_technique": lambda: {"technique_id": technique},
            "pick": lambda: {"is_pick": True},
            "unpick": lambda: {"is_pick": False},
            "publish": lambda: {"is_active": True},
            "unpublish": lambda: {"is_active": False},
            "archive": lambda: {"archived": True},
            "restore": lambda: {"archived": False},
            "tested": lambda: {"tested": True},
            "untested": lambda: {"tested": False},
        }[action]()
        before = _fingerprint(p)
        try:
            fresh = panel.edit_scene(p, payload, actor=actor, request=request)
        except panel.PanelError as exc:
            skipped.append({"id": pk, "title": p.title, "reason": str(exc.detail)})
            continue
        fresh = panel.get_scene(pk)
        if _fingerprint(fresh) == before:
            unchanged += 1
        else:
            updated.append(fresh)
    return {"action": action, "updated": len(updated), "unchanged": unchanged, "skipped": skipped,
            "results": [panel.scene_row(p) for p in updated]}


# ---------------------------------------------------------------- экспорт

EXPORT_COLUMNS = (
    "id", "slug", "title", "title_en", "title_kg", "subtitle", "subtitle_en", "subtitle_kg",
    "description", "cast", "formats", "themes", "technique", "formats_names", "themes_names",
    "audience", "is_pick", "stage", "is_active", "usage_count", "used_in", "duration", "aspect_ratio",
    "video_model", "credits", "sort_order", "section", "scene_prompt", "motion_prompt", "admin_note",
)


def _tag_name(t: CartoonTag) -> str:
    return f"{t.parent.title} / {t.title}" if t.parent_id else t.title


def export_rows(qs) -> list[dict]:
    tags = {t.pk: t for t in CartoonTag.objects.select_related("parent")}
    out = []
    for p in qs:
        mine = [tags[t.pk] for t in p.tags.all() if t.pk in tags]
        mine.sort(key=lambda t: (t.kind, t.parent.sort_order if t.parent_id else t.sort_order,
                                 t.parent_id or 0, t.sort_order, t.pk))
        fmt = [t for t in mine if t.kind == CartoonTag.KIND_FORMAT]
        thm = [t for t in mine if t.kind == CartoonTag.KIND_THEME]
        out.append({
            "id": p.pk, "slug": p.slug, "title": p.title, "title_en": p.title_en, "title_kg": p.title_kg,
            "subtitle": p.subtitle, "subtitle_en": p.subtitle_en, "subtitle_kg": p.subtitle_kg,
            "description": p.description, "cast": p.cast,
            "formats": [t.slug for t in fmt], "themes": [t.slug for t in thm],
            "technique": tags[p.technique_id].slug if p.technique_id in tags else "",
            "formats_names": [_tag_name(t) for t in fmt], "themes_names": [_tag_name(t) for t in thm],
            "audience": p.audience, "is_pick": p.is_pick, "stage": panel.preset_stage(p),
            "is_active": p.is_active, "usage_count": p.usage_count,
            "used_in": getattr(p, "used", None), "duration": p.duration, "aspect_ratio": p.aspect_ratio,
            "video_model": p.video_model.openrouter_id if p.video_model_id else "",
            "credits": panel._credits(p), "sort_order": p.sort_order,
            "section": p.category.slug if p.category_id else "",
            "scene_prompt": p.scene_prompt, "motion_prompt": p.motion_prompt, "admin_note": p.admin_note,
        })
    return out


# Ячейка с такого знака в Excel — формула: «=HYPERLINK(…)» в названии из «Работ» сработал бы у
# сотрудника, открывшего выгрузку. Такие ячейки пишем с апострофом, импорт его снимает.
_FORMULA_START = ("=", "+", "-", "@", "\t", "\r")


def _csv_safe(value) -> str:
    text = str(value)
    return "'" + text if text.startswith(_FORMULA_START) else text


def _csv_unsafe(value):
    if isinstance(value, str) and len(value) > 1 and value[0] == "'" and value[1:].startswith(_FORMULA_START):
        return value[1:]
    return value


def export_csv(rows: list[dict]) -> bytes:
    """CSV для Excel: BOM, точка с запятой, списки рубрик — через «; » в одной ячейке."""
    buf = io.StringIO()
    writer = csv.DictWriter(buf, fieldnames=EXPORT_COLUMNS, delimiter=";", lineterminator="\r\n")
    writer.writeheader()
    for row in rows:
        flat = {}
        for key in EXPORT_COLUMNS:
            value = row.get(key)
            if isinstance(value, list):
                value = "; ".join(value)
            elif isinstance(value, bool):
                value = "1" if value else "0"
            elif value is None:
                value = ""
            flat[key] = _csv_safe(value)
        writer.writerow(flat)
    return ("﻿" + buf.getvalue()).encode("utf-8")


def export_json(rows: list[dict]) -> bytes:
    return json.dumps(rows, ensure_ascii=False, indent=1).encode("utf-8")


# ---------------------------------------------------------------- импорт

IMPORT_MAX_BYTES = 2 * 1024 * 1024
IMPORT_MAX_ROWS = 1000
IMPORT_TEXTS = ("title", "title_en", "title_kg", "subtitle", "subtitle_en", "subtitle_kg", "description",
                "cast", "admin_note", "scene_prompt", "motion_prompt")
_TRUE = ("1", "true", "да", "yes", "+")
_FALSE = ("0", "false", "нет", "no", "-")
PREVIEW_ROWS = 300


def _read_rows(upload) -> list[dict]:
    if upload is None:
        raise panel.PanelError("Пришлите файл: CSV (как из «Экспорта») или JSON")
    if upload.size > IMPORT_MAX_BYTES:
        raise panel.PanelError("Файл больше 2 МБ")
    raw = upload.read()
    name = str(getattr(upload, "name", "") or "").lower()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        # Файл из старого Excel — cp1251: там битым выходит почти каждый русский байт. Если же
        # битых мест единицы, это испорченный UTF-8, и cp1251 превратил бы весь текст в кракозябры.
        broken = raw.decode("utf-8-sig", errors="replace").count("\ufffd")
        if broken * 4 < sum(1 for byte in raw if byte >= 0x80):
            raise panel.PanelError(f"В файле битые символы ({broken}) — сохраните его заново в UTF-8")
        try:
            text = raw.decode("cp1251")
        except UnicodeDecodeError:
            raise panel.PanelError("Не удалось прочитать файл: сохраните его в UTF-8")
    if name.endswith(".json") or text.lstrip().startswith("["):
        try:
            rows = json.loads(text)
        except ValueError:
            raise panel.PanelError("JSON не читается")
        if not isinstance(rows, list) or not all(isinstance(r, dict) for r in rows):
            raise panel.PanelError("JSON — список строк-объектов, как в «Экспорте»")
    else:
        sample = text[:4096]
        delimiter = max((";", ",", "\t"), key=sample.split("\n")[0].count)
        rows = [{key: _csv_unsafe(value) for key, value in row.items()}
                for row in csv.DictReader(io.StringIO(text), delimiter=delimiter)]
    if not rows:
        raise panel.PanelError("В файле нет строк")
    if len(rows) > IMPORT_MAX_ROWS:
        raise panel.PanelError(f"Не больше {IMPORT_MAX_ROWS} строк за раз")
    return rows


def _cell(row: dict, key: str):
    """Значение ячейки; None — ячейки нет или она пустая (пустая ячейка ничего не меняет)."""
    value = row.get(key)
    if value is None:
        return None
    if isinstance(value, list):
        return value or None
    if isinstance(value, bool):
        return value
    value = str(value).strip()
    return value or None


def _tag_lookup() -> dict:
    """Рубрика по коду, по названию категории или по «Категория / Подтема» (без учёта регистра)."""
    out = {}
    for t in CartoonTag.objects.select_related("parent"):
        out[("slug", t.slug)] = t
        key = _norm(f"{t.parent.title} / {t.title}" if t.parent_id else t.title)
        out.setdefault((t.kind, key), t)
    return out


def _parse_tags(value, kind: str, lookup: dict) -> list[int]:
    items = value if isinstance(value, list) else re.split(r"[;\n]+", str(value))
    ids = []
    for item in (str(i).strip() for i in items):
        if not item:
            continue
        tag = lookup.get(("slug", item)) or lookup.get((kind, _norm(item)))
        if tag is None or tag.kind != kind:
            raise panel.PanelError(f"Рубрика «{item}» не найдена среди "
                                   + ("форматов" if kind == CartoonTag.KIND_FORMAT else "тем")
                                   + ": укажите код или «Категория / Подтема»")
        ids.append(tag.pk)
    return ids


def _row_payload(row: dict, preset: CartoonPreset | None, lookup: dict) -> dict:
    payload: dict = {}
    for key in IMPORT_TEXTS:
        value = _cell(row, key)
        if value is not None:
            payload[key] = str(value)
    for key in ("is_pick",):
        value = _cell(row, key)
        if value is None:
            continue
        text = str(value).lower() if not isinstance(value, bool) else ("1" if value else "0")
        if text not in _TRUE + _FALSE:
            raise panel.PanelError(f"{key}: 1 или 0")
        payload[key] = text in _TRUE
    audience = _cell(row, "audience")
    if audience is not None:
        payload["audience"] = str(audience)
    sort = _cell(row, "sort_order")
    if sort is not None:
        if not (str(sort).isascii() and str(sort).isdigit()):
            raise panel.PanelError("sort_order — целое число")
        payload["sort_order"] = int(sort)
    technique = _cell(row, "technique")
    if technique is not None:
        if str(technique) == "-":
            payload["technique_id"] = None
        else:
            tag = lookup.get(("slug", str(technique))) or lookup.get((CartoonTag.KIND_TECHNIQUE, _norm(technique)))
            if tag is None or tag.kind != CartoonTag.KIND_TECHNIQUE:
                raise panel.PanelError(f"Сценарный приём «{technique}» не найден")
            payload["technique_id"] = tag.pk
    formats, themes = _cell(row, "formats"), _cell(row, "themes")
    if formats is not None or themes is not None:
        current = panel._tag_ids(preset) if preset is not None else []
        kinds = dict(CartoonTag.objects.filter(pk__in=current).values_list("pk", "kind"))
        keep_formats = [i for i in current if kinds.get(i) == CartoonTag.KIND_FORMAT]
        keep_themes = [i for i in current if kinds.get(i) == CartoonTag.KIND_THEME]
        new_formats = _parse_tags(formats, CartoonTag.KIND_FORMAT, lookup) if formats is not None else keep_formats
        new_themes = _parse_tags(themes, CartoonTag.KIND_THEME, lookup) if themes is not None else keep_themes
        payload["tag_ids"] = sorted(set(new_formats) | set(new_themes))
    return payload


_COMPARE = ("title", "title_en", "title_kg", "subtitle", "subtitle_en", "subtitle_kg", "description", "cast",
            "admin_note", "scene_prompt", "motion_prompt", "is_pick", "audience", "sort_order", "technique_id",
            "tag_ids")


def _compare_row(p: CartoonPreset) -> dict:
    row = panel.scene_row(p, used=0, info={})
    return {key: row.get(key) for key in _COMPARE}


def import_scenes(upload, *, dry_run: bool, actor, request=None) -> dict:
    """Импорт CSV/JSON: строки находятся по коду (slug), незнакомый код — новая сцена-черновик.

    Пустая ячейка ничего не меняет. Публикация импортом не делается — только в панели,
    с проверкой промпта, превью и теста. dry_run — показать, что изменится, ничего не записав.
    """
    rows = _read_rows(upload)
    lookup = _tag_lookup()
    report = {"dry_run": dry_run, "rows": len(rows), "created": 0, "updated": 0, "unchanged": 0,
              "errors": [], "preview": []}
    with transaction.atomic():
        # n — номер строки данных (без заголовка CSV), его и показываем в отчёте.
        for n, row in enumerate(rows, start=1):
            slug = str(_cell(row, "slug") or "").strip()
            if not slug:
                report["errors"].append({"row": n, "slug": "", "error": "Нет кода сцены (slug)"})
                continue
            preset = panel.scenes_qs().filter(slug=slug).first()
            try:
                payload = _row_payload(row, preset, lookup)
                if preset is None:
                    if not payload.get("title"):
                        raise panel.PanelError("Новой сцене нужно название")
                    with transaction.atomic():
                        made = panel.create_scene({**payload, "slug": slug}, actor=actor, request=request)
                    report["created"] += 1
                    if len(report["preview"]) < PREVIEW_ROWS:
                        report["preview"].append({"row": n, "slug": slug, "action": "create",
                                                  "title": made.title, "changes": {}})
                    continue
                if not payload:
                    report["unchanged"] += 1
                    continue
                before = _compare_row(preset)
                with transaction.atomic():
                    panel.edit_scene(preset, payload, actor=actor, request=request)
                after = _compare_row(panel.get_scene(preset.pk))
            except panel.PanelError as exc:
                report["errors"].append({"row": n, "slug": slug, "error": str(exc.detail)})
                continue
            changes = {k: [before[k], after[k]] for k in _COMPARE if before[k] != after[k]}
            if changes:
                report["updated"] += 1
                if len(report["preview"]) < PREVIEW_ROWS:
                    report["preview"].append({"row": n, "slug": slug, "action": "update",
                                              "title": preset.title, "changes": changes})
            else:
                report["unchanged"] += 1
        if dry_run:
            transaction.set_rollback(True)
    return report
