"""Рассылки из новой админки: письмо, уведомление на сайте и пуш одним окном.

Кому — «аудитория» (audience): все, платившие, не платившие, новые/давние по дате
регистрации, отдельный список адресов или ID. Каналы:
  email — письмо на почту. Без почты-заглушки Telegram (@social.esai.local) и без
          отписавшихся (MailUnsubscribe). В каждом письме ссылка «Отписаться» и
          заголовки List-Unsubscribe (Gmail требует их от массовых рассылок).
  site  — уведомление на сайте (users.Notification, в профиле «Уведомления»):
          создаётся сразу всем при запуске.
  push  — пуш в браузер/на телефон тем, кто разрешил (users.WebPushSubscription).

Почта уходит через ящик хостинга (SMTP), поэтому медленно и с потолком:
не больше MAIL_BROADCAST_PER_MINUTE писем в минуту, MAIL_BROADCAST_PER_DAY за
сутки на все рассылки вместе и — главное — в пределах часового лимита хостинга
за вычетом мест под коды входа (mails/budget.py). Задача mails.broadcast_tick отправляет порцию
и ставит себя снова через минуту; получатели заморожены строками
BroadcastRecipient, поэтому перезапуск воркера ничего не теряет и не дублирует.
"""
from __future__ import annotations

import html
import logging
import re
import smtplib
from datetime import timedelta
from typing import Iterable
from urllib.parse import urlsplit

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core import signing
from django.core.cache import cache
from django.core.mail import EmailMultiAlternatives, get_connection
from django.db import transaction
from django.db.models import Count, Exists, OuterRef, Q
from django.utils import timezone

from . import budget
from .models import Broadcast, BroadcastRecipient, MailUnsubscribe

logger = logging.getLogger("mails")
User = get_user_model()

CHANNELS = ("email", "site", "push")
AUDIENCE_KINDS = ("all", "paid", "unpaid", "new", "old", "idle", "list")
# Списания, которые не значат «человек что-то создал»: перевод другому, сгорание
# нормы подписки, возврат денег за пакет.
NOT_CREATING = ("transfer_out", "subscription_expire", "refund")
PLACEHOLDER_DOMAIN = "@social.esai.local"
SUBJECT_MAX = 150
BODY_MAX = 10000
LIST_MAX = 5000
PUSH_PER_TICK = 200
TICK_SECONDS = 60
UNSUB_SALT = "mails.unsubscribe"

# Лимит исходящих писем у хостинга (hosting.satcom.kg). Хостинг отвечает на него
# кодом 554 — по стандарту «постоянная ошибка», хотя лимит временный. До 22.12.2026
# рассылка считала такой адрес безнадёжным, помечала «не доставлено» и сразу шла
# к следующему: 5044 письма потеряны, а лимит выжигался до нуля — и у людей не
# уходил код входа (503 на /api/users/signin/). Теперь отказ по лимиту узнаём по
# тексту при любом коде: адрес остаётся в очереди, рассылки замолкают на
# QUOTA_PAUSE_MINUTES, а коды входа шлются как прежде — им достаётся остаток лимита.
QUOTA_PAUSE_MINUTES = 30
QUOTA_CACHE_KEY = "mails:smtp_quota_until"
# Только лимит ИСХОДЯЩИХ. «Mailbox over quota» — это переполненный ящик получателя:
# такой адрес должен получить «не доставлено», а не ждать в очереди вечно.
_QUOTA_RE = re.compile(
    r"limit on the number of allowed outgoing|outgoing (?:e-?mails?|messages?|mail)\b.{0,40}\b(?:exceeded|limit|quota)|"
    r"(?:sending|hourly|daily|outgoing)(?: e-?mail| message| mail| sending)? (?:limit|quota)|"
    r"rate ?limit|too many (?:messages|mails|e-?mails)",
    re.IGNORECASE,
)
_MAILBOX_FULL_RE = re.compile(r"mailbox|over ?quota|\b[45]\.2\.2\b", re.IGNORECASE)
# Автонапоминание («вы зарегистрировались и ничего не создали») через двое суток уже
# не к месту. Не успели из-за лимита — письмо пропускаем, очередь не растёт вечно.
AUTO_EMAIL_TTL = timedelta(hours=48)
# Письма в каждый момент шлёт одна рассылка. Замок в tick() у каждой свой, а час у хостинга
# общий: рассылки ждали одного и того же места, просыпались в одну секунду, обе видели его
# свободным и обе отправляли. 22.12.2026 так ушло два письма вместо одного, и новичок
# остался без кода входа.
EMAIL_LOCK = "mails:broadcast:email:lock"
LOCK_SECONDS = 10 * 60


