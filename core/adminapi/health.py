# -*- coding: utf-8 -*-
"""Здоровье сайта: что сломалось прямо сейчас и кому об этом сказать.

15–16.12.2026 генерации стояли около 23 часов: сборка заполнила диск, воркеры упали,
а узнали об этом от клиента. Этот модуль раз в пять минут проверяет то, что тогда
сломалось, и всё остальное, без чего сайт не зарабатывает: место на диске, воркеров
каждой очереди, планировщик, генерации, письма, деньги у провайдера и начисления.

Кто запускает: крон на самом сервере (scripts/healthwatch.sh), а не celery, — упавший
celery не может сообщить о том, что он упал. Скрипт добавляет то, чего не видно изнутри
контейнера (host): состояние контейнеров, ответ сайта, возраст бэкапа.

Кому: пуш в браузер/на телефон людям из ALERT_USER_IDS (подписки держим и в кэше — на
случай, когда лежит сама база) и, если задан, чат Telegram ALERT_TELEGRAM_CHAT_ID. Повторяем не чаще REPEAT_HOURS, об окончании беды тоже пишем.
Сводка — на главной странице админки (GET /api/manage/health/).
"""
from __future__ import annotations

import logging
import shutil
from datetime import timedelta

from django.conf import settings
from django.core.cache import cache
from django.utils import timezone

logger = logging.getLogger("health")

OK, WARN, CRIT = "ok", "warn", "crit"
_WEIGHT = {OK: 0, WARN: 1, CRIT: 2}

HOST_KEY = "ops:health:host"          # последнее, что прислал скрипт с сервера
STATE_KEY = "ops:health:alerted"      # о чём уже сообщили
REPORT_KEY = "ops:health:report"      # последняя сводка — её и показывает админка
HOST_FRESH = timedelta(minutes=20)    # старше — сам сторож не работает
PUSH_KEY = "ops:health:push"          # подписки дежурных: чтобы сообщить, когда лежит сама база
REPEAT_HOURS = 6
CLEAR_RUNS = 3                        # беда ушла, если её нет три проверки подряд

DISK_WARN_GB, DISK_CRIT_GB = 12, 5
BACKUP_WARN_H, BACKUP_CRIT_H = 27, 51
QUEUE_WARN = {"celery": 300}          # остальные очереди — длинные генерации
QUEUE_WARN_DEFAULT = 25
GEN_WINDOW = timedelta(minutes=90)
BALANCE_WARN_USD, BALANCE_CRIT_USD = 15.0, 4.0

# Причины отказа, в которых виноват не человек со своей картинкой, а сервис.
_SYSTEM_CODES = {"provider_error", "provider_out_of_credits", "provider_busy", "provider_unavailable"}
_NOT_SYSTEM = ("описание отклонено", "отклонено модерацией", "не хватило кредитов", "недостаточно кредитов",
               "удалили", "прервали")


def _row(key: str, title: str, level: str, text: str) -> dict:
    return {"key": key, "title": title, "level": level, "text": text}


def _guard(key: str, title: str, fn) -> dict:
    """Упавшая проверка — тоже новость, но не повод уронить остальные."""
    try:
        level, text = fn()
        return _row(key, title, level, text)
    except Exception as exc:  # noqa: BLE001
        logger.exception("health: проверка %s упала", key)
        # crashed: состояние неизвестно — это не «починилось» (см. notify).
        return {**_row(key, title, WARN, f"Проверка не сработала: {type(exc).__name__}"), "crashed": True}


# --------------------------------------------------------------- проверки ---

def _database():
    from django.db import connection

    try:
        with connection.cursor() as cur:
            cur.execute("SELECT 1")
    except Exception as exc:  # noqa: BLE001
        logger.error("health: база не отвечает (%s)", type(exc).__name__)
        return CRIT, "База данных не отвечает: не работают вход, оплата и генерации."
    return OK, "База отвечает."


def _disk():
    root = str(getattr(settings, "MEDIA_ROOT", "") or settings.BASE_DIR)
    try:
        usage = shutil.disk_usage(root)
    except FileNotFoundError:
        usage = shutil.disk_usage(str(settings.BASE_DIR))
    free = usage.free / 1024 ** 3
    level = CRIT if free < DISK_CRIT_GB else WARN if free < DISK_WARN_GB else OK
    tail = " Генерации встанут, когда место кончится." if level != OK else ""
    return level, f"Свободно {free:.0f} ГБ из {usage.total / 1024 ** 3:.0f}.{tail}"


