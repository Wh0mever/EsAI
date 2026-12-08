# -*- coding: utf-8 -*-
"""Автонапоминание новичкам: «зарегистрировались и ещё ничего не создали».

Просьба Fara 05.12.2026 — уведомления, которые вовлекают. На проде 08.12 таких
людей за неделю 344: почта есть у 298, пуш разрешили 5, поэтому главный канал — письмо.

Как работает:
  * Задача mails.auto_idle_newcomers раз в час (в :05 по Бишкеку). Если
    автонапоминание включено, она собирает людей, у которых с регистрации прошло
    не меньше delay_hours часов (но не больше delay_hours + 72 ч: давних не
    трогаем, им — обычная рассылка) и нет ни одного списания за генерацию (как в
    аудитории рассылок «idle»).
  * Ночью не тревожим: запуск только с 10:00 до 21:00 по Бишкеку. Кто «созрел»
    ночью, получит утром.
  * Каждому один раз: AutoMailingSent, уникальность — на уровне базы.
  * Отправка — обычная Broadcast с automation=…: общие лимиты почты, ссылка
    отписки, пуши порциями, уведомление на сайте сразу. В общем списке рассылок
    таких нет; сводка и последние запуски — в карточке автонапоминания.
  * Сотрудники и выключенные аккаунты не получают.
По умолчанию выключено; включает и меняет текст главный администратор.
"""
from __future__ import annotations

from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.db.models import Exists, F, OuterRef
from django.utils import timezone

from . import broadcast as bc
from .models import AutoMailing, AutoMailingSent, Broadcast

User = get_user_model()

KIND = AutoMailing.KIND_IDLE_NEWCOMER
DELAY_CHOICES = (3, 6, 12, 24, 48, 72)
CATCH_UP = timedelta(hours=72)  # насколько дальше delay_hours ещё догоняем пропущенных
SEND_FROM_HOUR, SEND_TO_HOUR = 10, 21  # по Бишкеку, [10:00, 21:00)
MAX_PER_RUN = 2000
RECENT_RUNS = 5
CONTENT_FIELDS = ("channels", "subject", "body", "button_text", "button_url")


def _defaults() -> dict:
    """Стартовый текст. Без цен и чисел: цены меняются, а письмо остаётся."""
    return {
        "is_enabled": False,
        "delay_hours": 24,
        "channels": ["email", "site", "push"],
        "subject": "Ваши бесплатные кредиты ждут",
        "body": (
            "Здравствуйте!\n\n"
            "Вы зарегистрировались в EsAI, но ещё ничего не создали. Бесплатных кредитов "
            "на балансе хватит, чтобы попробовать.\n\n"
            "Начните с героя для мультфильма: опишите его парой слов — EsAI нарисует героя, "
            "а потом оживит его в сцене."
        ),
        "button_text": "Создать героя",
        "button_url": f"{bc._site_base()}/studio",
    }


def config() -> AutoMailing:
    """Настройки автонапоминания (строка создаётся при первом обращении, выключенной)."""
    obj = AutoMailing.objects.filter(kind=KIND).first()
    if obj is not None:
        return obj
    try:
        with transaction.atomic():
            return AutoMailing.objects.create(kind=KIND, **_defaults())
    except IntegrityError:  # создали параллельно
        return AutoMailing.objects.get(kind=KIND)


def _as_broadcast(cfg: AutoMailing, **extra) -> Broadcast:
    return Broadcast(channels=list(cfg.channels or []), subject=cfg.subject, body=cfg.body,
                     button_text=cfg.button_text, button_url=cfg.button_url, **extra)


def in_send_hours(now=None) -> bool:
    local = timezone.localtime(now or timezone.now())
    return SEND_FROM_HOUR <= local.hour < SEND_TO_HOUR


def eligible_users(cfg: AutoMailing, now=None):
    """Кому напоминание положено сейчас (без учёта ночной паузы и каналов)."""
    now = now or timezone.now()
    newest = now - timedelta(hours=cfg.delay_hours)
    oldest = newest - CATCH_UP
    qs = User.objects.filter(is_active=True, is_staff=False, is_superuser=False,
                             date_joined__gt=oldest, date_joined__lte=newest)
    already = AutoMailingSent.objects.filter(automation=cfg, user=OuterRef("pk"))
    return bc.exclude_creators(qs).exclude(Exists(already))


def _reachable(cfg: AutoMailing, ids: list[int]) -> list[int]:
    """Кому из ids есть чем доставить: на сайт — всем, иначе — у кого есть почта или пуш."""
    channels = set(cfg.channels or [])
    if "site" in channels:
        return ids
    users = User.objects.filter(pk__in=ids)
    reach: set[int] = set()
    if "email" in channels:
        reach.update(uid for uid, _ in bc._email_rows(users))
    if "push" in channels:
        reach.update(bc._push_user_ids(users))
    return [i for i in ids if i in reach]