def is_quota_error(exc) -> bool:
    """Отказ почтового сервера из-за лимита исходящих (при любом SMTP-коде)."""
    raw = getattr(exc, "smtp_error", None)
    if isinstance(raw, bytes):
        raw = raw.decode("utf-8", "replace")
    text = f"{raw or ''} {exc}"
    return bool(_QUOTA_RE.search(text)) and not _MAILBOX_FULL_RE.search(text)


def mark_quota_hit(minutes: int = QUOTA_PAUSE_MINUTES) -> None:
    """Хостинг упёрся в лимит: рассылки молчат minutes минут (коды входа — нет)."""
    until = timezone.now() + timedelta(minutes=minutes)
    cache.set(QUOTA_CACHE_KEY, until.isoformat(), timeout=minutes * 60)


def quota_paused() -> bool:
    return bool(cache.get(QUOTA_CACHE_KEY))


class BroadcastError(Exception):
    """Ошибка, которую панель показывает человеку как есть (code — для фронта)."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


# ------------------------------------------------------------------ лимиты ---

def per_minute() -> int:
    return max(1, int(getattr(settings, "MAIL_BROADCAST_PER_MINUTE", 20) or 20))


def per_day() -> int:
    return max(1, int(getattr(settings, "MAIL_BROADCAST_PER_DAY", 3000) or 3000))


def sent_last_24h() -> int:
    since = timezone.now() - timedelta(hours=24)
    return BroadcastRecipient.objects.filter(
        channel=BroadcastRecipient.Channel.EMAIL,
        status=BroadcastRecipient.Status.SENT,
        sent_at__gte=since,
    ).count()


def limits_payload() -> dict:
    return {"per_minute": per_minute(), "per_day": per_day(), "sent_24h": sent_last_24h(),
            **budget.snapshot(), "paused": quota_paused()}


def eta_minutes(pending: int) -> int | None:
    """Сколько минут займут pending писем. None — при таком лимите рассылкам мест нет вовсе."""
    if pending <= 0:
        return 0
    by_minute = (pending + per_minute() - 1) // per_minute()
    hourly = budget.bulk_per_hour()
    if hourly <= 0:
        return None
    # Первая часовая порция уходит сразу, дальше — по порции в час.
    by_hour = ((pending - 1) // hourly) * 60
    by_day = ((pending - 1) // per_day()) * 24 * 60
    return max(by_minute, by_hour, by_day)


# --------------------------------------------------------------- аудитория ---

def clean_audience(raw) -> dict:
    raw = raw if isinstance(raw, dict) else {}
    kind = str(raw.get("kind") or "all")
    if kind not in AUDIENCE_KINDS:
        raise BroadcastError("audience_kind", "Неизвестный выбор получателей")
    out = {"kind": kind}
    if kind in ("new", "old", "idle"):
        try:
            days = int(raw.get("days") or 0)
        except (TypeError, ValueError):
            days = 0
        if not 1 <= days <= 3650:
            raise BroadcastError("audience_days", "Число дней — от 1 до 3650")
        out["days"] = days
    if kind == "list":
        text = str(raw.get("list") or "")
        if len(text) > 200_000:
            raise BroadcastError("audience_list", "Список слишком длинный")
        out["list"] = text
    return out


def _parse_list(text: str) -> tuple[list[int], list[str]]:
    ids, emails = [], []
    for token in re.split(r"[\s,;]+", text or ""):
        token = token.strip().strip("<>\"'")
        if not token:
            continue
        if token.isdigit():
            ids.append(int(token))
        elif "@" in token:
            emails.append(token.lower())
    if len(ids) + len(emails) > LIST_MAX:
        raise BroadcastError("audience_list", f"В списке больше {LIST_MAX} адресов")
    return ids, emails


def exclude_creators(qs):
    """Оставить тех, кто ещё ничего не создал: ни одного списания кредитов за генерацию.

    Любая генерация стоит не меньше 1 кредита, поэтому списание есть у каждого, кто
    что-то сделал. Перевод другому, сгорание нормы подписки и возврат — не в счёт.
    """
    from plans.models import TokenTransaction

    spent = (TokenTransaction.objects.filter(user=OuterRef("pk"), delta__lt=0)
             .exclude(reason__in=NOT_CREATING))
    return qs.exclude(Exists(spent))


def audience_users(audience: dict):
    """Пользователи аудитории (только активные аккаунты)."""
    qs = User.objects.filter(is_active=True)
    kind = audience.get("kind", "all")
    now = timezone.now()
    if kind == "paid":
        qs = qs.filter(first_paid_at__isnull=False)
    elif kind == "unpaid":
        qs = qs.filter(first_paid_at__isnull=True)
    elif kind == "new":
        qs = qs.filter(date_joined__gte=now - timedelta(days=audience["days"]))
    elif kind == "old":
        qs = qs.filter(date_joined__lt=now - timedelta(days=audience["days"]))
    elif kind == "idle":
        # Зарегистрировались за последние N дней и ещё ничего не создали (просьба
        # Fara 05.12.2026 — вовлекать тех, кто получил бесплатные кредиты и не начал).
        qs = exclude_creators(qs.filter(date_joined__gte=now - timedelta(days=audience["days"])))
    elif kind == "list":
        ids, emails = _parse_list(audience.get("list", ""))
        if not ids and not emails:
            return qs.none()
        cond = Q(pk__in=ids) if ids else Q()
        if emails:
            email_q = Q()
            for e in emails:
                email_q |= Q(email__iexact=e)
            cond = cond | email_q if ids else email_q
        qs = qs.filter(cond)
    return qs


def _email_rows(users_qs) -> list[tuple[int, str]]:
    """(user_id, email) для писем: без заглушек, без отписавшихся, по одному на адрес."""
    unsub = set(MailUnsubscribe.objects.values_list("email", flat=True))
    seen, rows = set(), []
    for uid, email in users_qs.exclude(email__isnull=True).exclude(email="").values_list("pk", "email").order_by("pk"):
        e = (email or "").strip().lower()
        if not e or "@" not in e or e.endswith(PLACEHOLDER_DOMAIN) or e in unsub or e in seen:
            continue
        seen.add(e)
        rows.append((uid, e))
    return rows


def _push_user_ids(users_qs) -> list[int]:
    return list(users_qs.filter(push_subs__isnull=False).values_list("pk", flat=True).distinct().order_by("pk"))


def audience_counts(audience_raw) -> dict:
    audience = clean_audience(audience_raw)
    users = audience_users(audience)
    total = users.count()
    return {
        "users": total,
        "email": len(_email_rows(users)),
        "site": total,
        "push": len(_push_user_ids(users)),
        "unsubscribed": MailUnsubscribe.objects.count(),
    }


# ------------------------------------------------------------- содержимое ---

def clean_content(data: dict, *, partial: bool = False) -> dict:
    """Проверка полей черновика. partial — только присланные поля (PATCH)."""
    out = {}
    if "name" in data or not partial:
        out["name"] = str(data.get("name") or "").strip()[:200]
    if "channels" in data or not partial:
        ch = data.get("channels") or []
        if not isinstance(ch, (list, tuple)):
            raise BroadcastError("channels", "Каналы — список")
        ch = [c for c in CHANNELS if c in ch]
        out["channels"] = ch
    if "subject" in data or not partial:
        subject = " ".join(str(data.get("subject") or "").split())
        if len(subject) > SUBJECT_MAX:
            raise BroadcastError("subject_long", f"Тема — не длиннее {SUBJECT_MAX} знаков")
        out["subject"] = subject
    if "body" in data or not partial:
        body = str(data.get("body") or "").replace("\r\n", "\n").strip()
        if len(body) > BODY_MAX:
            raise BroadcastError("body_long", f"Текст — не длиннее {BODY_MAX} знаков")
        out["body"] = body
    if "button_text" in data or not partial:
        out["button_text"] = " ".join(str(data.get("button_text") or "").split())[:60]
    if "button_url" in data or not partial:
        url = str(data.get("button_url") or "").strip()
        if url:
            if url.startswith("/"):
                url = _site_base() + url
            parts = urlsplit(url)
            if parts.scheme not in ("http", "https") or not parts.netloc:
                raise BroadcastError("button_url", "Ссылка кнопки должна начинаться с https://")
        out["button_url"] = url[:500]
    if "audience" in data or not partial:
        out["audience"] = clean_audience(data.get("audience") or {})
    return out


def check_ready(b: Broadcast) -> None:
    """Можно ли запускать: поля, которые нужны выбранным каналам."""
    if not b.channels:
        raise BroadcastError("channels", "Выберите хотя бы один канал")
    if not b.subject:
        raise BroadcastError("subject", "Напишите тему (заголовок)")
    if not b.body:
        raise BroadcastError("body", "Напишите текст")
    if bool(b.button_text) != bool(b.button_url):
        raise BroadcastError("button", "У кнопки нужны и текст, и ссылка (или оставьте оба поля пустыми)")


def _site_base() -> str:
    base = (getattr(settings, "SITE_BASE_URL", "") or "").strip().rstrip("/")
    return base or "https://esai.kg"


_URL_RE = re.compile(r"(https?://[^\s<]+[^\s<.,;:!?)\]»\"'])")


def _paragraphs_html(text: str) -> str:
    parts = []
    for para in re.split(r"\n\s*\n", text.strip()):
        if not para.strip():
            continue
        safe = html.escape(para.strip())
        safe = _URL_RE.sub(lambda m: f'<a href="{m.group(1)}" style="color:#b8860b;text-decoration:underline">{m.group(1)}</a>', safe)
        safe = safe.replace("\n", "<br>")
        parts.append(f'<p style="margin:0 0 14px;font-size:15px;line-height:1.6;color:#1f1f1f">{safe}</p>')
    return "\n".join(parts)


def unsubscribe_token(email: str) -> str:
    return signing.dumps(email.strip().lower(), salt=UNSUB_SALT, compress=True)


def email_from_token(token: str) -> str | None:
    try:
        value = signing.loads(token, salt=UNSUB_SALT)
    except signing.BadSignature:
        return None
    return value if isinstance(value, str) and "@" in value else None


def unsubscribe_url(email: str) -> str:
    return f"{_site_base()}/api/mails/unsubscribe/{unsubscribe_token(email)}/"


def render_email(subject: str, body: str, button_text: str = "", button_url: str = "",
                 *, unsub_url: str = "#") -> tuple[str, str]:
    """HTML и простой текст письма (таблицы и встроенные стили — для почтовых программ)."""
    base = _site_base()
    logo = f"{base}/icon-192.png"
    button = ""
    if button_text and button_url:
        button = (
            '<table role="presentation" cellpadding="0" cellspacing="0" style="margin:8px 0 18px"><tr>'
            f'<td style="border-radius:999px;background:#F5C518">'
            f'<a href="{html.escape(button_url, quote=True)}" '
            'style="display:inline-block;padding:13px 26px;font-size:15px;font-weight:700;color:#141414;'
            f'text-decoration:none;border-radius:999px">{html.escape(button_text)}</a></td></tr></table>'
        )
    html_out = f"""<!doctype html>