def _queues() -> list[str]:
    names = [settings.CELERY_TASK_DEFAULT_QUEUE]
    for attr in ("CELERY_MEDIA_QUEUE", "CELERY_VSTUDIO_QUEUE", "CELERY_CREATIVE_QUEUE"):
        name = (getattr(settings, attr, "") or "").strip()
        if name and name not in names:
            names.append(name)
    return names


_QUEUE_TITLES = {"celery": "общая", "media": "мультстудия и склейка", "vstudio": "видеостудия"}


def _live_queues() -> set[str]:
    """Очереди, которые сейчас кто-то слушает (отвечает главный процесс воркера, даже занятый)."""
    from core.celery import app

    replies = app.control.inspect(timeout=2.5).active_queues() or {}
    return {q.get("name") for queues in replies.values() for q in (queues or [])}


def _workers():
    live = _live_queues()
    dead = [q for q in _queues() if q not in live]
    if dead:
        names = ", ".join(_QUEUE_TITLES.get(q, q) for q in dead)
        return CRIT, f"Никто не обрабатывает очередь: {names}. Генерации и письма этой очереди стоят."
    return OK, f"Все очереди обслуживаются ({len(_queues())})."


def _queue_length(name: str) -> int:
    from core.celery import app

    with app.connection_or_acquire() as conn:
        return int(conn.default_channel.client.llen(name))


def _backlog():
    long = []
    for name in _queues():
        n = _queue_length(name)
        if n >= QUEUE_WARN.get(name, QUEUE_WARN_DEFAULT):
            long.append(f"{_QUEUE_TITLES.get(name, name)} — {n}")
    if long:
        return WARN, "Скопились задачи: " + ", ".join(long) + "."
    return OK, "Очереди не копятся."


def _beat():
    from django_celery_beat.models import PeriodicTask

    last = (PeriodicTask.objects.filter(enabled=True, last_run_at__isnull=False)
            .order_by("-last_run_at").values_list("last_run_at", flat=True).first())
    if last is None:
        return WARN, "Планировщик ещё ни разу не запускал задачи."
    minutes = (timezone.now() - last).total_seconds() / 60
    if minutes > 20:
        return CRIT, f"Планировщик молчит {minutes:.0f} мин: не сверяются оплаты и не довозятся генерации."
    return OK, "Плановые задачи идут."


def is_system_failure(error: str) -> bool:
    """Сбой сервиса, а не отказ по картинке, тексту или балансу человека."""
    from ai.provider_errors import explain_video_error

    text = str(error or "")
    if any(mark in text.lower() for mark in _NOT_SYSTEM):
        return False
    return explain_video_error(text)[1] in _SYSTEM_CODES


