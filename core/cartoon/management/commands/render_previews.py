"""Снять видео-превью для пресетов студии и завести стартовую библиотеку героев.

Превью — это то, ради чего пресет вообще существует: человек не читает промпт,
он смотрит ролик и понимает, что получит. Пока превью нет, карточка сцены
пустая и выбирать не из чего.

Снимаем ОДНИМ и тем же героем нарочно. Во-первых, десять сцен с одним котом
сразу показывают главное свойство студии — персонаж не меняется от сцены к
сцене. Во-вторых, так видно именно разницу сцен, а не разницу героев.

Расход настоящий, деньгами с баланса OpenRouter: около $0.5 за сцену (5 секунд
Wan 2.7 плюс кадр). Кредиты пользователя НЕ трогаются — это наш контент, а не
чей-то заказ, поэтому идём мимо биллинга.

Запуск:
    python manage.py render_previews              # только те, у кого превью нет
    python manage.py render_previews --force      # переснять всё
    python manage.py render_previews --only slug  # одну сцену
"""
import base64
import time
import uuid

import requests
from django.core.files.base import ContentFile
from django.core.management.base import BaseCommand

from cartoon.models import CartoonCharacter, CartoonPreset
from cartoon.services import generate_keyframe, generate_scene_video
from cartoon.clips import make_clip
from cartoon.thumbs import CHARACTER_BOX, POSTER_BOX, make_thumb

from cartoon.library import (CHARACTER_TRANSLATIONS, CHARACTERS, audience_of_character,
                             category_of)
from cartoon.models import CartoonCategory

# Как рисуем самого героя. Без слов «character sheet»: модель понимала их
# буквально и печатала подпись в самой картинке. Надписи запрещаем прямо.
_FRAMING = ("Full body view, standing, clean plain white background, "
            "NO text, NO captions, NO labels, NO watermark anywhere in the image. front view.")
STYLE_SUFFIX = f"{_FRAMING} 3D cartoon animation style, soft lighting, vibrant colors."
# Взрослого героя нельзя рисовать той же милой подачей: в детективе и драме
# он должен выглядеть человеком, а не игрушкой.
ADULT_STYLE_SUFFIX = (f"{_FRAMING} stylized 3D animated film style, semi-realistic adult "
                      "proportions, cinematic lighting, muted filmic colors, NOT childish.")


def _free_credits():
    """Сколько денег осталось на OpenRouter. None — если не удалось узнать."""
    from ai.handlers import _openrouter_config

    try:
        cfg = _openrouter_config()
        r = requests.get(f"{cfg['base_url'].rstrip('/')}/credits",
                         headers={"Authorization": f"Bearer {cfg['api_key']}"}, timeout=20)
        d = (r.json() or {}).get("data") or {}
        return float(d.get("total_credits") or 0) - float(d.get("total_usage") or 0)
    except Exception:
        # Не смогли узнать — не повод останавливать съёмку.
        return None