<html lang="ru"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{html.escape(subject)}</title></head>
<body style="margin:0;padding:0;background:#f4f4f2">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="background:#f4f4f2;padding:24px 12px">
<tr><td align="center">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" style="max-width:560px;background:#ffffff;border-radius:18px;border:1px solid #e8e8e4">
<tr><td style="padding:26px 28px 6px">
<table role="presentation" cellpadding="0" cellspacing="0"><tr>
<td style="vertical-align:middle"><img src="{logo}" width="36" height="36" alt="EsAI" style="display:block;border-radius:9px"></td>
<td style="vertical-align:middle;padding-left:10px;font:700 18px/1 Arial,Helvetica,sans-serif;color:#141414">EsAI</td>
</tr></table></td></tr>
<tr><td style="padding:14px 28px 8px;font-family:Arial,Helvetica,sans-serif">
<h1 style="margin:0 0 14px;font-size:21px;line-height:1.3;color:#141414">{html.escape(subject)}</h1>
{_paragraphs_html(body)}
{button}
</td></tr>
<tr><td style="padding:14px 28px 24px;border-top:1px solid #efefeb;font:12px/1.5 Arial,Helvetica,sans-serif;color:#8a8a85">
Вы получили это письмо, потому что зарегистрированы на <a href="{base}" style="color:#8a8a85">esai.kg</a>.
<a href="{html.escape(unsub_url, quote=True)}" style="color:#8a8a85;text-decoration:underline">Отписаться от рассылки</a>
</td></tr>
</table></td></tr></table></body></html>"""
    text_parts = [subject, "", body.strip()]
    if button_text and button_url:
        text_parts += ["", f"{button_text}: {button_url}"]
    text_parts += ["", "—", f"EsAI · {base}", f"Отписаться от рассылки: {unsub_url}"]
    return html_out, "\n".join(text_parts)


def _push_text(body: str) -> str:
    text = " ".join(body.split())
    return text if len(text) <= 180 else text[:177].rstrip() + "…"


def _site_body(b: Broadcast) -> str:
    body = b.body
    if b.button_text and b.button_url:
        body = f"{body}\n\n{b.button_text}: {b.button_url}"
    return body


def build_message(b: Broadcast, email: str, connection=None) -> EmailMultiAlternatives:
    unsub = unsubscribe_url(email)
    html_out, text_out = render_email(b.subject, b.body, b.button_text, b.button_url, unsub_url=unsub)
    msg = EmailMultiAlternatives(
        subject=b.subject,
        body=text_out,
        from_email=settings.DEFAULT_FROM_EMAIL,
        to=[email],
        connection=connection,
        headers={
            "List-Unsubscribe": f"<{unsub}>",
            "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
            "Precedence": "bulk",
        },
    )
    msg.attach_alternative(html_out, "text/html")
    msg.mail_kind = budget.BULK
    return msg


# ------------------------------------------------------------- состояние ---

def progress(b: Broadcast) -> dict:
    rows = (
        BroadcastRecipient.objects.filter(broadcast=b)
        .values("channel", "status")
        .annotate(n=Count("id"))
    )
    out = {ch: {"total": 0, "sent": 0, "failed": 0, "pending": 0, "skipped": 0} for ch in ("email", "push")}
    for r in rows:
        bucket = out.setdefault(r["channel"], {"total": 0, "sent": 0, "failed": 0, "pending": 0, "skipped": 0})
        bucket[r["status"]] = bucket.get(r["status"], 0) + r["n"]
        bucket["total"] += r["n"]
    out["site"] = {"total": b.site_total}
    out["eta_minutes"] = eta_minutes(out["email"]["pending"])
    return out


# ---------------------------------------------------------------- запуск ---

def launch(b: Broadcast, users) -> dict:
    """Заморозить получателей рассылки b среди users и поставить отправку.

    Строки писем и пушей — BroadcastRecipient, уведомление на сайте — всем сразу;
    статус «идёт отправка» (или «завершена», если остался только сайт). Вызывать
    внутри транзакции; b сохраняет вызывающий. Никого не нашлось — BroadcastError("empty").
    Возвращает, сколько получателей по каждому каналу.
    """
    from users.models import Notification, NotificationDelivery

    now = timezone.now()
    email_rows = _email_rows(users) if "email" in b.channels else []
    push_ids = _push_user_ids(users) if "push" in b.channels else []
    site_ids = list(users.values_list("pk", flat=True)) if "site" in b.channels else []
    if not (email_rows or push_ids or site_ids):
        raise BroadcastError("empty", "Под выбранные условия не попал ни один получатель")

    BroadcastRecipient.objects.bulk_create(
        [BroadcastRecipient(broadcast=b, channel="email", user_id=uid, email=e) for uid, e in email_rows],
        batch_size=1000,
    )
    BroadcastRecipient.objects.bulk_create(
        [BroadcastRecipient(broadcast=b, channel="push", user_id=uid) for uid in push_ids],
        batch_size=1000,
    )
    if site_ids:
        note = Notification.objects.create(title=b.subject[:200], body=_site_body(b))
        NotificationDelivery.objects.bulk_create(
            [NotificationDelivery(notification=note, recipient_id=uid) for uid in site_ids],
            batch_size=1000, ignore_conflicts=True,
        )
        b.notification = note
        b.site_total = len(site_ids)

    b.status = Broadcast.Status.SENDING if (email_rows or push_ids) else Broadcast.Status.DONE
    b.started_at = now
    b.finished_at = None if b.status == Broadcast.Status.SENDING else now
    if b.status == Broadcast.Status.SENDING:
        bid = b.pk
        transaction.on_commit(lambda: _queue_tick(bid, 0))
    return {"email": len(email_rows), "push": len(push_ids), "site": len(site_ids)}


def start(b: Broadcast, actor, *, request=None) -> Broadcast:
    """Заморозить получателей, создать уведомление на сайте и поставить отправку."""
    from audit.services import log_admin_action

    with transaction.atomic():
        b = Broadcast.objects.select_for_update().get(pk=b.pk)
        if b.status != Broadcast.Status.DRAFT:
            raise BroadcastError("not_draft", "Эта рассылка уже запущена")
        check_ready(b)
        counts = launch(b, audience_users(clean_audience(b.audience)))
        b.started_by = actor
        b.save()
        log_admin_action(
            actor, "broadcast.start", target=b, request=request,
            after={"channels": b.channels, **counts, "audience": b.audience, "subject": b.subject},
        )
    return b


def cancel(b: Broadcast, actor, *, request=None) -> Broadcast:
    from audit.services import log_admin_action

    with transaction.atomic():
        b = Broadcast.objects.select_for_update().get(pk=b.pk)
        if b.status not in (Broadcast.Status.SENDING, Broadcast.Status.PAUSED):
            raise BroadcastError("not_running", "Рассылка не идёт — отменять нечего")
        b.status = Broadcast.Status.CANCELLED
        b.finished_at = timezone.now()
        b.save(update_fields=["status", "finished_at", "updated_at"])
        # Кому ещё не ушло — «пропущено»: так в отчёте видно, сколько не отправлено.
        BroadcastRecipient.objects.filter(broadcast=b, status=BroadcastRecipient.Status.PENDING).update(
            status=BroadcastRecipient.Status.SKIPPED, error="Рассылку отменили")
        log_admin_action(actor, "broadcast.cancel", target=b, request=request, after=progress(b))
    return b


def resume(b: Broadcast, actor, *, request=None) -> Broadcast:
    from audit.services import log_admin_action

    with transaction.atomic():
        b = Broadcast.objects.select_for_update().get(pk=b.pk)
        if b.status not in (Broadcast.Status.PAUSED, Broadcast.Status.SENDING):
            raise BroadcastError("not_paused", "Продолжить можно только остановленную рассылку")
        b.status = Broadcast.Status.SENDING
        b.fail_streak = 0
        b.save(update_fields=["status", "fail_streak", "updated_at"])
        log_admin_action(actor, "broadcast.resume", target=b, request=request, after=progress(b))
        bid = b.pk
        transaction.on_commit(lambda: _queue_tick(bid, 0))
    return b


def _queue_tick(broadcast_id: int, countdown: int) -> None:
    from .tasks import broadcast_tick

    broadcast_tick.apply_async(args=[broadcast_id], countdown=countdown)


# ------------------------------------------------------------ отправка ---

def _smtp_code(exc: Exception) -> int | None:
    if isinstance(exc, smtplib.SMTPRecipientsRefused):
        codes = [v[0] for v in (exc.recipients or {}).values() if isinstance(v, tuple) and v]
        return codes[0] if codes else None
    return getattr(exc, "smtp_code", None)


def tick(broadcast_id: int) -> str:
    """Одна порция: письма (не больше лимита в минуту и остатка суточного) и пуши."""
    lock = f"mails:broadcast:{broadcast_id}:lock"
    if not cache.add(lock, 1, timeout=LOCK_SECONDS):
        return "locked"
    try:
        return _tick(broadcast_id)
    finally:
        cache.delete(lock)


def _tick(broadcast_id: int) -> str:
    b = Broadcast.objects.filter(pk=broadcast_id).first()
    if not b or b.status != Broadcast.Status.SENDING:
        return "stopped"
    now = timezone.now()
    Broadcast.objects.filter(pk=b.pk).update(last_tick_at=now)

    pending = BroadcastRecipient.objects.filter(broadcast=b, status=BroadcastRecipient.Status.PENDING)
    retry_in = TICK_SECONDS
    note = ""
    smtp_hold = False  # почта просила не торопиться: раньше срока её не трогаем даже ради пушей

    # --- письма ---
    if b.automation_id and b.started_at and now - b.started_at > AUTO_EMAIL_TTL:
        pending.filter(channel="email").update(
            status=BroadcastRecipient.Status.SKIPPED,
            error="Не успели за двое суток: лимит писем у хостинга")
    left_today = per_day() - sent_last_24h()
    left_hour = budget.left(budget.BULK, now)
    if not pending.filter(channel="email").exists():
        pass
    elif left_today <= 0:
        note = "Достигнут суточный лимит писем — продолжу, когда он освободится."
        retry_in = 15 * 60
    elif quota_paused():
        note = ("Почтовый хостинг упёрся в лимит писем — рассылка ждёт, "
                "чтобы коды входа доходили. Продолжу сама.")
        retry_in = QUOTA_PAUSE_MINUTES * 60
    elif left_hour <= 0:
        retry_in = budget.wait_seconds(budget.BULK, now)
        note = (f"Почта хостинга принимает {budget.hourly_limit()} писем в час, "
                f"{budget.bulk_reserve()} из них держим для кодов входа. "
                f"Следующее письмо — примерно через {max(1, round(retry_in / 60))} мин.")
    else:
        batch = list(pending.filter(channel="email").order_by("pk")[: min(per_minute(), left_today, left_hour)])
        if batch:
            outcome = _send_email_batch(b, batch)
            if outcome == "smtp_down":
                b.refresh_from_db(fields=["fail_streak", "last_error"])
                retry_in, smtp_hold = 5 * 60, True
                if b.fail_streak >= 6:
                    Broadcast.objects.filter(pk=b.pk).update(status=Broadcast.Status.PAUSED)
                    logger.warning("broadcast %s: почта не отвечает, рассылка на паузе", b.pk)
                    return "paused"
            elif outcome == "throttled":
                retry_in, smtp_hold = 10 * 60, True
                note = "Почтовый сервер просит подождать — продолжу через 10 минут."
            elif outcome == "quota":
                retry_in = QUOTA_PAUSE_MINUTES * 60
                note = ("Почтовый хостинг упёрся в лимит писем — рассылка ждёт "
                        f"{QUOTA_PAUSE_MINUTES} минут, чтобы коды входа доходили.")

    # --- пуши (быстро, порциями побольше) ---
    push_batch = list(pending.filter(channel="push").select_related("user").order_by("pk")[:PUSH_PER_TICK])
    if push_batch:
        _send_push_batch(b, push_batch)
        if not smtp_hold and pending.filter(channel="push").exists():
            # Почта ждёт свой час, а пуши лимита не знают: следующая порция — сразу.
            retry_in = min(retry_in, TICK_SECONDS)

    if note:
        Broadcast.objects.filter(pk=b.pk).update(last_error=note)
    if pending.exists():
        b.refresh_from_db(fields=["status"])
        if b.status == Broadcast.Status.SENDING:
            _queue_tick(b.pk, retry_in)
        return "continue"
    Broadcast.objects.filter(pk=b.pk, status=Broadcast.Status.SENDING).update(
        status=Broadcast.Status.DONE, finished_at=timezone.now())
    return "done"


def _send_email_batch(b: Broadcast, batch: list[BroadcastRecipient]) -> str:
    if not cache.add(EMAIL_LOCK, b.pk, timeout=LOCK_SECONDS):
        return "busy"  # письма шлёт другая рассылка: через минуту посмотрим, осталось ли место
    try:
        return _send_letters(b, batch)
    finally:
        cache.delete(EMAIL_LOCK)


def _send_letters(b: Broadcast, batch: list[BroadcastRecipient]) -> str:
    try:
        connection = get_connection(fail_silently=False)
        connection.open()
    except Exception as exc:  # noqa: BLE001 — сервер почты недоступен
        Broadcast.objects.filter(pk=b.pk).update(
            fail_streak=b.fail_streak + 1, last_error=f"Почтовый сервер не отвечает: {exc}"[:500])
        logger.warning("broadcast %s: smtp open failed: %s", b.pk, exc)
        return "smtp_down"
    sent_any = False
    try:
        for r in batch:
            # Отменили посреди порции — дальше не шлём.
            if not Broadcast.objects.filter(pk=b.pk, status=Broadcast.Status.SENDING).exists():
                return "stopped"
            # Час общий на весь сайт: пока шла порция, место мог занять код входа.
            if budget.left(budget.BULK) <= 0:
                return "ok"
            # Порядок важен: SMTPServerDisconnected — частный случай SMTPException,
            # а SMTPException — частный случай OSError.
            try:
                build_message(b, r.email, connection=connection).send()
            except smtplib.SMTPServerDisconnected as exc:
                Broadcast.objects.filter(pk=b.pk).update(
                    fail_streak=b.fail_streak + 1, last_error=f"Связь с почтовым сервером оборвалась: {exc}"[:500])
                return "smtp_down"
            except smtplib.SMTPException as exc:
                code = _smtp_code(exc) or 0
                if is_quota_error(exc):
                    # Лимит хостинга (у satcom — 554): адрес остаётся в очереди,
                    # все рассылки молчат, пока лимит не отпустит.
                    mark_quota_hit()
                    Broadcast.objects.filter(pk=b.pk).update(last_error=f"Лимит писем у хостинга: {exc}"[:500])
                    logger.warning("broadcast %s: лимит исходящих писем — пауза %s мин", b.pk, QUOTA_PAUSE_MINUTES)
                    return "quota"
                if 400 <= code < 500:
                    # Временный отказ (лимит хостинга): адрес остаётся в очереди.
                    Broadcast.objects.filter(pk=b.pk).update(last_error=f"Почта просит подождать: {exc}"[:500])
                    return "throttled"
                BroadcastRecipient.objects.filter(pk=r.pk).update(
                    status=BroadcastRecipient.Status.FAILED, error=str(exc)[:300], sent_at=timezone.now())
                continue
            except (ConnectionError, TimeoutError, OSError) as exc:
                Broadcast.objects.filter(pk=b.pk).update(
                    fail_streak=b.fail_streak + 1, last_error=f"Связь с почтовым сервером оборвалась: {exc}"[:500])
                return "smtp_down"
            except Exception as exc:  # noqa: BLE001 — один адрес не должен ронять порцию
                BroadcastRecipient.objects.filter(pk=r.pk).update(
                    status=BroadcastRecipient.Status.FAILED, error=str(exc)[:300], sent_at=timezone.now())
                continue
            BroadcastRecipient.objects.filter(pk=r.pk).update(
                status=BroadcastRecipient.Status.SENT, error="", sent_at=timezone.now())
            sent_any = True
    finally:
        try:
            connection.close()
        except Exception:  # noqa: BLE001
            pass
    if sent_any and b.fail_streak:
        Broadcast.objects.filter(pk=b.pk).update(fail_streak=0, last_error="")
    return "ok"


def _send_push_batch(b: Broadcast, batch: list[BroadcastRecipient]) -> None:
    from users.webpush import notify_user

    text = _push_text(b.body)
    url = b.button_url or "/"
    for r in batch:
        if r.user is None:
            BroadcastRecipient.objects.filter(pk=r.pk).update(status=BroadcastRecipient.Status.SKIPPED)
            continue
        try:
            res = notify_user(r.user, b.subject[:120], text, url=url)
        except Exception as exc:  # noqa: BLE001
            BroadcastRecipient.objects.filter(pk=r.pk).update(
                status=BroadcastRecipient.Status.FAILED, error=str(exc)[:300], sent_at=timezone.now())
            continue
        ok = res.get("sent", 0) > 0
        BroadcastRecipient.objects.filter(pk=r.pk).update(
            status=BroadcastRecipient.Status.SENT if ok else BroadcastRecipient.Status.FAILED,
            error="" if ok else "Нет живой подписки на пуш",
            sent_at=timezone.now(),
        )


# ------------------------------------------------------------- проверка ---

def send_test(b: Broadcast, actor, email: str) -> dict:
    """Пробная отправка себе: письмо на адрес, пуш и уведомление на сайте — автору."""
    from users.models import Notification

    email = (email or "").strip().lower()
    key = f"mails:broadcast:test:{getattr(actor, 'pk', 0)}"
    if cache.get(key, 0) >= 10:
        raise BroadcastError("test_limit", "Не больше 10 пробных отправок в час")
    check_ready(b)
    out = {}
    if "email" in b.channels:
        if not email or "@" not in email or email.endswith(PLACEHOLDER_DOMAIN):
            raise BroadcastError("test_email", "Укажите настоящий адрес для пробного письма")
        msg = build_message(b, email)
        msg.subject = f"[Тест] {b.subject}"
        # Проба — одно письмо по просьбе человека, а не поток: места под коды ей хватает.
        msg.mail_kind = budget.CONTACT
        if not budget.allows(budget.CONTACT):
            wait = max(1, round(budget.wait_seconds(budget.CONTACT) / 60))
            raise BroadcastError("mail_hour", "Лимит писем хостинга на этот час исчерпан, последнее место "
                                 f"держим для кода входа. Повторите примерно через {wait} мин.")
        msg.send()
        out["email"] = email
    if "push" in b.channels:
        from users.webpush import notify_user

        out["push"] = notify_user(actor, f"[Тест] {b.subject[:110]}", _push_text(b.body), url=b.button_url or "/")
    if "site" in b.channels:
        note = Notification.objects.create(title=f"[Тест] {b.subject}"[:200], body=_site_body(b))
        note.add_recipients([actor])
        out["site"] = True
    try:
        cache.add(key, 0, timeout=3600)
        cache.incr(key)
    except ValueError:
        cache.set(key, 1, timeout=3600)
    return out


def unsubscribe(email: str, source: str) -> None:
    email = (email or "").strip().lower()
    if email:
        MailUnsubscribe.objects.get_or_create(email=email, defaults={"source": source[:16]})


def row(b: Broadcast) -> dict:
    return {
        "id": b.pk,
        "name": b.name,
        "channels": b.channels or [],
        "subject": b.subject,
        "body": b.body,
        "button_text": b.button_text,
        "button_url": b.button_url,
        "audience": b.audience or {"kind": "all"},
        "status": b.status,
        "created_by": getattr(b.created_by, "email", "") or "",
        "started_by": getattr(b.started_by, "email", "") or "",
        "created_at": b.created_at.isoformat() if b.created_at else None,
        "started_at": b.started_at.isoformat() if b.started_at else None,
        "finished_at": b.finished_at.isoformat() if b.finished_at else None,
        "last_tick_at": b.last_tick_at.isoformat() if b.last_tick_at else None,
        "last_error": b.last_error,
        "progress": progress(b) if b.status != Broadcast.Status.DRAFT else None,
    }


__all__: Iterable[str] = (
    "BroadcastError", "audience_counts", "clean_content", "launch", "start", "cancel", "resume", "tick",
    "send_test", "render_email", "row", "limits_payload", "unsubscribe", "email_from_token",
)