def _generations():
    from ai.models import GenerationLog
    from ai.provider_errors import explain_video_error

    since = timezone.now() - GEN_WINDOW
    rows = list(GenerationLog.objects.filter(created_at__gte=since)
                .values_list("status", "error").order_by("-id")[:2000])
    good = sum(1 for s, _ in rows if s in (GenerationLog.STATUS_DELIVERED, GenerationLog.STATUS_RECOVERED))
    bad = [e for s, e in rows
           if s in (GenerationLog.STATUS_FAILED, GenerationLog.STATUS_LOST) and is_system_failure(e)]
    broke = sum(1 for e in bad if explain_video_error(e)[1] == "provider_out_of_credits")
    window = int(GEN_WINDOW.total_seconds() // 60)
    if broke:
        return CRIT, f"Провайдер отказывает из-за денег на счёте: {broke} раз за {window} мин."
    if len(bad) >= 4 and not good:
        return CRIT, f"За {window} мин ни одной удачной генерации, сбоев сервиса — {len(bad)}."
    if len(bad) >= 3 and len(bad) > good:
        return WARN, f"За {window} мин сбоев сервиса больше, чем удач: {len(bad)} против {good}."
    return OK, f"За {window} мин выдано {good}, сбоев сервиса {len(bad)}."


def _waiting():
    from cartoon.models import CartoonScene

    limit = timezone.now() - timedelta(minutes=25)
    n = CartoonScene.objects.filter(status=CartoonScene.STATUS_NEW, updated_at__lt=limit).count()
    if n:
        # Не поломка: за чужими съёмками сцена может ждать и дольше (tasks._queue_allowance).
        # Если встали сами воркеры, об этом скажет проверка «Обработчики задач».
        return WARN, f"Сцены ждут съёмки больше 25 минут: {n}."
    return OK, "Никто не ждёт в очереди слишком долго."


def _mail():
    from mails import budget
    from mails.models import MailSendLog

    hour = MailSendLog.objects.filter(created_at__gt=timezone.now() - timedelta(minutes=60))
    lost = hour.filter(kind=budget.CODE, outcome__in=MailSendLog.LOST).count()
    snap = budget.snapshot()
    if lost:
        level = CRIT if lost >= 3 else WARN
        return level, f"Коды входа не ушли: {lost} за час. Хостинг принимает {snap['hourly_limit']} писем в час."
    return OK, f"За час ушло {snap['sent_60m']} из {snap['hourly_limit']} писем, коды доходят."


def _provider_money():
    from ai.models import OpenRouterAccount

    account = OpenRouterAccount.objects.filter(is_active=True).first()
    if account is None or account.balance_usd is None:
        return OK, "Рабочий счёт OpenRouter не задан в админке."
    spare = sum(float(b or 0) for b in OpenRouterAccount.objects.filter(auto_switch=True)
                .exclude(pk=account.pk).values_list("balance_usd", flat=True))
    have = float(account.balance_usd)
    text = f"На счёте «{account.title}» ${have:.2f}, на запасных ${spare:.2f}."
    total = have + spare
    level = CRIT if total < BALANCE_CRIT_USD else WARN if total < BALANCE_WARN_USD else OK
    return level, text + (" Пополните: без денег встанут чат, картинки и видео." if level != OK else "")


def _credits_owed():
    from payments.models import Payment
    from plans.models import TokenTransaction

    now = timezone.now()
    paid = list(Payment.objects.filter(success=True, created_at__gte=now - timedelta(days=3),
                                       created_at__lt=now - timedelta(minutes=30),
                                       request__token_purchase__isnull=False)
                .values_list("order_id", "user_id")[:500])
    if not paid:
        return OK, "Оплаченные пакеты начислены."
    users = {u for _, u in paid if u}
    done = set(TokenTransaction.objects.filter(user_id__in=users, delta__gt=0,
                                               created_at__gte=now - timedelta(days=4))
               .values_list("meta__order_id", flat=True))
    owed = [o for o, _ in paid if o not in done]
    if owed:
        return CRIT, f"Оплачено, но кредиты не начислены: {', '.join(owed[:5])}."
    return OK, f"Оплаченные пакеты начислены ({len(paid)} за трое суток)."


def _host_rows(host: dict | None) -> list[dict]:
    """То, что видно только с самого сервера (присылает scripts/healthwatch.sh)."""
    if not host:
        return [_row("watch", "Сторож сервера", WARN, "Проверка с сервера ещё не приходила.")]
    rows = []
    down = [str(s) for s in host.get("down") or []]
    if "down" in host and host["down"] is None:
        rows.append({**_row("containers", "Контейнеры", WARN, "Docker не ответил на запрос о контейнерах."),
                     "crashed": True})
    else:
        rows.append(_row("containers", "Контейнеры", CRIT if down else OK,
                         f"Не работают: {', '.join(down)}." if down else "Все контейнеры работают."))
    code = int(host.get("site_code") or 0)
    rows.append(_row("site", "Сайт снаружи", OK if 200 <= code < 400 else CRIT,
                     "Главная открывается." if 200 <= code < 400 else f"Главная не открывается (ответ {code or 'нет'})."))
    if "api_code" in host:
        # Главную отдаёт сайт, а вход и оплату — сервер: он может висеть при живой главной.
        api = int(host.get("api_code") or 0)
        bad = not 200 <= api < 500
        rows.append(_row("api", "Сервер сайта", CRIT if bad else OK,
                         f"Не отвечает (ответ {api or 'нет'}): не работают вход, оплата и генерации." if bad
                         else "Запросы к серверу проходят."))
    age = host.get("backup_age_h")
    if age is None:
        rows.append(_row("backup", "Копия базы", CRIT, "Копий базы нет."))
    else:
        age = float(age)
        level = CRIT if age > BACKUP_CRIT_H else WARN if age > BACKUP_WARN_H else OK
        rows.append(_row("backup", "Копия базы", level, f"Последняя копия — {age:.0f} ч назад."))
    return rows


CHECKS = (
    ("database", "База данных", _database),
    ("disk", "Место на диске", _disk),
    ("workers", "Обработчики задач", _workers),
    ("backlog", "Очереди", _backlog),
    ("beat", "Планировщик", _beat),
    ("generations", "Генерации", _generations),
    ("waiting", "Ожидание съёмки", _waiting),
    ("mail", "Почта", _mail),
    ("money", "Деньги у провайдера", _provider_money),
    ("credits", "Начисления", _credits_owed),
)
# Без базы эти проверки только ждали бы ответа по очереди.
_NEED_DB = {"beat", "generations", "waiting", "mail", "money", "credits"}


def _run_checks() -> list[dict]:
    rows: list[dict] = []
    no_db = False
    for key, title, fn in CHECKS:
        if no_db and key in _NEED_DB:
            rows.append({**_row(key, title, WARN, "Не проверено: база не отвечает."), "crashed": True})
            continue
        row = _guard(key, title, fn)
        rows.append(row)
        no_db = no_db or (key == "database" and row["level"] == CRIT)
    return rows


def collect(host: dict | None = None) -> dict:
    """Все проверки разом. host — свежие данные с сервера; нет — берём последние присланные."""
    now = timezone.now()
    if host is not None:
        cache.set(HOST_KEY, {**host, "at": now.isoformat()}, timeout=7 * 24 * 3600)
    else:
        host = cache.get(HOST_KEY)
    rows = _run_checks()
    host_rows = _host_rows(host)
    at = (host or {}).get("at")
    if at:
        from django.utils.dateparse import parse_datetime

        stamp = parse_datetime(at)
        if stamp and now - stamp > HOST_FRESH:
            minutes = (now - stamp).total_seconds() / 60
            # Устаревшие данные за живые не выдаём.
            host_rows = [_row("watch", "Сторож сервера", WARN, f"Не отзывается {minutes:.0f} мин.")]
    rows += host_rows
    worst = max((r["level"] for r in rows), key=_WEIGHT.get, default=OK)
    report = {"level": worst, "checks": rows, "checked_at": now.isoformat()}
    cache.set(REPORT_KEY, report, timeout=6 * 60)
    return report


def latest(fresh: bool = False) -> dict:
    """Сводка для админки: проверка с сервера не старше шести минут, иначе считаем заново."""
    return (None if fresh else cache.get(REPORT_KEY)) or collect()


# ------------------------------------------------------------- оповещение ---

def recipients():
    from django.contrib.auth import get_user_model

    ids = [int(i) for i in str(getattr(settings, "ALERT_USER_IDS", "") or "").replace(" ", "").split(",")
           if i.isdigit()]
    return get_user_model().objects.filter(pk__in=ids, is_active=True) if ids else get_user_model().objects.none()


def _push_people(title: str, body: str) -> int:
    from users.webpush import notify_user

    sent, keep = 0, []
    for user in recipients():
        try:
            sent += notify_user(user, title, body, url="/admin-new").get("sent", 0)
        except Exception:  # noqa: BLE001
            logger.exception("health: пуш не ушёл")
        keep += list(user.push_subs.values("endpoint", "p256dh", "auth"))
    _remember(keep)
    return sent


def _remember(subs: list[dict]) -> None:
    try:
        cache.set(PUSH_KEY, subs, timeout=30 * 24 * 3600)
    except Exception:  # noqa: BLE001
        logger.exception("health: подписки дежурных не сохранились")


def remember_recipients() -> None:
    """Подписки дежурных — в кэш, пока база жива: в ней они и лежат."""
    try:
        _remember([s for u in recipients() for s in u.push_subs.values("endpoint", "p256dh", "auth")])
    except Exception:  # noqa: BLE001
        logger.exception("health: подписки дежурных не прочитались")


def _push_remembered(title: str, body: str) -> int:
    """Пуш по сохранённым подпискам — без базы."""
    import json

    from pywebpush import webpush

    sent = 0
    data = json.dumps({"title": title, "body": body, "url": "/admin-new", "tag": "esai",
                       "icon": "/icon-192.png", "badge": "/icon-192.png"})
    for sub in cache.get(PUSH_KEY) or []:
        try:
            webpush({"endpoint": sub["endpoint"], "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]}}, data,
                    vapid_private_key=settings.VAPID_PRIVATE_KEY, vapid_claims={"sub": settings.VAPID_SUBJECT},
                    timeout=10)
            sent += 1
        except Exception as exc:  # noqa: BLE001
            logger.warning("health: пуш по сохранённой подписке не ушёл (%s)", type(exc).__name__)
    return sent


def _telegram(title: str, body: str) -> bool:
    chat = str(getattr(settings, "ALERT_TELEGRAM_CHAT_ID", "") or "").strip()
    token = str(getattr(settings, "TELEGRAM_PRODUCT_BOT_TOKEN", "") or "").strip()
    if not chat or not token:
        return False
    import requests

    try:
        r = requests.post(f"https://api.telegram.org/bot{token}/sendMessage",
                          json={"chat_id": chat, "text": f"{title}\n\n{body}"}, timeout=10)
    except requests.RequestException as exc:
        # Текст исключения содержит адрес с токеном — в лог только тип.
        logger.warning("health: Telegram недоступен (%s)", type(exc).__name__)
        return False
    if not r.ok:
        logger.warning("health: Telegram ответил %s", r.status_code)
    return r.ok


def send_alert(title: str, body: str, *, without_db: bool = False) -> dict:
    """Разослать сообщение всем каналам. Сбой одного канала не мешает другому.

    without_db — база лежит или может висеть: сначала сохранённые подписки, база — запасной путь.
    """
    ways = [_push_people, _push_remembered]
    out = {"push": 0, "telegram": False}
    for way in reversed(ways) if without_db else ways:
        try:
            out["push"] = way(title, body)
        except Exception:  # noqa: BLE001
            logger.exception("health: пуш не ушёл")
        if out["push"]:
            break
    out["telegram"] = _telegram(title, body)
    if not out["push"] and not out["telegram"]:
        logger.error("health: сообщить некому или не дошло — %s: %s", title, body)
    return out


def notify(report: dict) -> str:
    """Сообщить о новом и об исправленном. Молчит, пока ничего не меняется."""
    from django.utils.dateparse import parse_datetime

    now = timezone.now()
    rows = {r["key"]: r for r in report["checks"]}
    bad = {k: r for k, r in rows.items() if r["level"] == CRIT}
    no_db = "database" in bad
    if not no_db:
        remember_recipients()
    state = cache.get(STATE_KEY) or {}
    # Беда → сколько проверок подряд её уже нет. Показатель у самой границы то есть, то нет,
    # и без этого счёта телефон звенел бы каждые пять минут.
    known = dict(state.get("keys") or {})
    had = bool(known)
    for key in list(known):
        if key in bad:
            known[key] = 0
        elif key in rows and not rows[key].get("crashed"):
            known[key] += 1
            if known[key] >= CLEAR_RUNS:
                del known[key]
    last = parse_datetime(state["at"]) if state.get("at") else None
    fresh = [r for k, r in bad.items() if k not in known]
    repeat = bool(bad) and (last is None or now - last >= timedelta(hours=REPEAT_HOURS))
    result, at = "quiet", state.get("at")
    if fresh or repeat:
        told = fresh or list(bad.values())
        title = "EsAI: " + (told[0]["title"].lower() if len(told) == 1 else f"неполадок — {len(told)}")
        done = send_alert(title, "\n".join(f"{r['title']}: {r['text']}" for r in told)[:600], without_db=no_db)
        if done["push"] or done["telegram"]:
            known.update(dict.fromkeys(bad, 0))
            result, at = "alerted", now.isoformat()
        else:
            # Не дошло — не считаем, что сказали: попробуем на следующей проверке.
            result = "undelivered"
    elif had and not known:
        send_alert("EsAI: всё снова работает", "Неполадки устранены, проверки проходят.")
        result = "recovered"
    if known:
        cache.set(STATE_KEY, {"keys": known, "at": at}, timeout=7 * 24 * 3600)
    else:
        cache.delete(STATE_KEY)
    return result