class Command(BaseCommand):
    help = "Снять видео-превью пресетов и создать стартовых персонажей"

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Переснять уже готовые превью")
        parser.add_argument("--only", type=str, default="",
                            help="Только эти пресеты (slug через запятую)")
        parser.add_argument("--hero", type=str, default="",
                            help="Снимать указанным героем, а не подобранным по разделу")
        parser.add_argument("--min-balance", type=float, default=10.0,
                            help="Остановиться, когда на OpenRouter останется меньше этой суммы")
        parser.add_argument("--skip-characters", action="store_true",
                            help="Не создавать библиотеку героев")

    # ------------------------------------------------------------------ герои
    def ensure_library(self):
        from ai.handlers import _openrouter_config

        cfg = _openrouter_config()
        for name, description, look, cat_slug in CHARACTERS:
            if CartoonCharacter.objects.filter(name=name, user__isnull=True, is_public=True).exists():
                continue
            audience = audience_of_character(name)
            suffix = ADULT_STYLE_SUFFIX if audience == "adults" else STYLE_SUFFIX
            self.stdout.write(f"  рисую героя: {name}")
            try:
                r = requests.post(
                    f"{cfg['base_url'].rstrip('/')}/images",
                    json={"model": "google/gemini-2.5-flash-image",
                          "prompt": f"{look}. {suffix}", "aspect_ratio": "1:1"},
                    headers={"Authorization": f"Bearer {cfg['api_key']}",
                             "Content-Type": "application/json"},
                    timeout=(10, 180),
                )
                b64 = (((r.json() or {}).get("data") or [{}])[0]).get("b64_json") or ""
                if not b64:
                    raise RuntimeError(f"http {r.status_code}: {str(r.text)[:150]}")
            except Exception as exc:
                self.stderr.write(self.style.WARNING(f"    не вышло: {exc}"))
                continue
            tr = CHARACTER_TRANSLATIONS.get(name, ("", ""))
            char = CartoonCharacter(
                user=None, name=name, name_en=tr[0], name_kg=tr[1],
                description=description, audience=audience,
                category=CartoonCategory.objects.filter(slug=category_of(cat_slug)).first(),
                source=CartoonCharacter.SOURCE_LIBRARY, is_public=True,
            )
            blob = base64.b64decode(b64)
            char.image.save(f"{uuid.uuid4().hex}.jpg", ContentFile(blob), save=False)
            thumb = make_thumb(blob, CHARACTER_BOX)
            if thumb:
                char.image_thumb.save(f"char-{uuid.uuid4().hex}.jpg", ContentFile(thumb), save=False)
            char.save()
            self.stdout.write(self.style.SUCCESS(f"    готов: {char.image.url}"))

    # ---------------------------------------------------------------- превью
    def handle(self, *args, **opts):
        if not opts.get("skip_characters"):
            self.stdout.write(self.style.MIGRATE_HEADING("Библиотека героев"))
            self.ensure_library()

        # is_public обязателен: без хозяина живут и фото гостей — в витрину им нельзя.
        library = list(CartoonCharacter.objects.filter(user__isnull=True, is_public=True)
                       .select_related("category"))
        if not library:
            self.stderr.write(self.style.ERROR("Нет ни одного библиотечного героя — превью снимать некем"))
            return

        forced = None
        if opts.get("hero"):
            forced = next((c for c in library if c.name == opts["hero"]), None)
            if not forced:
                self.stderr.write(self.style.ERROR(f"Нет героя «{opts['hero']}» в библиотеке"))
                return

        def hero_for(preset):
            """Кем снимать превью этой сцены.

            Раньше все превью снимались котом-супергероем. Для «Пробуждения»
            это мило, а для допроса и офисной презентации — пародия, поэтому
            герой берётся из того же раздела, а если его там нет — любой
            подходящий по аудитории.
            """
            if forced:
                return forced
            cat = preset.category.slug if preset.category_id else ""
            same = [c for c in library if c.category_id and c.category.slug == cat]
            if same:
                return same[0]
            want = preset.audience
            fit = [c for c in library if c.audience == want]
            return fit[0] if fit else library[0]

        qs = CartoonPreset.objects.filter(is_active=True).select_related(
            "image_model", "video_model", "category")
        if opts.get("only"):
            slugs = [x.strip() for x in str(opts["only"]).split(",") if x.strip()]
            qs = qs.filter(slug__in=slugs)
        elif not opts.get("force"):
            qs = qs.filter(preview_video="")

        total = qs.count()
        self.stdout.write(self.style.MIGRATE_HEADING(f"Превью: {total} сцен"))
        done = failed = 0

        floor = float(opts.get("min_balance") or 0)
        for i, preset in enumerate(qs, start=1):
            # Библиотеку снимаем на общий баланс OpenRouter — тот же, с которого
            # генерируют пользователи. Досняв её до нуля, мы остановили бы сайт,
            # поэтому перед каждой сценой смотрим, сколько осталось.
            if floor > 0:
                left = _free_credits()
                if left is not None and left < floor:
                    self.stdout.write(self.style.WARNING(
                        f"Остановился: на балансе ${left:.2f}, порог ${floor:.2f}. "
                        f"Снято {done}, осталось {total - i + 1}."))
                    break
            hero = hero_for(preset)
            self.stdout.write(f"[{i}/{total}] {preset.title} — {hero.name}")
            started = time.time()
            try:
                keyframe = generate_keyframe(preset, hero, model=preset.image_model)
                video_path = generate_scene_video(preset, keyframe)
            except Exception as exc:
                failed += 1
                self.stderr.write(self.style.WARNING(f"    не вышло: {exc}"))
                continue

            from django.core.files.storage import default_storage

            with default_storage.open(video_path, "rb") as fh:
                video_blob = fh.read()
            preset.preview_video.save(f"{preset.slug}.mp4", ContentFile(video_blob), save=False)
            # Лёгкая копия для ленты: там превью играют сами, и полный ролик
            # на 3.5 МБ съел бы мобильный трафик за пару экранов.
            clip = make_clip(video_blob)
            if clip:
                preset.preview_clip.save(f"{preset.slug}.mp4", ContentFile(clip), save=False)
            # Обложкой берём тот же кадр, с которого начинается ролик: пока
            # видео не подгрузилось, карточка показывает ровно его первый кадр.
            with default_storage.open(keyframe, "rb") as fh:
                poster_blob = fh.read()
            preset.preview_poster.save(f"{preset.slug}.png", ContentFile(poster_blob), save=False)
            # Лёгкая копия для сетки: оригинал больше мегабайта, а витрина
            # показывает сотню карточек разом.
            thumb = make_thumb(poster_blob, POSTER_BOX)
            if thumb:
                preset.preview_thumb.save(f"{preset.slug}.jpg", ContentFile(thumb), save=False)
            preset.save(update_fields=["preview_video", "preview_clip",
                                       "preview_poster", "preview_thumb"])
            done += 1
            self.stdout.write(self.style.SUCCESS(
                f"    готово за {int(time.time() - started)} с: {preset.preview_video.url}"))

        self.stdout.write(self.style.SUCCESS(f"Итог: снято {done}, не вышло {failed}"))
