"""Перевести статьи блога на английский и кыргызский (Fara 09.12.2026).

По умолчанию — опубликованные статьи без настоящего перевода (пусто, копия
русского, заглушка «статья пока на русском», обрывок) и с пустым анонсом на
языке; готовые переводы, сделанные не автоматически, не трогает.

  python manage.py translate_blog_posts --dry-run        что будет переведено
  python manage.py translate_blog_posts --workers 4      перевести прямо сейчас
  python manage.py translate_blog_posts --ids 86,87      только эти статьи
  python manage.py translate_blog_posts --ids 86 --force перевести заново
  python manage.py translate_blog_posts --queue          отдать задачам Celery (по одной раз в 2,5 мин)

Статью, которую в это время переводит задача Celery, команда пропускает (и наоборот):
оба пишут в одну статью и платят за один и тот же перевод. Язык, автоперевод которого
дважды не прошёл проверку на нынешнем русском тексте, пропускается — кроме --force.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, as_completed

from django.core.cache import cache
from django.core.management.base import BaseCommand, CommandError
from django.db import connections

from content import i18n
from content.models import BlogPost


def _plan(post, langs, force) -> list:
    return [lang for lang in langs
            if i18n.wants(post, lang, force=force) and (force or not i18n.failing(post, lang))]


class Command(BaseCommand):
    help = "Перевести статьи блога на английский и кыргызский"

    def add_arguments(self, parser):
        parser.add_argument("--ids", default="", help="номера статей через запятую")
        parser.add_argument("--lang", choices=i18n.LANGS, help="только этот язык")
        parser.add_argument("--force", action="store_true", help="переводить и готовые переводы заново")
        parser.add_argument("--drafts", action="store_true", help="и черновики тоже")
        parser.add_argument("--limit", type=int, default=0, help="не больше N статей")
        parser.add_argument("--workers", type=int, default=1, help="переводить N статей одновременно (до 8)")
        parser.add_argument("--dry-run", action="store_true", help="только показать план")
        parser.add_argument("--queue", action="store_true", help="поставить задачи Celery вместо перевода здесь")

    def handle(self, *args, **opts):
        langs = (opts["lang"],) if opts.get("lang") else i18n.LANGS
        force = bool(opts.get("force"))
        qs = BlogPost.objects.all().order_by("pk")
        if not opts.get("drafts"):
            qs = qs.filter(is_published=True)
        raw_ids = str(opts.get("ids") or "").strip()
        if raw_ids:
            try:
                ids = [int(part) for part in raw_ids.split(",") if part.strip()]
            except ValueError:
                raise CommandError("--ids: номера через запятую") from None
            qs = qs.filter(pk__in=ids)

        plan = []
        for post in qs:
            need = _plan(post, langs, force)
            if need:
                plan.append((post, need))
        if opts.get("limit"):
            plan = plan[: max(0, int(opts["limit"]))]

        full = sum(1 for post, need in plan for lang in need if i18n.needs_translation(post, lang, force=force))
        only_fields = sum(len(need) for _, need in plan) - full
        self.stdout.write(f"Статей к переводу: {len(plan)} (текст целиком — {full} яз., "
                          f"только заголовок или анонс — {only_fields} яз.)")
        for post, need in plan:
            what = ", ".join(
                f"{lang}: {'текст' if i18n.needs_translation(post, lang, force=force) else 'заголовок/анонс'}"
                f" ({i18n.state(post, lang)})" for lang in need)
            self.stdout.write(f"  {post.pk} {post.slug[:60]} → {what}")
        held = sum(1 for post in qs for lang in langs
                   if not force and i18n.failing(post, lang) and i18n.wants(post, lang))
        if held:
            self.stdout.write(f"Пропущено после {i18n.MAX_AUTO_FAILURES} неудачных попыток: {held} яз. "
                              "(повторить — с --force)")
        if opts.get("dry_run") or not plan:
            return

        if opts.get("queue"):
            from content.tasks import QUEUE_SPACING, QUEUED_TTL, _queued_key, translate_blog_post

            # Очередь общая со сверкой платежей: задачи разнесены во времени, а не стоят друг за другом.
            for index, (post, need) in enumerate(plan):
                countdown = index * QUEUE_SPACING
                cache.set(_queued_key(post.pk), 1, countdown + QUEUED_TTL)
                translate_blog_post.apply_async(args=(post.pk, force, need), countdown=countdown)
            self.stdout.write(self.style.SUCCESS(
                f"Поставлено в очередь: {len(plan)}, по одной статье раз в {QUEUE_SPACING} с"))
            return

        from content.translate import spent

        before = spent()
        workers = max(1, min(8, int(opts.get("workers") or 1)))
        counts = {True: 0, False: 0, None: 0}
        if workers == 1:
            for post, need in plan:
                counts[self._one(post.pk, need, force)] += 1
        else:
            with ThreadPoolExecutor(max_workers=workers) as pool:
                futures = [pool.submit(self._threaded, post.pk, need, force) for post, need in plan]
                for future in as_completed(futures):
                    counts[future.result()] += 1
        done, failed, busy = counts[True], counts[False], counts[None]
        style = self.style.SUCCESS if not failed else self.style.WARNING
        line = f"Готово: переведено {done}, с ошибками {failed}"
        if busy:
            line += f", пропущено (переводила задача) {busy}"
        self.stdout.write(style(line))
        after = spent()
        self.stdout.write(f"Вызовов модели: {after['calls'] - before['calls']}, "
                          f"потрачено по данным OpenRouter: ${after['usd'] - before['usd']:.4f}")

    def _threaded(self, post_id, need, force):
        try:
            return self._one(post_id, need, force)
        finally:
            connections.close_all()

    def _one(self, post_id, need, force):
        """True — переведено, False — ошибка, None — статью сейчас переводит задача Celery."""
        from content.tasks import LOCK_TTL, _lock_key
        from content.translate import translate_post

        key = _lock_key(post_id)
        # Тот же замок, что у задачи: админка видит «Переводится…», задача ждёт своей очереди.
        if not cache.add(key, "command", LOCK_TTL):
            self.stdout.write(self.style.WARNING(f"{post_id}: статью сейчас переводит задача — пропуск"))
            return None
        try:
            post = BlogPost.objects.filter(pk=post_id).first()
            if post is None:
                return False
            try:
                result = translate_post(post, need, force=force)
            except Exception as exc:  # noqa: BLE001 — одна статья не останавливает остальные
                result = {lang: f"error: {type(exc).__name__}: {exc}" for lang in need}
            ok = all(not str(value).startswith("error") for value in result.values())
            line = f"{post_id} {post.slug[:50]}: " + "; ".join(f"{k} {v}" for k, v in result.items())
            self.stdout.write(self.style.SUCCESS(line) if ok else self.style.ERROR(line))
            return ok
        finally:
            cache.delete(key)
