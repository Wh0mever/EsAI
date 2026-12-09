"""Фоновый перевод статей блога (content/translate.py).

Задача идёт в общую очередь Celery — ту же, где сверка платежей, а слотов у этого
воркера два. Поэтому одновременно переводится не больше одной статьи (ACTIVE_KEY):
второй слот всегда свободен для платежей. Просьба, пришедшая, пока статью (или другую
статью) переводят, не теряется — задача повторяется через минуту.
"""
from __future__ import annotations

import logging
import time

import requests
from celery import shared_task
from django.conf import settings
from django.core.cache import cache
from django.db import transaction

from . import i18n

logger = logging.getLogger(__name__)

LOCK_TTL = 20 * 60
# Отметка «перевод в очереди»: админка показывает «Переводится…» с нажатия кнопки,
# а не только когда задача взялась за статью. Если воркер лежит — сама сгорит.
QUEUED_TTL = 15 * 60
# Одна статья за раз во всей очереди (см. выше).
ACTIVE_KEY = "blog-translate-active"
WAIT_SECONDS = 60
MAX_WAITS = 30          # полчаса ожидания — дальше что-то зависло: сдаёмся, пишем в лог
# translate_blog_posts --queue: задачи разносятся во времени, а не ждут друг друга.
QUEUE_SPACING = 150


def _lock_key(post_id: int) -> str:
    return f"blog-translate:{int(post_id)}"


def _queued_key(post_id: int) -> str:
    return f"blog-translate-queued:{int(post_id)}"


