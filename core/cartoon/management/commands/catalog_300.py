# -*- coding: utf-8 -*-
"""ТЗ «300 сцен» (Fara, 08.12.2026): разложить библиотеку по форматам и темам и завести
146 новых сцен черновиками — «пусть даже пока без самих сцен, но чтоб для них место было».

Данные — cartoon/data/catalog_300.json: 153 сцены библиотеки размечены по их настоящим
промптам, концепции 155–300 — по таблице клиента (сверка разметки — скриптом, см. "source").
Рубрики заводит миграция cartoon 0024 — без неё команда остановится.

Что команда не трогает:
  * сцене, у которой уже есть рубрики (из панели или прошлого прогона), рубрики не меняем;
    приём, описание, состав и заметку заполняем, только если там пусто;
  * настройки сцен — промпты, модели, длительность, показ, раздел, «Выбор EsAI» — не трогаем;
  * новую сцену ищем по коду: код уже занят — пропускаем; сцену, удалённую в панели, не
    возвращаем.
Первый прогон запоминается (настройка CATALOG_300_APPLIED_AT). Второй без флага ничего не
делает: иначе он вернул бы рубрики, описания и концепции, которые люди с тех пор убрали.
С --again дописывает пропущенное, но поля, которые люди правили после первого прогона (в
панели; в Django-админке — сцену целиком), не трогает.
Новые сцены — черновики: людям не видны, пока в панели не появятся промпт, превью и отметка
о проверенной тестовой генерации.

Запуск:  python manage.py catalog_300 [--dry-run] [--again]
"""
import json
from pathlib import Path

from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone
from django.utils.dateparse import parse_datetime

from cartoon import panel
from cartoon.models import CartoonPreset, CartoonTag

DATA = Path(__file__).resolve().parents[2] / "data" / "catalog_300.json"
SORT_BASE = 1000  # черновики — после сцен библиотеки, в порядке таблицы клиента
AUDIENCE = "adults"
MARK = "CATALOG_300_APPLIED_AT"  # когда каталог разложен впервые (adminapi.runtime)


class PeopleEdits:
    """Что люди правили у сцен после первого прогона: в панели — по полям (журнал действий),
    в Django-админке — сцену целиком (по журналу Django поля не разобрать)."""

    def __init__(self, since):
        from django.contrib.admin.models import LogEntry
        from django.contrib.contenttypes.models import ContentType

        from audit.models import AdminActionLog

        self.fields: dict[int, set] = {}
        rows = AdminActionLog.objects.filter(target_type="cartoon.cartoonpreset", created_at__gte=since)
        for target, before, after in rows.values_list("target_id", "before", "after"):
            if not str(target).isdigit():
                continue
            keys = set()
            for snapshot in (before, after):
                part = snapshot.get(panel.PRESET_KEY) if isinstance(snapshot, dict) else None
                if isinstance(part, dict):
                    keys |= set(part)
            self.fields.setdefault(int(target), set()).update(keys)
        kind = ContentType.objects.get_for_model(CartoonPreset)
        for object_id in LogEntry.objects.filter(content_type=kind, action_time__gte=since).values_list(
                "object_id", flat=True):
            if str(object_id).isdigit():
                self.fields.setdefault(int(object_id), set()).add("*")

    def touched(self, pk: int, *names: str) -> bool:
        got = self.fields.get(pk, ())
        return "*" in got or any(name in got for name in names)