def run(now=None) -> dict:
    """Один запуск (задача раз в час). Возвращает, что сделано, — для лога задачи."""
    now = now or timezone.now()
    cfg = config()
    if not cfg.is_enabled:
        return {"status": "off"}
    if not in_send_hours(now):
        return {"status": "night"}
    with transaction.atomic():
        # Блокировка строки настроек: два одновременных запуска не разошлют одним и тем же.
        cfg = AutoMailing.objects.select_for_update().get(pk=cfg.pk)
        if not cfg.is_enabled:
            return {"status": "off"}
        ids = list(eligible_users(cfg, now).order_by("date_joined", "pk")
                   .values_list("pk", flat=True)[:MAX_PER_RUN])
        if not ids:
            return {"status": "nobody"}
        reach = _reachable(cfg, ids)
        if not reach:
            # Выбранными каналами не до кого достучаться (например, только пуш, а
            # пуш никто не разрешил). Не отмечаем: появится подписка — дойдёт.
            return {"status": "unreachable", "users": len(ids)}
        b = _as_broadcast(
            cfg,
            name=f"Автонапоминание · {timezone.localtime(now):%d.%m %H:%M}",
            audience={"kind": "list", "list": "\n".join(str(i) for i in reach)},
            automation=cfg,
        )
        bc.check_ready(b)
        b.save()
        counts = bc.launch(b, User.objects.filter(pk__in=reach))
        b.save()
        AutoMailingSent.objects.bulk_create(
            [AutoMailingSent(automation=cfg, user_id=uid, broadcast=b, sent_at=now) for uid in reach],
            batch_size=1000, ignore_conflicts=True,
        )
        AutoMailing.objects.filter(pk=cfg.pk).update(last_run_at=now)
    return {"status": "sent", "broadcast": b.pk, "users": len(reach), **counts}


# ------------------------------------------------------------- админка ---

def stats(cfg: AutoMailing, now=None) -> dict:
    """Сводка для карточки: сколько получили и что сделали потом."""
    from plans.models import TokenTransaction

    now = now or timezone.now()
    sent = AutoMailingSent.objects.filter(automation=cfg)
    created = (TokenTransaction.objects
               .filter(user=OuterRef("user"), delta__lt=0, created_at__gt=OuterRef("sent_at"))
               .exclude(reason__in=bc.NOT_CREATING))
    return {
        "sent_total": sent.count(),
        "sent_7d": sent.filter(sent_at__gte=now - timedelta(days=7)).count(),
        "created_after": sent.filter(Exists(created)).count(),
        "paid_after": sent.filter(user__first_paid_at__gt=F("sent_at")).count(),
        "waiting": eligible_users(cfg, now).count(),
        "in_send_hours": in_send_hours(now),
    }


def _iso(dt) -> str | None:
    return dt.isoformat() if dt else None


def payload(cfg: AutoMailing, user) -> dict:
    runs = cfg.broadcasts.select_related("created_by", "started_by").order_by("-created_at", "-id")[:RECENT_RUNS]
    return {
        "kind": cfg.kind,
        "is_enabled": cfg.is_enabled,
        "delay_hours": cfg.delay_hours,
        "delay_choices": list(DELAY_CHOICES),
        "channels": list(cfg.channels or []),
        "subject": cfg.subject,
        "body": cfg.body,
        "button_text": cfg.button_text,
        "button_url": cfg.button_url,
        "send_hours": [SEND_FROM_HOUR, SEND_TO_HOUR],
        "catch_up_hours": int(CATCH_UP.total_seconds() // 3600),
        "last_run_at": _iso(cfg.last_run_at),
        "updated_at": _iso(cfg.updated_at),
        "updated_by": getattr(cfg.updated_by, "email", "") or "",
        "stats": stats(cfg),
        "runs": [bc.row(b) for b in runs],
        "can_edit": bool(getattr(user, "is_superuser", False)),
    }


def update(cfg: AutoMailing, data: dict, actor, *, request=None) -> AutoMailing:
    """Правка настроек главным администратором; каждое изменение — строка журнала."""
    from audit.services import log_admin_action

    changes = bc.clean_content({k: data[k] for k in CONTENT_FIELDS if k in data}, partial=True)
    if "delay_hours" in data:
        try:
            delay = int(data["delay_hours"])
        except (TypeError, ValueError):
            delay = -1
        if delay not in DELAY_CHOICES:
            hours = ", ".join(str(h) for h in DELAY_CHOICES)
            raise bc.BroadcastError("delay", f"Через сколько часов — одно из: {hours}")
        changes["delay_hours"] = delay
    if "is_enabled" in data:
        if not isinstance(data["is_enabled"], bool):
            raise bc.BroadcastError("is_enabled", "Включено — да или нет")
        changes["is_enabled"] = data["is_enabled"]

    with transaction.atomic():
        cfg = AutoMailing.objects.select_for_update().get(pk=cfg.pk)
        before = {k: getattr(cfg, k) for k in changes if getattr(cfg, k) != changes[k]}
        for k, v in changes.items():
            setattr(cfg, k, v)
        if cfg.is_enabled:
            # Включённое должно быть готово к отправке: каналы, тема, текст, кнопка целиком.
            bc.check_ready(_as_broadcast(cfg))
        if not before:
            return cfg
        cfg.updated_by = actor
        cfg.save()
        log_admin_action(actor, "broadcast.auto_edit", target=cfg, request=request,
                         before=before, after={k: changes[k] for k in before})
    return cfg


def send_test(cfg: AutoMailing, actor, email: str) -> dict:
    """Пробная отправка себе текущего текста (без записи о получателе)."""
    return bc.send_test(_as_broadcast(cfg), actor, email)