def _wait(post_id: int, force: bool, langs, requested_at: float, waited: int) -> None:
    """Статью (или другую статью) уже переводят — повторить через минуту, не теряя просьбу."""
    if waited >= MAX_WAITS:
        logger.warning("блог: перевод статьи %s за %s мин так и не дождался очереди — отменён",
                       post_id, MAX_WAITS * WAIT_SECONDS // 60)
        if not cache.get(_lock_key(post_id)):
            cache.delete(_queued_key(post_id))
        return
    cache.set(_queued_key(post_id), 1, QUEUED_TTL)
    translate_blog_post.apply_async(
        args=(post_id, force, list(langs) if langs else None),
        kwargs={"requested_at": requested_at, "waited": waited + 1},
        countdown=WAIT_SECONDS)


@shared_task(bind=True, ignore_result=True, max_retries=2, default_retry_delay=120,
             soft_time_limit=900, time_limit=960)
def translate_blog_post(self, post_id: int, force: bool = False, langs=None, requested_at=None, waited: int = 0):
    """Перевести статью на английский и кыргызский. Одна статья — один перевод за раз."""
    from .models import BlogPost
    from .translate import record_error, translate_lang

    requested_at = float(requested_at or time.time())
    key = _lock_key(post_id)
    if not cache.add(key, 1, LOCK_TTL):
        logger.info("блог: статья %s уже переводится — повтор через %s с", post_id, WAIT_SECONDS)
        return _wait(post_id, force, langs, requested_at, waited)
    if not cache.add(ACTIVE_KEY, int(post_id), LOCK_TTL):
        cache.delete(key)
        logger.info("блог: идёт перевод другой статьи — статья %s через %s с", post_id, WAIT_SECONDS)
        return _wait(post_id, force, langs, requested_at, waited)

    wanted = [lang for lang in (langs or i18n.LANGS) if lang in i18n.LANGS]
    pending = list(wanted)
    network_error = None
    try:
        force_langs = set(wanted) if force else set()
        # Русский текст правили, пока шёл перевод (1–3 минуты), — повторная задача из
        # сохранения ждёт замка. Поэтому после перевода проверяем ещё раз: что устарело,
        # переводим снова (не больше двух повторов).
        for _attempt in range(3):
            post = BlogPost.objects.filter(pk=post_id).first()
            if post is None:
                return
            # «Перевести заново», нажатое, пока статью переводила другая задача: язык,
            # переведённый уже после нажатия, второй раз не оплачиваем.
            forced = {lang for lang in force_langs if not i18n.translated_since(post, lang, requested_at)}
            todo = [lang for lang in pending if lang in forced or i18n.wants(post, lang)]
            if not todo:
                return
            result = {}
            for lang in todo:
                result[lang] = translate_lang(post, lang, force=lang in forced)
            logger.info("блог: перевод статьи %s (%s): %s", post.pk, post.slug, result)
            if any(str(value).startswith("error") for value in result.values()):
                return
            force_langs = set()
            post.refresh_from_db()
            pending = [lang for lang in wanted if i18n.wants(post, lang)]
            if not pending:
                return
    except requests.RequestException as exc:
        network_error = exc
    finally:
        if cache.get(ACTIVE_KEY) == int(post_id):
            cache.delete(ACTIVE_KEY)
        cache.delete(key)
        if network_error is None:
            cache.delete(_queued_key(post_id))

    # Сеть или таймаут OpenRouter: попробуем позже. Уже переведённое сохранено, а «Перевести
    # заново» второй раз не оплачивается (translated_since), поэтому повтор — с тем же заказом.
    if self.request.retries >= self.max_retries:
        logger.error("блог: перевод статьи %s не удался — OpenRouter недоступен (%s)", post_id, network_error)
        post = BlogPost.objects.filter(pk=post_id).first()
        if post is not None:
            for lang in pending:
                if lang in force_langs or i18n.wants(post, lang):
                    record_error(post, lang, f"OpenRouter недоступен: {network_error}")
        cache.delete(_queued_key(post_id))
        return
    logger.warning("блог: перевод статьи %s прервался (%s) — повтор", post_id, network_error)
    cache.set(_queued_key(post_id), 1, QUEUED_TTL)
    raise self.retry(exc=network_error, args=(post_id, force, wanted),
                     kwargs={"requested_at": requested_at, "waited": waited})


def is_translating(post_id: int) -> bool:
    return bool(cache.get(_lock_key(post_id)) or cache.get(_queued_key(post_id)))


def translating_ids(post_ids) -> set:
    """Какие из статей сейчас переводятся или ждут перевода — одним запросом к кэшу."""
    ids = [int(pk) for pk in post_ids]
    keys = {}
    for pk in ids:
        keys[_lock_key(pk)] = pk
        keys[_queued_key(pk)] = pk
    found = cache.get_many(list(keys)) if keys else {}
    return {keys[key] for key, value in found.items() if value}


def schedule_translation(post, *, force: bool = False, langs=None, automatic: bool = False) -> list:
    """Поставить перевод в очередь после коммита. Возвращает языки, которые уйдут в перевод.

    automatic — вызов из сохранения статьи: только опубликованные и только если
    BLOG_AUTO_TRANSLATE включён; язык, автоперевод которого дважды не прошёл проверку
    на нынешнем русском тексте, сам не повторяется. Кнопка в админке (automatic=False)
    работает всегда.
    """
    if automatic and (not getattr(settings, "BLOG_AUTO_TRANSLATE", True) or not post.is_published):
        return []
    wanted = [lang for lang in (langs or i18n.LANGS) if lang in i18n.LANGS]
    need = [lang for lang in wanted if i18n.wants(post, lang, force=force)]
    if automatic:
        need = [lang for lang in need if not i18n.failing(post, lang)]
    if not need:
        return []
    post_id = post.pk
    requested_at = time.time()
    # Отметку ставим до on_commit: без открытой транзакции он вызывает задачу сразу.
    cache.set(_queued_key(post_id), 1, QUEUED_TTL)

    def send():
        try:
            translate_blog_post.delay(post_id, force, need, requested_at=requested_at)
        except Exception:
            # Брокер недоступен: «Переводится…» не должно висеть в админке 15 минут.
            if not cache.get(_lock_key(post_id)):
                cache.delete(_queued_key(post_id))
            raise

    # robust: брокер недоступен — сохранение статьи всё равно проходит, сбой пишется в лог.
    transaction.on_commit(send, robust=True)
    return need