class Command(BaseCommand):
    help = "Разложить сцены по форматам и темам и завести концепции из ТЗ «300 сцен» черновиками"

    def add_arguments(self, parser):
        parser.add_argument("--dry-run", action="store_true", help="Показать итог и ничего не записать")
        parser.add_argument("--file", default=str(DATA), help="Файл разметки (по умолчанию из репозитория)")
        parser.add_argument("--again", action="store_true",
                            help="Повторный прогон: дописать пропущенное, не трогая правок людей после первого")

    def handle(self, *args, **opts):
        from adminapi.runtime import get_runtime, set_runtime

        applied = get_runtime(MARK, "")
        if applied and not opts["again"]:
            self.stdout.write(
                f"Каталог уже разложен ({applied}). Повторный прогон вернул бы рубрики, поля и концепции, "
                "которые с тех пор убрали в панели, — ничего не делаю. Дописать пропущенное, не трогая "
                "правок людей: --again.")
            return
        since = parse_datetime(applied) if applied else None
        self.people = PeopleEdits(since) if since else None
        self.deleted = panel.deleted_preset_slugs()

        data = json.loads(Path(opts["file"]).read_text(encoding="utf-8"))
        tags = {tag.slug: tag for tag in CartoonTag.objects.all()}
        rows = data["existing"] + data["concepts"]
        need = {code for row in rows for code in row["tags"]} | {
            row["technique"] for row in rows if row.get("technique")}
        missing = sorted(need - set(tags))
        if missing and not applied:
            raise CommandError(f"Нет рубрик {missing[:8]} (всего {len(missing)}) — сначала migrate cartoon 0024")
        if missing:
            # Повторный прогон: рубрику с тех пор удалили в панели — её и не ставим.
            self.stdout.write("Рубрик больше нет, их пропускаю: " + ", ".join(missing))
        for row in data["concepts"]:
            if len(row["title"]) > 120 or len(row["cast"]) > panel.CAST_MAX or \
                    len(row["description"]) > panel.DESCRIPTION_MAX:
                raise CommandError(f"Концепция №{row['n']}: слишком длинное название, состав или описание")

        report = {"tagged": 0, "filled": 0, "untouched": 0, "absent": [], "created": 0, "exists": [],
                  "deleted": [], "people": 0}
        with transaction.atomic():
            for row in data["existing"]:
                self.existing(row, tags, report)
            template = panel._template() if data["concepts"] else None
            for row in data["concepts"]:
                self.concept(row, tags, template, report)
            if opts["dry_run"]:
                transaction.set_rollback(True)
        if not opts["dry_run"] and not applied:
            set_runtime(MARK, timezone.now().isoformat())

        head = "ПРОБНЫЙ ПРОГОН — ничего не записано. " if opts["dry_run"] else ""
        self.stdout.write(
            f"{head}Сцены библиотеки: рубрики назначены {report['tagged']}, дописаны поля у "
            f"{report['filled']}, уже размечены {report['untouched']}, нет в базе {len(report['absent'])}. "
            f"Новые сцены-черновики: заведено {report['created']}, код уже занят {len(report['exists'])}, "
            f"удалены в панели (не возвращаю) {len(report['deleted'])}.")
        if report["people"]:
            self.stdout.write(f"Правки людей после первого прогона сохранены у {report['people']} сцен.")
        if report["absent"]:
            self.stdout.write("Нет в базе: " + ", ".join(report["absent"]))
        if report["exists"]:
            self.stdout.write("Код занят: " + ", ".join(report["exists"]))
        if report["deleted"]:
            self.stdout.write("Удалены в панели: " + ", ".join(report["deleted"]))

    def _people_touched(self, preset, *names) -> bool:
        return self.people is not None and self.people.touched(preset.pk, *names)

    def existing(self, row, tags, report):
        preset = CartoonPreset.objects.filter(slug=row["slug"]).first()
        if preset is None:
            report["absent"].append(row["slug"])
            return
        touched = False
        kept = False
        if not preset.tags.exists():
            if self._people_touched(preset, "tags"):
                kept = True  # рубрики сняли люди — так и оставляем
            else:
                codes = [code for code in row["tags"] if code in tags]
                if codes:
                    preset.tags.set([tags[code].pk for code in codes])
                    report["tagged"] += 1
                    touched = True
        fields = {}
        if row.get("technique") and preset.technique_id is None and row["technique"] in tags:
            if self._people_touched(preset, "technique", "technique_id"):
                kept = True
            else:
                fields["technique"] = tags[row["technique"]]
        for name, key in (("description", "description"), ("cast", "cast"), ("admin_note", "note")):
            if row.get(key) and not getattr(preset, name).strip():
                if self._people_touched(preset, name):
                    kept = True
                else:
                    fields[name] = row[key]
        if kept:
            report["people"] += 1
        if fields:
            for name, value in fields.items():
                setattr(preset, name, value)
            preset.save(update_fields=list(fields))
            report["filled"] += 1
            touched = True
        if not touched:
            report["untouched"] += 1

    def concept(self, row, tags, template, report):
        if CartoonPreset.objects.filter(slug=row["slug"]).exists():
            report["exists"].append(row["slug"])
            return
        if row["slug"] in self.deleted:
            # Концепцию удалили в панели — не возвращаем.
            report["deleted"].append(row["slug"])
            return
        preset = CartoonPreset.objects.create(
            slug=row["slug"], title=row["title"], description=row["description"], cast=row["cast"],
            admin_note=row["note"], technique=tags.get(row["technique"]) if row.get("technique") else None,
            is_active=False, audience=AUDIENCE, sort_order=SORT_BASE + int(row["n"]) * 10,
            image_model=template.image_model, video_model=template.video_model,
            resolution=template.resolution, style_prompt=panel.STYLE_BY_AUDIENCE[AUDIENCE],
            duration=panel.DURATION_DEFAULT)
        preset.tags.set([tags[code].pk for code in row["tags"] if code in tags])
        report["created"] += 1
